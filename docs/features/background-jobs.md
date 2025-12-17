# Background Jobs

## Summary

CAMS uses **APScheduler** to handle scheduled background tasks that need to run at specific times without user interaction.

## Problem

When an activity's registration period ends (`registration_end` timestamp passes), all waitlist entries should be automatically expired. This cannot be triggered by user action—it must happen automatically based on time.

## Solution

Use APScheduler with **exact-time scheduling**:
- When an activity is published, schedule a job to run at exactly `registration_end`
- The job marks all waiting entries as `expired`
- Future: Send notifications to affected students

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                      FastAPI Application                         │
│                                                                  │
│  ┌──────────────┐      ┌─────────────────────────────────────┐  │
│  │   Startup    │      │         APScheduler                 │  │
│  │   Event      │─────▶│  - BackgroundScheduler              │  │
│  │              │      │  - In-memory jobstore               │  │
│  └──────────────┘      │  - Async executor                   │  │
│         │              └─────────────────────────────────────┘  │
│         │                            │                          │
│         ▼                            ▼                          │
│  ┌──────────────┐      ┌─────────────────────────────────────┐  │
│  │ Re-schedule  │      │     Scheduled Jobs                  │  │
│  │ existing     │      │                                     │  │
│  │ activities   │      │  waitlist_expire_42  → Dec 5, 18:00 │  │
│  └──────────────┘      │  waitlist_expire_57  → Dec 8, 12:00 │  │
│                        │  waitlist_expire_63  → Dec 10, 09:00│  │
│                        └─────────────────────────────────────┘  │
│                                      │                          │
│                                      ▼ (at scheduled time)      │
│                        ┌─────────────────────────────────────┐  │
│                        │  expire_waitlist_for_activity()     │  │
│                        │  - Update waitlist status           │  │
│                        │  - (Future) Send notifications      │  │
│                        └─────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
```

---

## Why APScheduler Over Alternatives?

| Option | Verdict | Reason |
|--------|---------|--------|
| **APScheduler** | ✅ Chosen | Lightweight, Python-native, exact-time scheduling |
| Celery | ❌ | Overkill for ~10 scheduled jobs, needs Redis/RabbitMQ |
| Database Triggers | ❌ | Can't trigger on time passing, can't send notifications |
| Cron Jobs | ❌ | External dependency, less precise |
| Lazy Expiration | ❌ | Doesn't actually clean up, need to filter everywhere |

---

## Scheduled Jobs

### 1. Waitlist Expiration

**Job ID:** `waitlist_expire_{activity_id}`

**Trigger:** Runs exactly at `activity.registration_end`

**Action:**
1. Query all waitlist entries for the activity with `status = WAITING`
2. Update their status to `EXPIRED`
3. (Future) Send notifications to affected students

**Scheduled When:** Activity is published via `publish_activity()` service

---

## File Structure

```
app/
├── core/
│   └── scheduler.py          # APScheduler instance & configuration
├── services/
│   └── scheduler_service.py  # Job scheduling & execution logic
└── main.py                   # Startup: start scheduler, re-schedule jobs
```

---

## Components

### `app/core/scheduler.py`

Initializes the APScheduler instance with:
- `BackgroundScheduler` - Runs jobs in background threads
- `AsyncIOExecutor` - Supports async job functions
- UTC timezone

### `app/services/scheduler_service.py`

Contains all job-related logic:

| Function | Purpose |
|----------|---------|
| `schedule_waitlist_expiration()` | Schedule expiration for a specific activity |
| `expire_waitlist_for_activity()` | The job that runs - expires waitlist entries |
| `reschedule_all_pending_expirations()` | Re-schedule all on server restart |

### `app/main.py` (Startup)

```python
@app.on_event("startup")
async def startup():
    scheduler.start()
    await reschedule_all_pending_expirations(session)

@app.on_event("shutdown") 
async def shutdown():
    scheduler.shutdown()
```

---

## Job Lifecycle

```
┌───────────────────────────────────────────────────────────────┐
│                    Activity Published                          │
│                           │                                    │
│                           ▼                                    │
│         schedule_waitlist_expiration(activity_id,              │
│                                      registration_end)         │
│                           │                                    │
│                           ▼                                    │
│              Job added to APScheduler                          │
│              ID: waitlist_expire_{activity_id}                 │
│              Run at: registration_end (UTC)                    │
│                           │                                    │
│                    ─ ─ ─ ─│─ ─ ─ ─  (time passes)              │
│                           │                                    │
│                           ▼                                    │
│         At registration_end: Job fires                         │
│                           │                                    │
│                           ▼                                    │
│         expire_waitlist_for_activity(activity_id)              │
│         - UPDATE waitlist SET status='expired'                 │
│           WHERE activity_id = X AND status = 'waiting'         │
│                           │                                    │
│                           ▼                                    │
│         (Future) Send notifications to students                │
└───────────────────────────────────────────────────────────────┘
```

---

## Server Restart Handling

APScheduler uses an **in-memory jobstore**, so scheduled jobs are lost on server restart.

**Solution:** On startup, re-schedule all pending expirations:

```python
async def reschedule_all_pending_expirations(session: AsyncSession):
    """
    Query all published activities where:
    - registration_end > NOW() (still in future)
    
    For each, schedule the expiration job.
    """
```

**Why this approach?**
- Simple, no additional database table
- Max ~10 activities at a time - trivial to re-schedule
- `registration_end` cannot be modified after publish

---

## Edge Cases

| Scenario | Handling |
|----------|----------|
| Server restarts | `reschedule_all_pending_expirations()` on startup |
| Activity cancelled | Job runs but finds nothing to expire (harmless) |
| `registration_end` in past on startup | Query filters `WHERE registration_end > NOW()` |
| Same activity scheduled twice | Won't happen - only scheduled on publish |
| Job fails | APScheduler can retry (configurable) |

---

## Future Enhancements

| Feature | Status | Description |
|---------|--------|-------------|
| Notifications | ⏳ Planned | Email/push when waitlist expires |
| Cancel job on activity cancel | ⏳ Planned | Remove scheduled job when activity cancelled |
| Detailed logging | ⏳ Planned | Log job scheduling and execution |
| Job monitoring | ⏳ Future | Dashboard to view scheduled jobs |

---

## Technical Details

### Timezone

All times are in **UTC**. The scheduler is configured with `timezone='UTC'`.

### Job ID Convention

```
waitlist_expire_{activity_id}
```

Example: `waitlist_expire_42`, `waitlist_expire_157`

### Dependencies

```toml
# pyproject.toml
apscheduler = ">=3.10.0"
```

---

## Related Documentation

- [Registration & Waitlist](./registration.md) - Waitlist business logic
- [Activities](./activities.md) - Activity lifecycle and publishing
