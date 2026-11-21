# Measuring a committed write and its live delivery

**PROPOSED, before data collection.** The two deployments share the REST write, room membership, PostgreSQL, outbox dispatcher and Redis. The experiment moves WebSocket termination from the FastAPI process to a Go process. The observer records when the API acknowledges a write and when each expected subscriber sees its canonical ID. Reading both timestamps on the same host allows the signed interval to survive even if the subscriber sees the event first. [Frozen trial protocol](../../docs/experiments/m3/manifest.json)

**PENDING / NOT MEASURED** — trial and failure outcomes.

**IMPLEMENTED** — Restart trials have different operational meaning. Killing B0's socket process also kills its REST listener. B1 can lose the Go listener while the same REST process continues. A separate Redis interruption tests whether a committed write can be recovered through history. [Fault driver](../../docs/experiments/m3/faults.py)

**OBSERVED** — The first B0 Redis restart also changed its host port. Clients kept dialing the old address. The failed attempt is retained. Pinning the disposable port for each lab makes a repeated trial exercise Redis process loss at a stable address.
