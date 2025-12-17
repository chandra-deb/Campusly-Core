# Topic: Background Jobs & Scheduled Tasks

## Summary
Background jobs are tasks that run independently of user requests. They handle time-based operations, cleanup tasks, and async processing that shouldn't block the main request-response cycle.

## Key Learnings

### When You Need Background Jobs
- **Time-based state changes**: Expire waitlists when registration closes
- **Periodic cleanup**: Remove stale sessions, expired tokens
- **Async processing**: Send emails, generate reports, process uploads
- **Scheduled notifications**: Remind users about upcoming events

### Lazy vs Eager Expiry

| Approach | How it Works | Pros | Cons |
|----------|--------------|------|------|
| **Lazy** | Check/update only when data is accessed | No extra infrastructure | Data becomes stale if trigger never happens |
| **Eager** | Background job periodically updates data | Data is always accurate | Requires job scheduler infrastructure |

### Common Background Job Tools for Python

1. **APScheduler** - Lightweight, integrates well with FastAPI
   - Good for: Simple periodic tasks, in-process scheduling
   - Limitation: Jobs lost if server restarts (unless using job store)

2. **Celery** - Industry standard, distributed task queue
   - Good for: Large scale, distributed workers, complex workflows
   - Requires: Redis or RabbitMQ as message broker

3. **Dramatiq** - Modern alternative to Celery
   - Good for: Simpler API than Celery, good defaults
   - Requires: Redis or RabbitMQ

4. **Database-level** - `pg_cron` (PostgreSQL), MySQL Events
   - Good for: Pure SQL operations, no Python needed
   - Limitation: Logic lives in database, harder to test

5. **Arq** - Async-native (asyncio), uses Redis
   - Good for: FastAPI/async codebases
   - Lightweight alternative to Celery

## Code Patterns

### APScheduler with FastAPI (Basic Pattern)
```python
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

scheduler = AsyncIOScheduler()

async def expire_stale_waitlists():
    """Run every 5 minutes to expire waitlists past registration_close."""
    async with get_session() as session:
        stmt = (
            update(RegistrationWaitlist)
            .where(
                RegistrationWaitlist.status == WaitlistStatus.WAITING,
                RegistrationWaitlist.activity_id.in_(
                    select(Activity.id)
                    .where(Activity.registration_close < datetime.utcnow())
                )
            )
            .values(status=WaitlistStatus.EXPIRED)
        )
        await session.exec(stmt)
        await session.commit()

# In FastAPI startup
@app.on_event("startup")
async def start_scheduler():
    scheduler.add_job(
        expire_stale_waitlists,
        IntervalTrigger(minutes=5),
        id="expire_waitlists",
        replace_existing=True
    )
    scheduler.start()

@app.on_event("shutdown")
async def stop_scheduler():
    scheduler.shutdown()
```

### Event-Driven Scheduling (Schedule at exact time)
```python
from apscheduler.triggers.date import DateTrigger

async def schedule_waitlist_expiry(activity_id: int, expire_at: datetime):
    """Schedule expiry job when activity is published."""
    scheduler.add_job(
        expire_activity_waitlist,
        DateTrigger(run_date=expire_at),
        args=[activity_id],
        id=f"expire_waitlist_{activity_id}",
        replace_existing=True
    )
```

## Common Mistakes

### ❌ Relying solely on lazy expiry for user-facing states
```python
# Problem: If no one withdraws, waitlist students are never notified
if activity.registration_close and datetime.utcnow() > activity.registration_close:
    # This only runs during promotion, not automatically!
    await expire_waitlist(...)
```

### ❌ Coupling cleanup to random read operations
```python
# Problem: Admin viewing list triggers cleanup — slow, unpredictable
async def get_activity_registrations(...):
    await cleanup_expired_entries()  # Don't do this!
    return await fetch_registrations()
```

### ✅ Use background jobs for time-based transitions
```python
# Correct: Dedicated job handles expiry independently
@scheduler.scheduled_job('interval', minutes=5)
async def cleanup_job():
    await expire_all_stale_waitlists()
```

### ❌ Thinking database triggers can fire on time
```python
# WRONG: This is NOT possible in PostgreSQL!
# "When current_time = registration_end, do X"
# Triggers only fire on INSERT/UPDATE/DELETE, not on time passing
```

### ❌ Using interval polling when exact-time is better
```python
# Wasteful: Checking every 5 minutes for 10 activities
scheduler.add_job(check_all_activities, 'interval', minutes=5)

# Better: Schedule exact time for each activity
scheduler.add_job(
    expire_waitlist,
    'date',
    run_date=activity.registration_end,  # Runs at exact time
    id=f"waitlist_expire_{activity.id}"
)
```

## Critical Insights

### Insight: Exact-Time vs Interval Scheduling
**Date:** 2025-11-30

**The Problem:**
Initially considered running a job every 5 minutes to check for expired registrations.

**The Realization:**
With only ~10 activities max, scheduling an exact-time job for each is far more elegant:
- Zero delay (runs at exactly `registration_end`)
- Zero wasted checks (only runs when needed)
- Easy to understand ("at 6 PM, expire waitlist for activity 42")

**Why It Matters:**
Interval polling is a "catch-all" approach — good when you have thousands of items to check. For small, predictable workloads, exact-time scheduling is cleaner and more efficient.

### Insight: Database Triggers ≠ Time-Based Scheduling
**Date:** 2025-11-30

**The Problem:**
Considered using PostgreSQL triggers to expire waitlists when registration closes.

**The Realization:**
Database triggers fire on **data events** (INSERT, UPDATE, DELETE), not on **time events**. There's no way to say "at 6 PM, run this trigger."

**Why It Matters:**
This clarified the tool selection: APScheduler for time-based scheduling, triggers for data-reactive logic. Use the right tool for the right job.

### Insight: In-Memory Jobs Are Fine with Re-scheduling
**Date:** 2025-11-30

**The Problem:**
APScheduler's default in-memory jobstore loses jobs on server restart.

**The Realization:**
For CAMS, we have at most ~10 activities with future `registration_end`. On startup, we can query the database and re-schedule them in milliseconds. No need for a persistent jobstore table.

**Why It Matters:**
Sometimes the "simple workaround" is actually the right solution. Adding infrastructure (persistent jobstore) for 10 items is over-engineering.

## Trade-offs to Consider

| Factor | Lazy Expiry | Background Job |
|--------|-------------|----------------|
| Infrastructure | None | Scheduler + persistence |
| Data accuracy | Stale until triggered | Always fresh |
| Complexity | Simple | Medium |
| Testability | Easy | Requires mocking scheduler |
| Scalability | Fine | Better (can distribute) |

## APScheduler Trigger Types

| Trigger | When to Use | Example |
|---------|-------------|---------|
| `'date'` | One-time job at specific datetime | Expire waitlist at `registration_end` |
| `'interval'` | Recurring job every X time | Cleanup every hour |
| `'cron'` | Recurring at specific schedule | Daily report at midnight |

## Resources
- [APScheduler Documentation](https://apscheduler.readthedocs.io/)
- [Celery Documentation](https://docs.celeryproject.org/)
- [FastAPI Background Tasks](https://fastapi.tiangolo.com/tutorial/background-tasks/)

## Date Last Updated
2025-11-30
