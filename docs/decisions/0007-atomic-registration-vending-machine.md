# ADR-0007: Atomic Registration "Vending Machine" Pattern

> **Historical record; reviewed 16 November 2026.** The current implementation
> differs from the receipt TTL and withdrawal model below. Its “absolute
> fairness,” microsecond-order and performance claims are not established by the
> current source review. For verified behavior, reproduced limitations and
> proposed changes, read the
> [registration consistency review](../reviews/registration-consistency-and-research.md).

## Status
Accepted

## Date
2025-12-26

## Context
During registration for popular activities, the system faces "Thundering Herd" bursts where 500+ users attempt to register at the exact same second.

The original implementation used PostgreSQL pessimistic locking (`SELECT FOR UPDATE`). This resulted in:
1.  **Deadlocks:** Multiple threads waiting for the same row lock.
2.  **Latency:** 504 timeouts as users waited for the lock queue.
3.  **Scalability Bottlenecks:** The database could only process ~50 registrations per second sequentially.

## Decision
We have implemented a **Redis-First Atomic Vending Machine** pattern.

### 1. Atomic Lua Allocation
Instead of database locks, spot allocation happens inside a single-threaded Redis Lua script.
- **Why:** Redis is single-threaded, ensuring that increments and capacity checks are 100% atomic without disk I/O.
- **Fairness:** Uses `redis.call("TIME")` inside the script to capture the precise microsecond of arrival.

### 2. Receipt-Based eventual consistency
The API returns a result immediately based on the Redis decision. 
- **The Receipt:** A Redis key with a 10-minute TTL that acts as the source of truth for the UI while Postgres is being updated.
- **The Stream:** Full registration details are pushed to a Redis Stream.

### 3. Background Worker
A separate worker process reads from the stream and saves the records to PostgreSQL.
- **Reliability:** If the database is busy, the worker retries. The messages stay in the stream until acknowledged (`XACK`).

## Consequences

### Positive
- **Extreme Speed:** API responses drop from >2s to <30ms under load.
- **Absolute Fairness:** First-come-first-served is guaranteed at the microsecond level.
- **Database Safety:** Zero thundering herd load on PostgreSQL.

### Negative
- **Eventual Consistency:** The database record might not exist for a few seconds after the user is told they are registered.
- **10-Minute Lock:** Users cannot withdraw for 10 minutes to prevent "Record Not Found" errors during the sync gap.

### Mitigations
- **Override Status:** `GET /for-student` checks Redis receipts before Postgres.
- **is_pending flag:** Frontend uses this flag to disable management buttons during the sync window.

## Related
- [Registration Feature Guide](../features/registration.md)
- [Flutter Migration Guide](../FLUTTER_REGISTRATION_MIGRATION_GUIDE.md)
