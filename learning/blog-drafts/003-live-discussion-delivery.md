# What happens after a discussion message commits?

Draft for owner review. A student can disconnect between the database commit and the live notification. The outbox worker publishes a pointer containing the sequence and entity ID. On return the student can request every message after their last durable sequence. Sending the message text through Redis would duplicate sensitive content without improving recovery.

**IMPLEMENTED** — PostgreSQL retains a deletion event with the old room ID. The worker can publish it without joining the erased room. A Redis outage leaves the row eligible for retry after a delay. The initial one-second delay doubles up to 64 seconds.

[Delivery diagram](../../docs/engineering/ARCHITECTURE.md) · [Decision and retry limits](../../docs/decisions/0025-live-discussion-delivery.md). Performance remains PENDING / NOT MEASURED.

**IMPLEMENTED** — The invitation is used to join. A joined student then asks FastAPI for a fresh subscription ticket. Sharing the login signing key would give the gateway unnecessary authority, so the two ticket types use independent keys.

**IMPLEMENTED** — Each FastAPI socket subscribes to its room through Redis. The client waits for a ready frame before requesting missed history. A slow writer has a bounded queue so that the dispatcher can keep publishing.

**IMPLEMENTED** — The Go process uses the same wire protocol as FastAPI. Its health endpoint pings Redis. Both disconnect a client whose queue fills. A short-lived credential limits admission, while the room deletion event closes an existing subscription.

**OBSERVED** — The B0 loopback smoke check delivered one ID to both listeners. After the second listener disconnected, its next history request returned the missed message. Deleting the room then closed both sockets and a fresh ticket request returned 404.

**IMPLEMENTED** — The loopback client records each HTTP acknowledgement and each subscriber receipt against the same monotonic clock. A receipt can precede observation of the HTTP acknowledgement. Its signed interval stays in the data.

A ticket can still have time left when its room is erased. If deletion is published before the socket subscribes, Pub/Sub cannot replay it. **IMPLEMENTED** — both listeners subscribe first and ask FastAPI to check the room again before announcing readiness. The smoke test keeps an unexpired ticket across deletion and tries it on a new socket.

**IMPLEMENTED** — A process-local counter records queue-overflow disconnects without logging the room or its messages. A disconnect on its own cannot establish that the queue filled. A stopped reader may still have operating-system buffer space.

**OBSERVED** — Taking EVAL permission away from the lab worker produced a committed message with one failed publication attempt. After permission was restored, the socket received the same canonical ID and PostgreSQL recorded dispatch on attempt two. [Reproduction and limits](../../docs/engineering/M2_IMPLEMENTATION.md)
