# M2 live delivery evidence

Branch `feature/activity-messaging-m1`, starting revision `f603ee1`. Engineering work and owner acceptance have separate gates. M1–M4 reading, revision, teach-back and acceptance are PENDING the combined owner review.

| Step | Implementation revisions | Exit check |
|---|---|---|
| 1. Outbox | `3c2f6e8`, `2da5e9c` | Postgres selects one due row with SKIP LOCKED. Injected Redis failure leaves it pending. The retry publishes the deletion event with its original timestamp. Replaying a lost database acknowledgement suppresses the second publish. |
| 2. Admission | `8571775`, `a0cffe0` | An active member obtains a ticket. Nonmember issuance, cross-room validation, expired tickets, disabled-account issuance and admission with a stale ticket are denied. |
| 3. FastAPI subscriber | `85e6001`, `a0cffe0`, `c4ac500` | Two clients receive the same committed entity ID. An offline listener obtains its missed message through history. Both sockets close on deletion. |
| 4. Go subscriber | `c5df0d9`, `a0cffe0`, `c4ac500` | Go module builds a native executable. Synthetic JWT tests plus the same real Redis/HTTP smoke sequence exercise B1. |
| 5. Launchers | `040a6a9`, `a0cffe0` | Each script creates its own disposable database, ephemeral Redis project, loopback ports and synthetic keys. It removes the child processes and containers on normal exit. |
| 6. Instrumentation | `cf2117a` | The loopback client emits config, raw timestamp CSVs and a JSON summary. It declines to overwrite an existing output directory. Negative signed intervals survive percentile calculation. |

## Reproduction

Run from the repository root on Linux with the project's Python environment in `.venv`, Docker Compose, cached or accessible `postgres:15-alpine` and `redis:alpine` images, and Go 1.24.10 or compatible on PATH. The Python REST service and dispatcher are host processes. Go is also a host process in B1. Both use Redis for live fanout. [Decision and controls](../decisions/0025-live-discussion-delivery.md) · [Sequence diagram](ARCHITECTURE.md)

```sh
.venv/bin/pytest -q tests/test_activity_chat
.venv/bin/pytest -q
(cd services/realtime-gateway && go test -race -v ./... && go vet ./...)
scripts/m2/start-b0.sh .venv/bin/python -m scripts.m2.smoke
scripts/m2/start-b1.sh .venv/bin/python -m scripts.m2.smoke
scripts/m2/start-b0.sh .venv/bin/python -m scripts.m2.retry_check
scripts/m2/start-b1.sh .venv/bin/python -m scripts.m2.instrument docs/experiments/m2-instrumentation.json /tmp/campusly-new-recorder-check
```

## Failure and recovery log

- **OBSERVED** — The initial focused suite returned six passes and one failure. The fixture scheduled a retry using the host's current time while comparing against PostgreSQL's transaction-start clock inside a savepoint. Setting the simulated retry deadline to the row's original availability exercised the intended due-state condition. The two focused dispatcher and ticket tests then passed.
- **OBSERVED** — Both launch scripts passed the real two-subscriber smoke sequence, including an HTTP retry with the same message key. In an additional manual launch of each script, an unexpired ticket retained across room deletion also failed admission. The independent subscriber checks first acquire the Redis subscription and then verify active membership with FastAPI. This orders subscription against deletion without granting Go database credentials.
- **LIMITS** — Redis subscriber delivery remains at most once. The dedupe marker expires after 24 hours and Redis data loss can remove it earlier. Out-of-order events across workers or a lost connection require reconciliation from PostgreSQL. The lab runs one worker per process. This exercise uses synthetic accounts and loopback networking. The two benchmark launchers use the host executable. A separate container image build and health check also passed.
- **PENDING** — Comparative workload and failure measurements belong to M3. The instrument check is a file-format and correlation check. M2 makes no performance claim.

## Owner review prompts

1. If PostgreSQL commits and Redis is unavailable, which record allows recovery?
2. Why does the listener obtain Redis acknowledgement before its second membership check?
3. How could the observer see a live event before observing its REST acknowledgement?

## Verification record

The focused suite passed **11 tests** with four historical migration-fixture serializer warnings. The Go race-enabled unit suite passed **one test** and Go vet exited successfully. The B0 and B1 smoke scripts each passed their broadcast, duplicate-send, reconnect, deletion and denied-reissue assertions. The [recorder sample](../experiments/m2-recorder-check) was captured at `c4ac500` and committed at `b5bd216`. Its two compressed CSVs share canonical IDs, its JSON retains the observed denominator, and its config reproduces the smoke workload.

Environment: Linux x86-64, Python 3.14.3, pytest 9.0.1, Go 1.24.10, Docker Engine 29.2.1 and Docker Compose v5.0.2. The lab omits the scheduler and other application lifespan workers. Both launchers use the same disposable test database helper as M1.

**OBSERVED** — A manual lab run temporarily denied EVAL using the disposable Redis ACL. PostgreSQL retained the committed message with one failed attempt. Restoring EVAL allowed the second attempt to deliver that ID to the socket and persist the dispatch acknowledgement.

**OBSERVED** — The Docker build initially timed out downloading modules. With the host HTTPS proxy accessible to the build container, the same Dockerfile built image `sha256:d51de105a826c1f117fb1247c5f405e962b7b2581c3adfa48b5938192848a7dd`. A fresh container using that image returned `ok` on /healthz against an isolated Redis container. This check covered container startup and Redis readiness. The full socket tests used the host Go build.

**Regression history.** The full suite during dispatcher development reported 618 passed, one failed and one skipped, with the transaction-clock fixture failure described above. After adding the socket route, two full runs reported respectively 620 and 622 passed, one failed and one skipped. The writing authorization inventory iterated over the newly mounted WebSocket route and attempted to read HTTP methods. Revision `d575a8d` scopes that inventory to FastAPI HTTP routes. Its existing authentication and admin assertions remain intact. Running `.venv/bin/pytest -q tests/test_writing/test_integration.py` then passed all three tests. Revision `da492aa` adds the real Redis retry check.

**VERIFIED engineering gate.** The final `.venv/bin/pytest -q` run on the code at `d575a8d` reported **623 passed, one skipped, 13 warnings in 488.64 seconds**. The skipped case is the opt-in writing browser walkthrough. All six engineering exit checks above passed. Owner acceptance remains PENDING.
