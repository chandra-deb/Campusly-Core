# M3 benchmark evidence

**Scope and provenance.** M2 engineering evidence was committed at `d2bbcbc` before M3 work began. The workload generator (`6e5b5b9`) and frozen manifest (`e2a4049`) precede the first measured trial. Subsequent commits during collection add the fault driver (`6563231`), independent raw-data audit and figure source (`aa2482e`), or captured evidence. The steady workload uses the same launcher and generator throughout. [Frozen manifest](../experiments/m3/manifest.json) · [Run driver](../experiments/m3/run.py) · [Recorder](../../scripts/m2/instrument.py)

**IMPLEMENTED.** One launch covers one topology and repetition. Each connection-count and room-count group shares 24 synthetic accounts and a pool of admitted sockets. Rate and body size vary across its six trial directories. Each trial writes a new config, HTTP rows, receipt rows and summary. Readers start before warmup, and the independent audit matches receipts to successful writes by canonical ID and subscriber index. Each room's measured history starts after its warmup sequence. An acknowledgement can arrive after a live event.

**Resource boundary.** CPU in cores is process CPU time divided by measured interval. RSS sums the API, dispatcher and, in B1, the Go gateway. B0's API and WebSocket endpoint share one PID counted once. Incremental RSS per connection compares the pre-admission snapshot with the post-warmup snapshot. A negative delta can occur as process memory is reclaimed. The Docker VM, PostgreSQL, Redis, workload client and kernel networking are outside this resource measure.

**PROPOSED interpretation.** Message body size changes the REST and PostgreSQL workload. The Redis event carries identifiers and a sequence, so increasing the body to 1 KiB does not increase each WebSocket frame by the same amount. Compare equivalent cells and report variability across repetitions. Three-second bursts and shared-host execution limit interpretation of tail ranks and resource changes.

## Reproduction

Use the [M2 launcher prerequisites](M2_IMPLEMENTATION.md). The committed raw directory is evidence. Give a reproduction run a new output directory.

```sh
docs/experiments/m3/run-all.sh /tmp/campusly-new-steady
scripts/m2/start-b0.sh .venv/bin/python -m docs.experiments.m3.faults /tmp/campusly-new-b0-faults
scripts/m2/start-b1.sh .venv/bin/python -m docs.experiments.m3.faults /tmp/campusly-new-b1-faults
uv run --isolated --no-project --with matplotlib==3.10.8 python -m docs.experiments.m3.analyze --plot --raw /tmp/campusly-new-steady --output /tmp/campusly-new-results
```

**PENDING** — combined owner reading, teach-back and acceptance.

**OBSERVED failure in the restart fixture.** During B0 attempt 1, Docker Desktop changed the published Redis endpoint from port 44991 to port 46221 after stop/start. The services retained the original URL and could not readmit clients within the 30-second recovery deadline. Earlier phases of that attempt remain in the raw evidence. The launcher now selects an available loopback port and requests that exact mapping for the life of each lab. Steady trials used the frozen pre-change launcher. Neither the dispatcher nor either subscriber implementation changed for the repeat.

**OBSERVED measurement issue.** B0 attempt 2's slow listener received all 24 target IDs plus one additional ID in the room used for the preceding Redis failure. The healthy-reader loop stopped at 24 distinct IDs, so it counted only 23 target IDs. That count cannot establish message loss. The repeated slow-reader phase uses a fresh room. The receiver permits additional IDs while waiting for its expected set.


## Observations and artifact revisions

| Step | Revision | Verification |
|---|---|---|
| Prerequisites | `d2bbcbc` | Committed M2 gate covers both real sockets, scoped access, real Redis, reconnect and recording. |
| Freeze | `6e5b5b9`, `e2a4049` | Shared generator and input manifest committed before collection. |
| Steady workload | group commits below | 216 completed trials, 36 conditions per topology, three repetitions of each, 108 matched pairs. Every expected raw configuration, summary and pair of compressed CSVs exists. No group skipped or discarded. |
| Failure injection | `6563231`, `3583925`, `4e8fdc6`, `dc51690` | Injected socket-process loss, Redis stop/start, offline history, duplicate POST and stalled application reader. Attempt evidence includes failures. |
| Raw audit and graphs | `aa2482e`, `d8ffb22`, `4b0a4bf`, `ac61872` | Exact p50/p95/p99, unique receipts and errors audited against raw rows. Two graphs inspected. HTTP uses a logarithmic latency axis. |
| Course and learning drafts | `d032172`, `bcbbb30`, `f0ad31e` | Cloud §§4–8 and blog 004 use the measured data and distinguish limitations. |

Each topology completed 4,212 writes with 4,212 durable IDs and 702,000 unique room-correct receipts out of 702,000 expected. Both had zero measured duplicate receipts and write errors. The median paired difference in fanout p95 (B1 minus B0) was −12.08 ms. B1 had lower fanout p95 in 75/108 pairs and lower summed application-process RSS in 108/108 pairs. These are paired observations on a shared desktop. The complete p50/p95/p99, resource snapshots, throughput and reconnect results are linked below.

[Raw trial outputs](../experiments/m3/raw) · [Per-trial audit](../experiments/m3/results/trials.csv) · [Condition medians and ranges](../experiments/m3/results/cells.csv) · [Paired differences](../experiments/m3/results/paired.csv) · [HTTP graph](../experiments/m3/results/api_p95_ms.png) · [Fanout graph](../experiments/m3/results/fanout_p95_ms.png)

### Commits for each raw workload group

Each entry records six trials collected using the same admitted socket pool. Column headers give socket count and number of rooms.

| Topology / repetition | 50 / 1 | 50 / 2 | 200 / 1 | 200 / 2 | 500 / 1 | 500 / 2 |
|---|---|---|---|---|---|---|
| B0 / 1 | `0095098` | `fdb2afe` | `9a35764` | `0b118af` | `4e785d7` | `07da851` |
| B0 / 2 | `3c625ea` | `d641ff9` | `21a05fa` | `34f5b14` | `b508420` | `c24f27f` |
| B0 / 3 | `202e208` | `d8cabdc` | `e71e554` | `5fe0ce5` | `37b5a0d` | `036fcee` |
| B1 / 1 | `de021dc` | `e27ca74` | `5519f2a` | `fe15f3a` | `130818b` | `db9f13c` |
| B1 / 2 | `4aaaf7b` | `5757003` | `85fd57a` | `09d7f1b` | `b60c046` | `010eb0e` |
| B1 / 3 | `9ee882d` | `7ffbdbf` | `78674c2` | `e20ac04` | `7299a62` | `4fc02e2` |

### Fault attempts

| Raw directory | Revision | Observed outcome |
|---|---|---|
| [B0 attempt 1](../experiments/m3/failures/b0-attempt1) | `d19d22d` | Three phases recorded before Redis endpoint change. Restart recovery timed out. Slow-reader phase did not run. |
| [B0 attempt 2](../experiments/m3/failures/b0-attempt2) | `aace5ac` | Redis stable-port recovery succeeded. A prior-phase event affected the observer count in the shared room. |
| [B1 attempt 1](../experiments/m3/failures/b1-attempt1) | `b888ba7` | All five phases recorded with the original shared-room procedure. |
| [B0 attempt 3](../experiments/m3/failures/b0-attempt3) | `7560170` | Isolated slow room. Both readers received 24/24. Socket restart to ready took 3,465 ms. |
| [B1 attempt 2](../experiments/m3/failures/b1-attempt2) | `549bc91` | Same isolated procedure. Both readers received 24/24. Socket restart to ready took 125 ms. |

**Final fault procedure.** Both deployments allowed a write during Redis unavailability and recovered it through history. Offline clients recovered the missed ID. A duplicate write returned 201 then 200 with one durable record and one live delivery. A full queue, a production outage and sustained throughput remain NOT MEASURED. Single final recovery times do not estimate a distribution. The analysis environment downloaded plotting dependencies during the initial B0 fault attempt, after the steady matrix had finished.

**Commands run.** For steady collection the output argument to `run-all.sh` was `docs/experiments/m3/raw`. The five invocations of the fault command above used their respective directories in `docs/experiments/m3/failures/`. The plotting command without path overrides read the committed raw trials. The negative audit test deliberately altered a copied denominator; the other audit tests checked Redis lab identity and rejected mismatched pairing seeds.

**Owner review prompts.** Why can fanout timestamps precede the HTTP acknowledgement? Why does moving the socket endpoint change the restart boundary? Which processes are absent from the RSS comparison?

## Verified engineering exit

| Command | Final result |
|---|---|
| `.venv/bin/pytest -q tests/test_activity_chat` | 14 passed, four historical serializer warnings, 45.12 s |
| `.venv/bin/pytest -q` | 626 passed, one opt-in writing browser walkthrough skipped, 13 warnings, 544.17 s |
| `(cd services/realtime-gateway && go test -race -count=1 -v ./... && go vet ./...)` | One Go test passed, race detector clean for that test, vet exited zero |
| `uv run --isolated --no-project --with matplotlib==3.10.8 python -m docs.experiments.m3.analyze --plot --raw docs/experiments/m3/raw --output /tmp/cams-m3-audit-reproduction` followed by `diff -qr /tmp/cams-m3-audit-reproduction docs/experiments/m3/results` | Recomputed all three tables and both figures from the recorded raw files. All five matched byte-for-byte. |

Revision `4c09681` diagrams both tested endpoints. Revision `b6b52af` records the final reproducible CSV format. Revision `9a116f9` links the report figures and `9ce52b2` records the engineering checklist. All M3 engineering exit criteria are met. The combined owner review, teach-back and acceptance remain PENDING.
