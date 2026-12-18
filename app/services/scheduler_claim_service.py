"""Cross-worker execution claims for APScheduler jobs.

Every Gunicorn worker starts the in-memory scheduler and reconstructs the same
pending jobs. A unique database claim keyed by job id + stable occurrence token
ensures only one worker executes a due job.
"""

from datetime import datetime, timezone
import logging

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.database import async_session_maker
from app.models.scheduler_job_claim import SchedulerJobClaim

logger = logging.getLogger(__name__)


def build_claim_key(job_id: str, occurrence: str) -> str:
    return f"{job_id}:{occurrence}"


async def claim_scheduled_job(job_id: str, claim_key: str) -> bool:
    """Return True for the single worker that wins this scheduled run."""
    try:
        async with async_session_maker() as session:
            stmt = (
                pg_insert(SchedulerJobClaim)
                .values(
                    claim_key=claim_key,
                    job_id=job_id,
                    created_at=datetime.now(timezone.utc),
                )
                .on_conflict_do_nothing(index_elements=[SchedulerJobClaim.claim_key])
                .returning(SchedulerJobClaim.claim_key)
            )
            result = await session.execute(stmt)
            claimed = result.scalar_one_or_none() is not None
            await session.commit()
            return claimed
    except Exception:
        logger.exception("Failed to claim scheduled job %s (%s)", job_id, claim_key)
        return False


async def release_scheduled_job_claim(claim_key: str) -> None:
    """Release a claim after a failure so an explicit retry can run."""
    try:
        async with async_session_maker() as session:
            await session.execute(
                delete(SchedulerJobClaim).where(
                    SchedulerJobClaim.claim_key == claim_key
                )
            )
            await session.commit()
    except Exception:
        logger.exception("Failed to release scheduled job claim %s", claim_key)
