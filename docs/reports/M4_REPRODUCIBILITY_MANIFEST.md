# M4 reproducibility manifest — Cloud report draft

**Status:** prepared from committed M1–M3 evidence on 2026-11-21. This is a draft manifest for owner review, not a record of student acceptance. All numbers below were observed in the runs cited; unrun conditions are marked NOT MEASURED.

## Commit anchors

| Item | Revision | What it fixes in place |
|---|---|---|
| M2 engineering gate | `d2bbcbc` | Both real socket paths, scoped admission, real Redis, reconnect and recording before M3 |
| Workload generator | `6e5b5b9` | Shared generator for both topologies |
| Frozen manifest | `e2a4049` | `docs/experiments/m3/manifest.json` frozen before the first comparative trial |
| Fault driver | `6563231` (later `3583925`, `4e8fdc6`, `dc51690`) | Socket kill/restart, Redis stop/start, offline sync, duplicate POST, stalled reader |
| Raw-data audit and figures | `aa2482e` (`d8ffb22`, `4b0a4bf`, `ac61872`) | `analyze.py`, byte-for-byte tables and two figures |
| Both tested endpoints in the deployment diagram | `4c09681` | Mermaid topology in `docs/engineering/ARCHITECTURE.md` |
| CSV line endings for audit | `b6b52af` | Reproducible derived tables |
| Report figure links | `9a116f9` | Figures referenced from the living report |
| M3 checklist and final regression | `9ce52b2`, `62aa329` | Engineering gate verification |
| Report abstract and status | `837568d` | Measured M3 abstract, unverified template/page-count markers |
| References | `0f2e533` | Checked source list |
| Figure sources | `3297c77` | Figure copies, Mermaid sources and paths |

## Environment (from the frozen manifest)

- **OS / hardware:** Pop!_OS 24.04 LTS, Linux 7.2.6-76070206-generic x86_64; AMD Ryzen 3 3200G, 4 cores / 4 logical CPUs; 14,193,004 KiB host RAM. One shared desktop, no quiet-host guarantee.
- **Containers:** Docker Engine 29.2.1, Compose v5.0.2, Desktop VM with 4 CPUs and 3,450,589,184 bytes RAM shared with existing containers; no extra per-container CPU or memory quota.
- **PostgreSQL:** 15.16, `postgres:15-alpine` image `sha256:5fe8ca7fc662071188c30271cb870d1ce9a6ec4578c934b064697ae77a9241e1`, disposable `tmpfs` via `tests/database.py`.
- **Redis:** 8.6.1, `redis:alpine` image `sha256:2afba59292f25f5d1af200496db41bea2c6c816b059f57ae74703a50a03a27d0`, persistence disabled.
- **Python:** 3.14.3 with httpx 0.28.1, websockets 15.0.1, FastAPI 0.121.2, uvicorn 0.38.0, SQLAlchemy 2.0.44, asyncpg 0.31.0, redis-py 7.1.0; pytest 9.0.1.
- **Go:** 1.24.10 with gorilla/websocket v1.5.3, go-redis/v9 v9.12.1, jwt/v5 v5.3.0.
- **Plotting for the audit:** matplotlib 3.10.8 in a temporary `uv` environment.
- **Available memory immediately before freeze:** 2,637,796 KiB, above the 1,200 MiB safety floor.

## Topology and workload

One host API process, one host Python dispatcher, one Redis container and one PostgreSQL container over loopback mappings. B0 terminates WebSockets in FastAPI; B1 adds one host Go process. Both use the same admission recheck, one Redis subscription per active socket, no WebSocket compression negotiation, a 64-event queue and a five-second write timeout. Redis fans out in both configurations; only the WebSocket termination process differs.

Full crossed design: 50 / 200 / 500 sockets, 1 / 2 rooms, 1 / 5 / 20 scheduled messages per second per room, 128-byte and 1-KiB ASCII bodies, three repetitions per topology. Base seeds 22401, 22402, 22403; shuffled matched order within each paired repetition, topology order `b0-r1, b1-r1, b1-r2, b0-r2, b0-r3, b1-r3`. Each repetition starts a fresh lab with 24 synthetic senders per connection/room group. One-second warmup per room, three-second burst, two-second drain. 216 trials, 36 conditions per topology, 108 matched pairs.

## Commands and observed counts

```sh
docs/experiments/m3/run-all.sh docs/experiments/m3/raw
scripts/m2/start-b0.sh .venv/bin/python -m docs.experiments.m3.faults docs/experiments/m3/failures/b0-attempt3
scripts/m2/start-b1.sh .venv/bin/python -m docs.experiments.m3.faults docs/experiments/m3/failures/b1-attempt2
uv run --isolated --no-project --with matplotlib==3.10.8 python -m docs.experiments.m3.analyze --plot --raw docs/experiments/m3/raw --output /tmp/cams-m3-audit-reproduction
diff -qr /tmp/cams-m3-audit-reproduction docs/experiments/m3/results
.venv/bin/pytest -q tests/test_activity_chat
.venv/bin/pytest -q
(cd services/realtime-gateway && go test -race -count=1 -v ./... && go vet ./...)
```

| Command | Result at revision `62aa329` |
|---|---|
| `.venv/bin/pytest -q tests/test_activity_chat` | 14 passed, four historical serializer warnings, 45.12 s |
| `.venv/bin/pytest -q` | 626 passed, one opt-in writing browser walkthrough skipped, 13 warnings, 544.17 s |
| Go race test and `go vet ./...` | One test passed, race detector clean, vet exited zero |
| Regenerate tables and figures, then `diff -qr` against committed results | All three CSVs and both PNGs matched byte-for-byte |

A reproduction run must write to a new output directory; the launchers and recorder refuse to overwrite committed evidence.

## Traceability of reported numbers

| Claimed number | Revision / script | Raw data and configuration | Derived artifact and figure |
|---|---|---|---|
| 216 trials = 36 conditions × 2 topologies × 3 repetitions | generator `6e5b5b9`; `docs/experiments/m3/run.py`, `run-all.sh` | `docs/experiments/m3/raw/`, `manifest.json` (`e2a4049`) | `results/trials.csv` (216 rows), `results/cells.csv` (72 rows) |
| 4,212 / 4,212 committed writes and history-verified IDs per topology | `analyze.py` `aa2482e` and later audit revisions | per-trial HTTP and history CSVs in `raw/` | `results/trials.csv`; group totals 8,424 across both topologies |
| 702,000 / 702,000 room-correct receipts per topology, zero duplicates or wrong-room receipts | same audit | per-trial receipt CSVs in `raw/` | `results/trials.csv` (1,400,000 total expected and delivered) |
| HTTP p95 4.98 s (B0) vs 3.51 s (B1) at 500 sockets / 2 rooms / 20 msg/s/room / 1 KiB | `analyze.py` `aa2482e`; `manifest.json` | `raw/`; same configuration | `results/cells.csv` (4,979.727607 / 3,506.977658 ms), `results/api_p95_ms.png` |
| Fanout p95 125.86 ms vs 125.79 ms at the same condition | same | same | `results/cells.csv` (125.861531 / 125.789750 ms), `results/fanout_p95_ms.png` |
| Median paired fanout difference (B1 − B0) −12.08 ms; B1 lower in 75/108 pairs | `analyze.py` `aa2482e`; matched by condition, repetition and seed | `raw/`, `manifest.json` | `results/paired.csv` |
| Lower summed application RSS in 108/108 pairs, median paired difference −249.60 MiB; at heavy condition 647.68 vs 219.40 KiB per socket | same | per-trial `/proc` process samples in `raw/` | `results/paired.csv`, `results/trials.csv`, `results/cells.csv` |
| Fault recovery: 3,465 ms B0 vs 125 ms B1 socket restart; 1,301 ms vs 1,250 ms Redis restart; 59 ms vs 67 ms offline history | fault driver `6563231`, revisions in M3 ledger | `docs/experiments/m3/failures/b0-attempt3/`, `b1-attempt2/` | M3 evidence ledger, §5 of the report |
| Test counts 14 / 626 and clean Go race/vet | final regression at `62aa329` | commands above | `docs/engineering/M3_IMPLEMENTATION.md` |

## Known confounders and limits

- All trials ran on one shared desktop over loopback with a Docker Desktop VM; no quiet-host guarantee and no other benchmark or pytest suite scheduled, but background applications and editors were present. Three repetitions share hardware and software.
- Three-second bursts with a two-second drain measure only what happened during those windows. Queue saturation, disconnect threshold, sustained throughput, production tail latency, mobile networks and statistical significance are **NOT MEASURED**.
- One synthetic client clock using `perf_counter_ns`; a receipt can precede the observed HTTP acknowledgement and signed intervals were retained.
- CPU is host process CPU time divided by elapsed time. RSS sums the API, dispatcher and (in B1) Go process only; PostgreSQL, Redis, the VM, the workload client and kernel buffers are outside the measure. RSS deltas are sensitive to run order and reclamation.
- B0 attempt 1 changed the published Redis port after restart and timed out; B0 attempt 2's slow-reader count was contaminated by an event from the preceding phase. Both attempts and their causes are preserved in `docs/experiments/m3/failures/`, with the final procedures and results in attempts 3 and B1 attempt 2.
- Fault recovery durations are single observations from the final procedure, not a distribution.
- The analysis environment downloaded plotting dependencies during the first B0 fault attempt, after the steady matrix had finished.
- No student-identifying data, secrets or private transcripts appear in any artifact.

Owner-owned and still pending: reading and revising the report, verifying sources and figures independently, the combined M1–M4 teach-back, acceptance, official-template transfer, confirmed page-count rule, PDF/print check and course submission. None of these are claimed as done here.
