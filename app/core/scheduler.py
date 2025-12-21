"""
APScheduler configuration for background job scheduling.

This module initializes the scheduler used for time-based background tasks
like waitlist expiration when registration periods close.

Key concepts:
- AsyncIOScheduler: Runs jobs on the main asyncio event loop
- Shared Context: Allows jobs to reuse the main app's DB connection pool
- In-memory jobstore: Jobs are lost on restart (re-scheduled on startup)
- UTC timezone: All scheduled times use UTC for consistency
"""
from datetime import timezone
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# Job defaults
job_defaults = {
    "coalesce": True,  # Combine multiple missed executions into one
    "max_instances": 1,  # Only one instance of each job can run at a time
    "misfire_grace_time": 60 * 5,  # 5 minutes grace period for misfired jobs
}

# Create the scheduler instance
# Uses AsyncIOScheduler to run on the main event loop
scheduler = AsyncIOScheduler(
    job_defaults=job_defaults,
    timezone=timezone.utc,
)
