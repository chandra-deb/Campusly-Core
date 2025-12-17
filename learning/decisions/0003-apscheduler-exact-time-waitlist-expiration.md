# LDR-0003: APScheduler with Exact-Time Scheduling for Waitlist Expiration

## Date
2025-11-30

## Status
Accepted

## Context
When an activity's registration period ends (`registration_end` timestamp passes), all waitlist entries should be automatically expired. This is a time-based state change that cannot be triggered by user action.

### The Problem
- Waitlist entries stay `WAITING` forever if no one withdraws
- Students see "Waiting" status but will never be promoted — confusing UX
- Need automatic expiration at exactly `registration_end` time

### Constraints
- University system, max ~10 published activities at any time
- Want notifications in the future
- Need precise timing (not "within 5 minutes")
- Want testable Python code (not hidden in database)

### Alternatives Considered

1. **Lazy Expiration (filter on access)**
   - ❌ Doesn't actually update database
   - ❌ Can't send notifications
   - ❌ "Workaround" mindset

2. **Interval Polling (check every 5 min)**
   - ❌ Up to 5-minute delay
   - ❌ Wastes resources checking repeatedly
   - ❌ Runs even when nothing to do

3. **Database Triggers**
   - ❌ Can't trigger on time passing (only data changes)
   - ❌ Would need `pg_cron` extension
   - ❌ Can't send notifications easily
   - ❌ Business logic hidden in database

4. **Celery**
   - ❌ Overkill for ~10 scheduled jobs
   - ❌ Requires Redis/RabbitMQ infrastructure

5. **APScheduler with Exact-Time (`'date'` trigger)**
   - ✅ Runs at exactly `registration_end`
   - ✅ Zero wasted resources
   - ✅ Easy to add notifications later
   - ✅ All Python, testable code

## Decision
Use **APScheduler** with exact-time scheduling:
- When activity is published, schedule a job at `registration_end` time
- Job ID: `waitlist_expire_{activity_id}`
- Job function: Mark all `WAITING` entries as `EXPIRED`
- On server restart: Re-schedule from database (no persistent jobstore)

## Why (Reasoning)
- **Precision:** Job runs at exact time, no delay
- **Efficiency:** Only runs when needed, no polling
- **Simplicity:** No external infrastructure (Redis/RabbitMQ)
- **Extensibility:** Easy to add notifications in job function
- **Visibility:** All code in repository, testable
- **Scale-appropriate:** ~10 jobs doesn't need Celery

### Why not persistent jobstore?
- Max ~10 activities to re-schedule on startup — trivial
- `registration_end` is immutable after publish
- Avoids adding a new database table
- Simpler architecture

## How (Implementation)

### File Structure
```
app/
├── core/scheduler.py           # APScheduler instance
├── services/scheduler_service.py  # Job scheduling & execution
└── main.py                     # Startup/shutdown hooks
```

### Key Components
1. **Scheduler Setup:** `BackgroundScheduler` with in-memory jobstore, UTC timezone
2. **On Publish:** Call `schedule_waitlist_expiration(activity_id, registration_end)`
3. **On Startup:** Query pending activities, re-schedule their jobs
4. **On Shutdown:** Gracefully stop scheduler

### Job ID Convention
```
waitlist_expire_{activity_id}
```

## Consequences

### Positive
- Precise timing — no delay
- Efficient — no wasted checks
- Easy to understand — "at 6 PM, do X"
- Easy to extend — add notifications later
- Testable — mock the scheduler in tests

### Negative
- Jobs lost on restart (mitigated by re-scheduling)
- Single process only (acceptable for ~10 jobs)
- If server down at job time, job won't run (acceptable for MVP)

### Trade-offs Accepted
- Chose simplicity over distributed resilience
- Chose re-schedule on startup over persistent jobstore
- Chose APScheduler over Celery (right-sized for workload)

## Related
- [ADR-0002: APScheduler for Background Jobs](../../docs/decisions/0002-apscheduler-for-background-jobs.md)
- [Background Jobs Docs](../../docs/features/background-jobs.md)
- [Daily Log 2025-11-30](../daily/2025-11/2025-11-30.md)
