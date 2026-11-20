"""One topology and repetition at a time. Start via the M2 launcher."""
import argparse
import asyncio
import itertools
import json
import os
from pathlib import Path
import random
import traceback

from scripts.m2.instrument import subscribers, trial

ROOT = Path(__file__).resolve().parent


def available_mib():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1024
    raise RuntimeError("MemAvailable missing")


async def run(rep, output):
    manifest = json.loads((ROOT / "manifest.json").read_text())
    topology = os.environ["LAB_TOPOLOGY"]
    base = output / f"{topology}-r{rep}"
    base.mkdir(parents=True, exist_ok=False)
    rng = random.Random(manifest["seeds"][rep-1])
    groups = list(itertools.product(manifest["connections"], manifest["rooms"]))
    rng.shuffle(groups)
    for count, rooms in groups:
        conditions = list(itertools.product(manifest["rates"], manifest["payload_bytes"]))
        rng.shuffle(conditions)
        label = f"n{count}-rooms{rooms}"
        if available_mib() < manifest["minimum_available_mib"]:
            (base / (label + "-pending.json")).write_text(json.dumps(
                {"reason":"host memory safety floor", "available_mib":available_mib()}))
            continue
        try:
            async with subscribers(count, rooms, actor_count=24) as group:
                for rate, size in conditions:
                    config = dict(connections=count, rooms=rooms, rate=rate, bytes=size,
                                  seconds=manifest["seconds"], warmup=manifest["warmup"],
                                  drain=manifest["drain"], seed=rng.randrange(2**31))
                    target = base / f"{label}-rate{rate}-bytes{size}"
                    await asyncio.wait_for(trial(config, target, group), timeout=90)
                    print(target.name, flush=True)
        except Exception as exc:
            (base / (label + "-failure.json")).write_text(json.dumps({
                "error":type(exc).__name__, "frames":[f.name for f in traceback.extract_tb(exc.__traceback__)]}))
            print("Group stopped", label, type(exc).__name__, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("rep", type=int, choices=[1,2,3])
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    asyncio.run(run(args.rep, args.output))
