# When a sent message loses its acknowledgement

Campusly engineering diary 002 · M1 · Draft for owner review

Suppose a student posts a meeting point. PostgreSQL commits the message, but the phone disconnects before it receives the response. The student sees a failed send. Sending the same text again could be a retry or a deliberate second post. Comparing text or client timestamps cannot distinguish those intentions.

## Implemented

The client allocates a UUID before its first send and keeps it when retrying. FastAPI locks the discussion row and checks membership, then looks for that sender's UUID in that room. Replaying the same request returns the stored message. Changing its content while reusing the UUID produces a conflict. A new request advances the room counter once. That sequence tells a reconnecting client where to resume.

```mermaid
flowchart LR
    A[New send] --> B[Lock room and check membership]
    R[Retry after disconnect] --> B
    B --> C{Sender key recorded?}
    C -->|Matching send| D[Return original ID and sequence]
    C -->|New key| E[Commit counter, message and outbox together]
    C -->|Different content| F[Report conflict]
```

There is a second ambiguous outcome when a president creates an activity. A durable pending bit survives a room-creation failure. A recovery request locks the activity and checks whether its room already exists. Clearing the bit in the room transaction also makes it possible to distinguish an interrupted creation from an intentional hard deletion.

## Tested

In a disposable database, an injected outbox constraint rejected a message event. History stayed empty. After removing the fault, simultaneous retries produced one created response and the other requests returned the same record. A fresh API process read the subsequent replies using a sequence cursor. These observations establish the tested persistence behavior. A busy-room benchmark would be needed to quantify the cost of serializing sends. [M1 evidence](../../docs/engineering/M1_IMPLEMENTATION.md) · [Cloud report §3](../../docs/reports/CLOUD_REPORT_DRAFT.md)

**Proposed.** A future consumer can use each outbox event's ID to deduplicate deliveries. Live fanout and its latency remain unmeasured.
