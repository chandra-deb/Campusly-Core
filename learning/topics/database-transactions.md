# Topic: Database Transactions

## Summary
How to properly manage database transactions to ensure data consistency, especially in concurrent scenarios like activity registration.

## Key Learnings

### Transaction Atomicity
- Related changes must be in the **same transaction** (single commit)
- If server crashes mid-operation, partial commits leave inconsistent state
- Example: Withdrawal + Promotion must be atomic

### Two-Phase Pattern
1. **Quick validation (no lock)** — fail fast for common errors
2. **Capacity check (with lock)** — accurate count with serialization

### Pessimistic Locking
- `SELECT ... FOR UPDATE` locks the row until transaction completes
- Use sparingly — only when you actually need to modify based on current value
- In SQLAlchemy: `.with_for_update()`

## Code Patterns

### Pattern: Caller-Controlled Commits
```python
async def _helper_function(session, ..., auto_commit: bool = False):
    # Do work...
    session.add(something)
    
    if auto_commit:
        await session.commit()
    # Otherwise, caller is responsible for commit
```

### Pattern: Two-Phase Registration
```python
# Phase 1: Quick checks (no lock)
activity = await session.get(Activity, id)
if activity.status != PUBLISHED:
    raise ValidationError(...)  # Fail fast

# Phase 2: Lock and check capacity
stmt = select(Activity).where(...).with_for_update()
locked = await session.exec(stmt)
count = await count_registrations(...)
if count < max:
    # Register
```

## Common Mistakes

1. **Committing too early** — don't commit between related operations
2. **Forgetting to lock** — concurrent requests can overbook capacity
3. **Locking too much** — holding locks during validation wastes resources

## Resources
- SQLAlchemy async session docs
- PostgreSQL transaction isolation levels

## Date Last Updated
2025-11-30
