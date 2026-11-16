# Topic: Concurrency Patterns in Backend Systems

> These notes include an earlier preference for synchronous registration. The
> current code uses Redis admission and asynchronous PostgreSQL persistence;
> compare the approaches using the
> [16 November 2026 review](../../docs/reviews/registration-consistency-and-research.md)
> rather than treating the older verdict below as the current architecture.

## Summary
Patterns and techniques for handling concurrent requests safely in database-backed systems, particularly for limited-inventory scenarios like activity registration.

## Key Learnings

### 1. Pessimistic Locking with `SELECT ... FOR UPDATE`
- Locks the row at database level, not application level
- Works across multiple FastAPI workers (processes don't share memory)
- The database acts as the "traffic cop" — serializes access to locked rows
- Use for: inventory checks, capacity limits, anything with race condition risk

```python
# Lock the row before reading/modifying
stmt = select(Activity).where(Activity.id == activity_id).with_for_update()
result = await session.exec(stmt)
activity = result.first()
# ... modify activity ...
await session.commit()  # Lock released on commit
```

### 2. Two-Phase Validation Pattern
- **Phase 1 (No Lock):** Quick validation checks that fail fast
  - Check if activity exists
  - Check if published
  - Check registration window
  - Check for duplicate registrations
- **Phase 2 (With Lock):** Expensive operations requiring accuracy
  - Lock the resource
  - Count current registrations (accurate)
  - Make capacity decision

**Why?** Locks are expensive. Fail fast on common errors before acquiring locks.

### 3. The "Transaction Gap" Problem
When operations span multiple commits, there's a window for race conditions:

```
COMMIT #1 (withdrawal)
↓
⚠️ DANGER ZONE (gap) — DB shows inconsistent state
↓
COMMIT #2 (promotion)
```

**Solution:** Keep related operations in the SAME transaction.

### 4. Waitlist Fairness Guard
In limited-inventory systems with waitlists, new users must not "cut in line":

```python
# WRONG: Only checks capacity
if current_count < max_participants:
    register()

# RIGHT: Checks capacity AND empty waitlist
can_register = (
    current_count < max_participants 
    and waitlist_count == 0
)
```

### 5. Sync vs. Async Writes for Limited Inventory
| Approach | Pros | Cons |
|----------|------|------|
| **Synchronous (Postgres)** | Immediate feedback, simple, consistent | Slower under extreme load |
| **Async (Redis Queue)** | Fast response, handles burst traffic | "False Hope" problem, consistency issues |

**Verdict:** For university-scale registration, synchronous is preferred.
Use Redis for read caching, not write buffering.

## Code Patterns

### Pattern: Serialized Critical Section
```python
async def critical_operation(session, resource_id):
    # 1. Lock the resource
    stmt = select(Resource).where(Resource.id == resource_id).with_for_update()
    result = await session.exec(stmt)
    resource = result.first()
    
    # 2. Perform operations (safe from race conditions)
    # ...
    
    # 3. Commit (releases lock)
    await session.commit()
```

### Pattern: Helper with `auto_commit` Flag
```python
async def _helper_operation(session, ..., auto_commit: bool = False):
    # ... do work ...
    session.add(new_record)
    
    if auto_commit:
        await session.commit()
        await session.refresh(new_record)
    
    return new_record
```

Allows caller to control transaction boundaries.

## Common Mistakes

1. **Using Python locks with multiple workers** — Workers are separate processes, don't share memory
2. **Committing mid-transaction** — Creates gaps where race conditions can occur
3. **Checking only capacity, not waitlist** — Allows "line cutting"
4. **Not locking promotion operations** — Two withdrawals can promote the same person

## Resources
- [PostgreSQL: Explicit Locking](https://www.postgresql.org/docs/current/explicit-locking.html)
- [SQLAlchemy: with_for_update()](https://docs.sqlalchemy.org/en/20/orm/queryguide/query.html#sqlalchemy.orm.Query.with_for_update)
- [Designing Data-Intensive Applications](https://dataintensive.net/) — Chapter 7: Transactions

## Critical Insights

### Insight: Database as the Source of Truth for Locks
**Date:** 2025-11-30

**The Problem:**
How do you synchronize access across multiple Python processes (workers)?

**The Realization:**
The database IS the synchronization mechanism. `SELECT FOR UPDATE` sends a lock request to Postgres, which blocks other connections trying to lock the same row. Python processes wait at the SQL level, not the Python level.

**Why It Matters:**
This means your locking strategy works whether you have 1 worker or 100 workers, on 1 server or across multiple servers (as long as they share the same database).

**Example:**
```
Worker 1 (Process A): SELECT * FROM activities WHERE id=10 FOR UPDATE;  → Gets lock
Worker 2 (Process B): SELECT * FROM activities WHERE id=10 FOR UPDATE;  → WAITS
Worker 1: COMMIT;                                                        → Releases lock
Worker 2:                                                                → Now gets lock
```

## Date Last Updated
2025-11-30
