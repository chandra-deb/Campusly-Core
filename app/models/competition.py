from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, UniqueConstraint, Index, Column, func
from sqlalchemy import Integer, String, Float, ForeignKey, DateTime, Enum as SAEnum

from app.models.enums import PlatformType

if TYPE_CHECKING:
    from app.models.student import Student
    from app.models.activity import Activity


class CompetitionProfile(SQLModel, table=True):
    """
    Links a student's CAMS identity to an external competition platform profile.
    """
    __tablename__ = "competition_profiles"  # type: ignore
    __table_args__ = (
        UniqueConstraint("student_id", "platform", name="uq_student_platform"),
        UniqueConstraint("platform", "handle", name="uq_platform_handle"),
        Index("idx_competition_profiles_student", "student_id"),
        Index("idx_competition_profiles_platform_handle", "platform", "handle"),
    )
    
    id: Optional[int] = Field(default=None, primary_key=True)
    
    student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        )
    )
    
    # E.g., "HACKERRANK", "CODECHEF"
    platform: PlatformType = Field(sa_column=Column(SAEnum(PlatformType), index=True, nullable=False))
    
    # E.g., "huanghouhann"
    handle: str = Field(max_length=255, index=True)
    
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc)
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc)
    )

    student: Optional["Student"] = Relationship()


class CompetitionResult(SQLModel, table=True):
    """
    A single student's result in a specific competition activity.
    Imported from external platforms after the contest ends.
    """
    __tablename__ = "competition_results"  # type: ignore
    __table_args__ = (
        UniqueConstraint("activity_id", "student_id", name="uq_activity_student_result"),
        Index("idx_competition_results_activity", "activity_id"),
        Index("idx_competition_results_student", "student_id"),
        Index("idx_competition_results_activity_rank", "activity_id", "rank"),
    )
    
    id: Optional[int] = Field(default=None, primary_key=True)
    
    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        )
    )
    
    student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        )
    )
    
    # Snapshot of the platform and handle at the time of the event
    platform: PlatformType = Field(sa_column=Column(SAEnum(PlatformType), nullable=False))
    handle: str = Field(max_length=255)
    
    # External result metrics
    rank: Optional[int] = Field(default=None)
    score: Optional[float] = Field(default=None)
    time_taken: Optional[float] = Field(default=None)
    platform_index: Optional[int] = Field(default=None)
    avatar_url: Optional[str] = Field(default=None, max_length=1000)
    
    # Epoch timestamp from platform or translated to datetime
    result_timestamp: Optional[datetime] = Field(
        sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc)
    )

    activity: Optional["Activity"] = Relationship()
    student: Optional["Student"] = Relationship()

