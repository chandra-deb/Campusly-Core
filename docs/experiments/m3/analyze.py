"""Recompute the timing tables from raw rows before plotting or reporting."""
import argparse
from collections import Counter
import csv
import gzip
import json
import math
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
GROUP = ("connections", "rooms", "rate", "bytes")


def percentile(data, q):
    if not data:
        return None
    return sorted(data)[math.ceil(q * len(data) / 100) - 1]


def rows(path):
    with gzip.open(path, "rt", newline="") as stream:
        return list(csv.DictReader(stream))


def audit(path, root=ROOT):
    config = json.loads((path / "config.json").read_text())
    summary = json.loads((path / "summary.json").read_text())
    writes = rows(path / "writes.csv.gz")
    if len({row["client_message_id"] for row in writes}) != len(writes):
        raise ValueError(f"Duplicate client key in {path}")
    successful = {r["message_id"]:r for r in writes if r["message_id"]}
    n = config["connections"]
    expected = sum(len(range(int(r["room"]),n,config["rooms"])) for r in successful.values())
    counts = Counter()
    api = [(int(r["ack_ns"])-int(r["send_ns"]))/1e6 for r in successful.values()]
    fanout = []
    wrong_room = 0
    for receipt in rows(path / "receipts.csv.gz"):
        mid = receipt["message_id"]
        i = int(receipt["subscriber"])
        if not 0 <= i < n:
            raise ValueError(f"Unknown subscriber in {path}")
        write = successful[mid]
        counts[mid,i] += 1
        wrong_room += i % config["rooms"] != int(write["room"])
        fanout.append((int(receipt["receipt_ns"])-int(write["ack_ns"]))/1e6)
    delivered = sum(i % config["rooms"] == int(successful[mid]["room"]) for mid,i in counts)
    checks = {"writes":len(writes),"committed":len(successful),"delivered":delivered,
              "duplicates":sum(counts.values())-len(counts),"wrong_room":wrong_room,"expected":expected}
    for key, value in checks.items():
        if value != summary[key]:
            raise ValueError(f"{path}: raw {key}={value} differs from summary")
    topology, rep = path.parent.name.split("-r")
    result = dict(topology=topology, repetition=int(rep), **{k:config[k] for k in GROUP},
                  seed=config["seed"], **checks, history_verified=summary["history_verified"],
                  errors=len(summary["errors"]), write_errors=len(writes)-len(successful),
                  write_error_rate=1-len(successful)/len(writes), live_delivery=delivered/expected if expected else None,
                  seconds=summary["seconds"], writes_per_second=len(successful)/summary["seconds"],
                  reconnect_ms=summary["reconnect_ms"], raw=str(path.relative_to(root)))
    for prefix, data in (("api",api),("fanout",fanout)):
        for q in (50,95,99):
            value = percentile(data,q)
            if value != summary[prefix+"_ms"][f"p{q}"]:
                raise ValueError(f"{path}: inconsistent percentile")
            result[f"{prefix}_p{q}_ms"] = value
    def total(stage, metric):
        return sum(p[metric] for p in summary[stage].values())
    result["cpu_cores"] = (total("end","cpu_s")-total("start","cpu_s"))/summary["seconds"]
    result["rss_mib"] = total("end","rss_bytes") / 2**20
    result["rss_kib_per_connection"] = (total("start","rss_bytes")-total("before","rss_bytes"))/1024/n
    return result


def write_table(path, records):
    with path.open("w",newline="") as stream:
        writer = csv.DictWriter(stream,fieldnames=records[0].keys(),lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def paired(records):
    pairs = {}
    for row in records:
        key = tuple(row[k] for k in (*GROUP,"repetition","seed"))
        pairs.setdefault(key,{})[row["topology"]] = row
    differences = []
    for key, pair in sorted(pairs.items()):
        if set(pair) != {"b0","b1"}:
            continue
        row = dict(zip((*GROUP,"repetition","seed"),key))
        for metric in ("api_p95_ms","fanout_p95_ms","cpu_cores","rss_mib","live_delivery"):
            left, right = pair["b0"][metric], pair["b1"][metric]
            row[metric+"_b1_minus_b0"] = right-left if None not in (left,right) else None
        differences.append(row)
    return differences


def collect(raw, output):
    records = [audit(path.parent,raw.parent) for path in sorted(raw.glob("*/*/summary.json"))]
    write_table(output / "trials.csv", records)
    differences = paired(records)
    if differences:
        write_table(output / "paired.csv", differences)
    metrics = ("api_p95_ms","fanout_p95_ms","cpu_cores","rss_mib","rss_kib_per_connection",
               "writes_per_second","reconnect_ms","live_delivery")
    groups = {}
    for r in records:
        key = tuple(r[k] for k in ("topology",*GROUP))
        groups.setdefault(key,[]).append(r)
    cells = []
    for key, trials in sorted(groups.items()):
        cell = dict(zip(("topology",*GROUP),key), trials=len(trials))
        for metric in metrics:
            values = [r[metric] for r in trials if r[metric] is not None]
            for label, fn in (("median",median),("min",min),("max",max)):
                cell[f"{metric}_{label}"] = fn(values) if values else None
        cells.append(cell)
    write_table(output / "cells.csv", cells)
    return records, cells


def plot(cells, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    for metric,label in (("api_p95_ms","HTTP send to acknowledgement"),
                         ("fanout_p95_ms","Acknowledgement to subscriber receipt")):
        fig, axes = plt.subplots(2,2,figsize=(10,7),sharex=True,sharey=True,layout="constrained")
        for ax, (rooms,size) in zip(axes.flat,[(1,128),(1,1024),(2,128),(2,1024)]):
            for rate,color in [(1,"#17628a"),(5,"#bb521b"),(20,"#417546")]:
                for topo,marker,line in [("b0","o","-"),("b1","s","--")]:
                    selected = sorted((r for r in cells if (r["topology"],r["rooms"],r["bytes"],r["rate"])
                                       == (topo,rooms,size,rate)),key=lambda r:r["connections"])
                    x = [r["connections"] for r in selected]
                    y = [r[metric+"_median"] for r in selected]
                    lo = [r[metric+"_min"] for r in selected]
                    hi = [r[metric+"_max"] for r in selected]
                    ax.plot(x,y,color=color,marker=marker,linestyle=line,markersize=4,
                            label=f"{topo.upper()}, {rate}/s")
                    ax.fill_between(x,lo,hi,color=color,alpha=0.07)
            ax.set_title(f"{rooms} room{'s' if rooms>1 else ''}, {size} bytes")
            ax.set_xticks([50,200,500])
            ax.grid(alpha=0.2)
            ax.set_ylabel("Trial p95 (ms)")
            if metric == "api_p95_ms":
                ax.set_yscale("log")
                ax.set_ylabel("Trial p95 (ms, log scale)")
        for ax in axes[-1]:
            ax.set_xlabel("Connected sockets")
        fig.legend(*axes[0,0].get_legend_handles_labels(),loc="outside lower center",ncol=6)
        fig.suptitle(label+"\nMedian across repetitions, shading spans observed range")
        fig.savefig(output / (metric+".png"),dpi=160)
        plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--plot",action="store_true")
    parser.add_argument("--raw", type=Path, default=ROOT / "raw")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    output = args.output
    output.mkdir(exist_ok=True)
    _, cells = collect(args.raw,output)
    if args.plot:
        plot(cells,output)
