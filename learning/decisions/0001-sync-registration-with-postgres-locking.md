# LDR-0001: Synchronous Registration with Postgres Locking

## Date
2025-11-30

## Status
Accepted

## Context
We needed to design the activity registration system to handle:
1. Limited capacity (max participants)
2. Waitlist functionality
3. Concurrent registrations (multiple students clicking at the same time)
4. Multiple FastAPI workers in production (4+ processes)

Two main approaches were considered:
1. **Synchronous with Postgres locking** — Direct writes with `SELECT FOR UPDATE`
2. **Async with Redis queue** — Buffer requests in Redis, process in background

## Decision
We chose **synchronous registration with Postgres row-level locking**.

Key implementation details:
- Use `SELECT ... FOR UPDATE` to lock the Activity row during registration
- Two-phase validation: quick checks first (no lock), then capacity check (with lock)
- Enforce waitlist priority: new users cannot register if waitlist is not empty
- All critical operations (register, withdraw, promote) serialize through the same lock

## Why (Reasoning)

### Against Redis Queue Approach:
1. **"False Hope" Problem:**
   - With async queuing, users get "Request Received!" immediately
   - But they might not actually get the spot
   - Leads to angry users when they find out later they didn't get in

2. **Consistency Nightmare:**
   - Must keep Redis counters in sync with Postgres rows
   - If Redis says "5 spots left" but Postgres has 7, which is correct?
   - Distributed consistency is one of the hardest problems in CS

3. **Additional Infrastructure:**
   - Need Redis server, queue workers (Celery), monitoring
   - More points of failure

### For Postgres Locking:
1. **Immediate Feedback:**
   - Users know instantly if they got the spot
   - Critical for limited-inventory systems (concert tickets, course registration)

2. **Simplicity:**
   - Single source of truth (database)
   - No sync issues between systems
   - Easier to debug failures

3. **Sufficient Scale:**
   - Postgres handles 1000+ writes/sec easily
   - University scale (50k students) doesn't require Redis-level throughput
   - The bottleneck is row-level lock contention, which Redis doesn't solve

4. **Multi-Worker Safety:**
   - `SELECT FOR UPDATE` works across all workers
   - Database is the synchronization point, not Python memory

## How (Implementation)

### Critical Files:
- `app/services/registration_service.py`

### Key Code Patterns:

**1. Locking the Activity:**
```python
stmt = select(Activity).where(Activity.id == activity_id).with_for_update()
result = await session.exec(stmt)
locked_activity = result.first()
```

**2. Two-Phase Validation:**
```python
# Phase 1: Quick checks (no lock)
if activity.status != ActivityStatus.PUBLISHED:
    raise ValidationError(...)

# Phase 2: Lock and check capacity
stmt = select(Activity).where(...).with_for_update()
# ... accurate count with lock held ...
```

**3. Waitlist Priority Guard:**
```python
can_register = (
    current_count < max_participants 
    and waitlist_count == 0  # Must check!
)
```

## Consequences

### Positive:
- ✅ Users get immediate, definitive feedback
- ✅ No distributed consistency issues
- ✅ Simple architecture, easy to debug
- ✅ Works correctly with multiple workers

### Negative:
- ⚠️ Under extreme load (10k concurrent for same activity), some requests will timeout waiting for lock
- ⚠️ If database goes down, registration goes down (no queue buffer)

### Mitigations:
- If scale becomes an issue, add Redis for **read caching** (not write buffering)
- Add database connection pooling with appropriate limits
- Consider separate database replicas for read vs. write

## Future Considerations
If we ever need to scale beyond Postgres capacity:
1. First try: Redis for read caching (activity details, current count)
2. Second try: Sharding by organization or activity type
3. Last resort: Async queue with "reservation" pattern (hold spot for 5 min while processing)

## Related
- `docs/lessons/concurrency_and_system_design.md`
- `learning/topics/concurrency-patterns.md`
