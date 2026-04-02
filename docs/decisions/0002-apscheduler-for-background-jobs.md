# ADR-0002: APScheduler for Background Jobs

## Status

Superseded by ADR-0006

## Date

2025-11-30

## Superseded By

- [ADR-0006: AsyncIOScheduler for Database Operations](./0006-async-scheduler-for-database-ops.md)
- Superseded scope: scheduler runtime implementation (`BackgroundScheduler` -> `AsyncIOScheduler`)
- Still valid from this ADR: choosing APScheduler as the scheduling library for CAMS

## Context

When an activity's registration period ends, all waitlist entries should be automatically expired. This requires running code at a specific time without user interaction.

**The challenge:** How do we run code at a specific time in a FastAPI application?

### Options Considered

1. **Celery + Redis/RabbitMQ**
   - Industry standard for task queues
   - Supports scheduled tasks via Celery Beat
   - Requires additional infrastructure (Redis/RabbitMQ)
   - Heavyweight for our use case (~10 scheduled jobs max)

2. **APScheduler**
   - Lightweight, Python-native scheduler
   - Can run in-process with FastAPI
   - Supports exact-time scheduling (`trigger='date'`)
   - No external dependencies
   - In-memory jobstore (jobs lost on restart)

3. **Database Triggers**
   - PostgreSQL triggers react to data changes
   - Cannot trigger on time passing (only on INSERT/UPDATE/DELETE)
   - Would need `pg_cron` extension for scheduled execution
   - Business logic hidden in database
   - Cannot send notifications easily

4. **Lazy Expiration (check on access)**
   - Filter expired entries when querying
   - No background job needed
   - Doesn't actually clean up data
   - Need to remember filter everywhere
   - Cannot trigger notifications

5. **External Cron Job**
   - System-level scheduling
   - Calls an API endpoint or runs a script
   - External dependency
   - Less precise timing

## Decision

Use **APScheduler** with exact-time scheduling.

Update (2025-12-26): The original `BackgroundScheduler` implementation was replaced by `AsyncIOScheduler` to align with async DB operations. See ADR-0006.

### Implementation

1. **Scheduler Setup:** `BackgroundScheduler` with in-memory jobstore
2. **Job Scheduling:** When activity is published, schedule job for `registration_end`
3. **Job Execution:** At scheduled time, expire all waitlist entries
4. **Server Restart:** Re-schedule all pending jobs on startup

### Job ID Convention

```
waitlist_expire_{activity_id}
```

### Code Location

```
app/
├── core/scheduler.py           # Scheduler instance
├── services/scheduler_service.py  # Job logic
└── main.py                     # Startup/shutdown hooks
```

## Consequences

### Positive

- **Lightweight:** No external infrastructure needed
- **Precise:** Jobs run at exactly the scheduled time
- **Python-native:** Easy to test, debug, maintain
- **Extensible:** Easy to add notifications later
- **Visible:** All code in repository, not hidden in database

### Negative

- **In-memory jobs:** Jobs lost on server restart (mitigated by re-scheduling on startup)
- **Single process:** Won't scale to multiple workers without coordination (acceptable for ~10 jobs)
- **Not distributed:** If server is down at scheduled time, job won't run (acceptable risk for MVP)

### Mitigations

| Risk | Mitigation |
|------|------------|
| Jobs lost on restart | Re-schedule from database on startup |
| Server down at job time | Acceptable for MVP; consider persistent jobstore later |
| Multiple workers | Not needed yet; can add job coordination later |

## Future Considerations

1. **Notifications:** Add email/push in job execution
2. **Persistent Jobstore:** If needed, use SQLAlchemy jobstore
3. **Monitoring:** Add job execution logging
4. **Activity Cancellation:** Cancel scheduled job when activity cancelled
