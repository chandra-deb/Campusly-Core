"""Cross-worker claim records for APScheduler job executions."""

from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, String, func
from sqlmodel import Field, SQLModel


class SchedulerJobClaim(SQLModel, table=True):
    """A claimed scheduled occurrence; unique key ensures one worker executes it."""

    __tablename__ = "scheduler_job_claims"  # type: ignore

    claim_key: str = Field(
        sa_column=Column(String(255), primary_key=True),
        description="job_id plus stable occurrence token",
    )
    job_id: str = Field(max_length=200)
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
