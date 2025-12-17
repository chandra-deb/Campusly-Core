# Things to Explore

Questions and topics I want to understand better.

---

## Database & Transactions
- [ ] How do database isolation levels (READ COMMITTED, SERIALIZABLE) affect locking strategy?
- [ ] What happens if `SELECT FOR UPDATE` times out? How to handle gracefully?
- [ ] How does PostgreSQL handle deadlocks?
- [ ] How does Postgres implement row-level locking internally?

## Python
- [ ] `datetime.utcnow()` is deprecated in Python 3.12+ — what's the replacement pattern?

## Background Jobs & Scheduling
- [ ] What happens when APScheduler job fails? Retry mechanisms?
- [ ] How to monitor scheduled jobs in production?
- [ ] AsyncIOExecutor in APScheduler for async job functions
- [ ] How do production systems handle scheduled state transitions at scale?
- [ ] Celery vs APScheduler at scale — when to upgrade?

## Redis & Message Queues
- [ ] How does Redis Streams handle disk persistence? WAL? AOF?
- [ ] What happens if consumer crashes mid-processing? Is message re-delivered?
- [ ] Consumer group pending list (PEL) — how to monitor and clean up?
- [ ] Max stream size limits — when to use `MAXLEN` for trimming?
- [ ] Celery vs Redis Streams — when to choose which?
- [ ] Kafka vs Redis Streams — when does Redis fall short?
- [ ] BullMQ (Node.js Redis queue) — what features do we miss?
- [ ] Dead Letter Queue (DLQ) patterns for failed messages
- [ ] Priority queues in Redis — sorted sets vs multiple streams?
- [ ] Circuit breaker patterns for queue systems

## Distributed Systems
- [ ] Learn about distributed locks (Redis RedLock) for multi-server deployments
- [ ] Eventual consistency vs. Strong consistency trade-offs

## Attendance Systems
- [ ] How does Chaoxing handle attendance? What anti-cheat measures do they use?
- [ ] WebSocket implementation for rotating QR codes — complexity and patterns?
- [ ] Device fingerprinting techniques — what's reliable vs easily spoofed?
- [ ] Behavioral pattern detection — how to detect coordinated cheating?
- [ ] Indoor geolocation accuracy — is it viable for venues?
- [ ] How do event apps (concerts, conferences) handle attendance tracking?

## CAMS Features
- [ ] Should students be able to cancel their own waitlist entries?
- [ ] Should we prevent withdrawal from COMPLETED/CANCELLED activities?

## Real-World Systems
- [ ] Study: How does Ticketmaster handle millions of concurrent ticket requests?

## Authentication & Authorization
- [ ] When to use JWT vs HTTP Basic Auth in production?
- [ ] How to implement token refresh in mobile apps?
- [ ] Best practices for role-based access control (RBAC) at scale

## Frontend/Mobile Integration
- [ ] How does Flutter's Riverpod/Provider handle role-based state management?
- [ ] Best practices for caching `/me` response in mobile apps
- [ ] Offline-first patterns for mobile apps with backend sync

## Testing
- [ ] How to test FastAPI dependencies in isolation?
- [ ] Integration testing patterns for role-based endpoints

## API Design & Privacy
- [ ] How to add pagination to participant lists when there are 100+ participants?
- [ ] Should waitlist names be hidden in production for privacy?
- [ ] How do other systems (Eventbrite, Meetup) handle public participant lists?
- [ ] What's the performance impact of `selectinload` with many participants?
- [ ] Privacy regulations (GDPR, etc.) — what data should never be public?

---

*Last updated: 2025-12-11*