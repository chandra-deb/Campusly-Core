"""
APScheduler configuration for background job scheduling.

This module initializes the scheduler used for time-based background tasks
like waitlist expiration when registration periods close.

Key concepts:
- BackgroundScheduler: Runs jobs in background threads
- ThreadPoolExecutor: Executes job functions in thread pool
- In-memory jobstore: Jobs are lost on restart (re-scheduled on startup)
- UTC timezone: All scheduled times use UTC for consistency
"""
from datetime import timezone
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.executors.pool import ThreadPoolExecutor

# Configure executors
# Thread pool for running jobs (async is handled within job via asyncio.run)
executors = {
    "default": ThreadPoolExecutor(max_workers=5),
}

# Job defaults
job_defaults = {
    "coalesce": True,  # Combine multiple missed executions into one
    "max_instances": 1,  # Only one instance of each job can run at a time
    "misfire_grace_time": 60 * 5,  # 5 minutes grace period for misfired jobs
}

# Create the scheduler instance
# Uses in-memory jobstore (default) - jobs are re-scheduled on startup
scheduler = BackgroundScheduler(
    executors=executors,
    job_defaults=job_defaults,
    timezone=timezone.utc,
)
