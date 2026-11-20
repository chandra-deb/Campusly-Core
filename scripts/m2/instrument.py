"""Loopback measurement client. Run inside start-b0.sh or start-b1.sh."""
import argparse
import asyncio
from collections import Counter
from contextlib import AsyncExitStack, asynccontextmanager
import csv
import gzip
import json
import math
import os
from pathlib import Path
import random
import time
from uuid import UUID

import httpx

from scripts.m2.client import rooms, send, subscribe

clock = time.perf_counter_ns


def percentiles(values):
    ordered = sorted(values)
    return {f"p{p}": ordered[math.ceil(len(ordered) * p / 100) - 1] if ordered else None
            for p in (50, 95, 99)}


def resources():
    samples = {}
    for role in ("API", "GATEWAY", "WORKER"):
        pid = os.environ["LAB_" + role + "_PID"]
        if pid in samples:
            continue
        fields = Path(f"/proc/{pid}/stat").read_text().split()
        samples[pid] = {"role": role, "cpu_s": sum(map(int, fields[13:15])) / os.sysconf("SC_CLK_TCK"),
                        "rss_bytes": int(fields[23]) * os.sysconf("SC_PAGE_SIZE")}
    return samples


@asynccontextmanager
async def subscribers(count, room_count, actor_count=2):
    async with httpx.AsyncClient(base_url=os.environ["LAB_API"], timeout=15) as http:
        paths, actors = await rooms(http, room_count, actors=actor_count)
        before = resources()
        sockets = []
        try:
            for i in range(count):
                ws = await subscribe(http, paths[i % room_count], actors[i % len(actors)])
                sockets.append(ws)
            yield http, paths, actors, sockets, before
        finally:
            await asyncio.gather(*(ws.close() for ws in sockets), return_exceptions=True)


async def trial(config, directory, group=None):
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "config.json").write_text(json.dumps(config, indent=2))
    rng = random.Random(config["seed"])
    count, room_count = config["connections"], config["rooms"]
    if count < room_count or min(count, room_count, config["seconds"], config["rate"]) <= 0:
        raise ValueError("Each room needs a subscriber and a positive workload")
    async with AsyncExitStack() as stack:
        if group is None:
            group = await stack.enter_async_context(subscribers(count, room_count))
        http, paths, actors, sockets, before = group
        received, writes, errors = [], [], []
        async def reader(i, ws):
            try:
                async for raw in ws:
                    seen = clock()
                    event = json.loads(raw)
                    if event.get("event_type") == "chat.message.created":
                        received.append((event["entity_id"], i, seen))
            except Exception as exc:
                errors.append(type(exc).__name__)
        readers = [asyncio.create_task(reader(i, ws)) for i, ws in enumerate(sockets)]
        async def stop_readers():
            for task in readers:
                task.cancel()
            await asyncio.gather(*readers, return_exceptions=True)
        stack.push_async_callback(stop_readers)
        cursors = []
        for path in paths:
            warmup = (await send(http, path, actors[0], body="Warmup")).raise_for_status()
            cursors.append(warmup.json()["sequence"])
        await asyncio.sleep(config["warmup"])
        start_resources = resources()
        start = clock()
        async def write(room, i):
            key = UUID(int=rng.getrandbits(128))
            started = clock()
            try:
                result = await send(http, paths[room], actors[(i + config["seed"]) % len(actors)], "x" * config["bytes"], key)
                ack = clock()
                msg = result.raise_for_status().json()
                writes.append((room, str(key), msg["id"], started, ack, result.status_code))
            except Exception as exc:
                errors.append(type(exc).__name__)
                writes.append((room, str(key), "", started, clock(), getattr(locals().get("result"), "status_code", 0)))
        jobs = []
        for tick in range(config["rate"] * config["seconds"]):
            await asyncio.sleep(max(0, tick / config["rate"] - (clock() - start) / 1e9))
            jobs.extend(asyncio.create_task(write(room, tick)) for room in range(room_count))
        await asyncio.gather(*jobs)
        await asyncio.sleep(max(0, config["seconds"] - (clock() - start) / 1e9))
        end = clock()
        end_resources = resources()
        await asyncio.sleep(config["drain"])
        successful = {w[2]: w for w in writes if w[2]}
        receipts = [row for row in received if row[0] in successful]
        expected = sum(sum(i % room_count == w[0] for i in range(count)) for w in successful.values())
        unique = {(mid, i) for mid, i, _ in receipts if i % room_count == successful[mid][0]}
        fanout = [(seen - successful[mid][4]) / 1e6 for mid, _, seen in receipts]
        persisted = set()
        for path, cursor in zip(paths, cursors):
            while True:
                page = await http.get(path + "/messages", headers=actors[0], params={"after_sequence":cursor})
                messages = page.raise_for_status().json()["messages"]
                if not messages:
                    break
                persisted.update(m["id"] for m in messages)
                cursor = messages[-1]["sequence"]
        await sockets[0].close()
        reconnect_start = clock()
        replacement = await subscribe(http, paths[0], actors[0])
        reconnect_ms = (clock() - reconnect_start) / 1e6
        sockets[0] = replacement
        for filename, header, rows in [
            ("writes", ("room","client_message_id","message_id","send_ns","ack_ns","status"),writes),
            ("receipts", ("message_id","subscriber","receipt_ns"),receipts),
        ]:
            with gzip.open(directory / (filename + ".csv.gz"), "wt", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(header)
                writer.writerows(rows)
        summary = dict(api_ms=percentiles([(w[4]-w[3])/1e6 for w in successful.values()]),
                       fanout_ms=percentiles(fanout), writes=len(writes), committed=len(successful),
                       history_verified=len(persisted & successful.keys()), expected=expected,
                       delivered=len(unique), duplicates=sum(v-1 for v in Counter((m,i) for m,i,_ in receipts).values()),
                       wrong_room=sum(i % room_count != successful[m][0] for m,i,_ in receipts),
                       errors=errors, reconnect_ms=reconnect_ms,
                       seconds=(end-start)/1e9, before=before, start=start_resources, end=end_resources)
        (directory / "summary.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    asyncio.run(trial(json.loads(args.config.read_text()), args.output))
