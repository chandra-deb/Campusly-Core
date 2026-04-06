"""Registration evaluation model - AI advisory output for pending approvals."""

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import Column, DateTime, ForeignKey, Integer, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.models.enums import EvaluationJobStatus, EvaluationRecommendation

class RegistrationEvaluation(SQLModel, table=True):
    """
    AI advisory evaluation for a registration application.

    Important: Registration status transitions remain human-controlled.
    This table stores recommendation data only.
    """
    __tablename__ = "registration_evaluations"

    id: Optional[int] = Field(default=None, primary_key=True)
    
    # 1:1 Relationship with ActivityRegistration
    registration_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activity_registrations.id", ondelete="CASCADE"),
            unique=True,
            index=True,
            nullable=False,
        ),
        description="Registration being evaluated.",
    )
    
    # Raw input data to evaluate
    evaluation_input: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
        description="Snapshot of prompt input (questions, answers, and metadata).",
    )

    # Job tracking
    job_status: EvaluationJobStatus = Field(
        default=EvaluationJobStatus.PENDING,
        index=True,
        sa_column_kwargs={"nullable": False},
    )
    
    # AI Output Fields (populated asynchronously)
    score: Optional[int] = Field(
        default=None, 
        ge=0, le=100,
        description="Score out of 100 assigned by the AI evaluator."
    )
    recommendation: Optional[EvaluationRecommendation] = Field(
        default=None,
        sa_column_kwargs={"nullable": True},
    )
    confidence_score: Optional[float] = Field(
        default=None, 
        ge=0.0, le=1.0,
        description="AI confidence estimate between 0.0 and 1.0.",
    )
    reasoning: Optional[str] = Field(
        default=None,
        description="Short rationale shown to reviewers.",
    )
    model_name: Optional[str] = Field(default=None, max_length=120)
    prompt_version: Optional[str] = Field(default=None, max_length=64)
    evaluated_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    error_log: Optional[str] = Field(
        default=None,
        description="Failure details for retry/debug.",
    )

    # Timestamps
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False),
    )

