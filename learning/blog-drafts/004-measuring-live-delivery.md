# Measuring a committed write and its live delivery

**PROPOSED, before data collection.** The two deployments share the REST write, room membership, PostgreSQL, outbox dispatcher and Redis. The experiment moves WebSocket termination from the FastAPI process to a Go process. The observer records when the API acknowledges a write and when each expected subscriber sees its canonical ID. Reading both timestamps on the same host allows the signed interval to survive even if the subscriber sees the event first. [Frozen trial protocol](../../docs/experiments/m3/manifest.json)

**PENDING / NOT MEASURED** — trial and failure outcomes.
