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
.venv/bin/python -m docs.experiments.m3.analyze
```

**PENDING** — collection, audit, failure results and engineering checklist. Combined owner reading, teach-back and acceptance are deferred.

**OBSERVED failure in the restart fixture.** During B0 attempt 1, Docker Desktop changed the published Redis endpoint from port 44991 to port 46221 after stop/start. The services retained the original URL and could not readmit clients within the 30-second recovery deadline. Earlier phases of that attempt remain in the raw evidence. The launcher now selects an available loopback port and requests that exact mapping for the life of each lab. Steady trials used the frozen pre-change launcher. Neither the dispatcher nor either subscriber implementation changed for the repeat.

**OBSERVED measurement issue.** B0 attempt 2's slow listener received all 24 target IDs plus one additional ID in the room used for the preceding Redis failure. The healthy-reader loop stopped at 24 distinct IDs, so it counted only 23 target IDs. That count cannot establish message loss. The repeated slow-reader phase uses a fresh room. The receiver permits additional IDs while waiting for its expected set.
