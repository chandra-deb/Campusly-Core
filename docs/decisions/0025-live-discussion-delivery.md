# ADR-0025 — Live discussion delivery

Both configurations use the same dispatcher, Redis Pub/Sub channels, REST API and PostgreSQL history. B0 terminates WebSockets in FastAPI. B1 terminates them in Go.

**IMPLEMENTED** — Workers lock one ready event with SKIP LOCKED. The event timestamp is its initial availability, retained when retries are delayed. Redis atomically sets a 24-hour event-ID marker and publishes metadata. Loss or expiration of the marker permits a duplicate after a lost database acknowledgement. A successful publish with zero listeners counts as dispatched. Durable recovery uses the sequence cursor.

**IMPLEMENTED (issuance)** — Sign 60-second HS256 subscription tickets with a dedicated random CHAT_SUBSCRIBE_KEY. This adds a shared secret to rotate but limits a compromised gateway to forging chat tickets. The gateway receives neither the login signing key nor the invitation key. Each ticket binds the student, activity and room. **PROPOSED** — Use the same 64-event queue, five-second write deadline and 30-second heartbeat timeout for both configurations. Revisit symmetric signing if independently operated gateways require verify-only keys.

**IMPLEMENTED** — The first socket frame carries the ticket, keeping it out of URL logs. Both configurations check the ticket against FastAPI again after the Redis subscribe acknowledgement and before the ready frame. This covers account disablement and deletion between ticket issuance and socket admission. It adds an HTTP request and database lookup per connection, outside the per-message broadcast path. Redis read errors or resubscription close the socket so a missed deletion requires fresh admission.
