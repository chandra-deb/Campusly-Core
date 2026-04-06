"""
Registration evaluation service - AI advisory persistence logic.

This service enforces overwrite behavior by upserting on registration_id.
"""

from datetime import datetime, timezone
from typing import Any, Optional

import redis.asyncio as redis
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import NotFoundError, ValidationError
from app.models.activity_registration import ActivityRegistration
from app.models.enums import EvaluationJobStatus, EvaluationRecommendation
from app.models.registration_evaluation import RegistrationEvaluation
from app.schemas.registration import (
    FailedEvaluationInfo,
    FailedEvaluationsResponse,
    RetryFailedEvaluationResponse,
)
from app.services.registration_evaluation_queue_service import (
    RegistrationEvaluationQueueService,
)


class RegistrationEvaluationService:
    """Service for creating/updating AI evaluation rows."""

    @staticmethod
    async def upsert_evaluation(
        session: AsyncSession,
        registration_id: int,
        evaluation_input: dict[str, Any],
        job_status: EvaluationJobStatus,
        score: Optional[int] = None,
        recommendation: Optional[EvaluationRecommendation] = None,
        confidence_score: Optional[float] = None,
        reasoning: Optional[str] = None,
        model_name: Optional[str] = None,
        prompt_version: Optional[str] = None,
        evaluated_at: Optional[datetime] = None,
        error_log: Optional[str] = None,
    ) -> RegistrationEvaluation:
        """
        Insert or overwrite a registration evaluation.

        Overwrite semantics:
        - First call for registration_id inserts a row.
        - Subsequent calls for same registration_id update that row.
        """

        registration_stmt = select(ActivityRegistration.id).where(
            ActivityRegistration.id == registration_id
        )
        registration_result = await session.execute(registration_stmt)
        if registration_result.scalar_one_or_none() is None:
            raise NotFoundError(f"Registration with id {registration_id} not found")

        if job_status == EvaluationJobStatus.COMPLETED:
            if recommendation is None:
                raise ValidationError("recommendation is required when job_status is COMPLETED")
            if score is None:
                raise ValidationError("score is required when job_status is COMPLETED")
            if confidence_score is None:
                raise ValidationError(
                    "confidence_score is required when job_status is COMPLETED"
                )

        now = datetime.now(timezone.utc)

        insert_stmt = pg_insert(RegistrationEvaluation).values(
            registration_id=registration_id,
            evaluation_input=evaluation_input,
            job_status=job_status,
            score=score,
            recommendation=recommendation,
            confidence_score=confidence_score,
            reasoning=reasoning,
            model_name=model_name,
            prompt_version=prompt_version,
            evaluated_at=evaluated_at,
            error_log=error_log,
        )

        upsert_stmt = insert_stmt.on_conflict_do_update(
            index_elements=["registration_id"],
            set_={
                "evaluation_input": evaluation_input,
                "job_status": job_status,
                "score": score,
                "recommendation": recommendation,
                "confidence_score": confidence_score,
                "reasoning": reasoning,
                "model_name": model_name,
                "prompt_version": prompt_version,
                "evaluated_at": evaluated_at,
                "error_log": error_log,
                "updated_at": now,
            },
        ).returning(RegistrationEvaluation.id)

        upsert_result = await session.execute(upsert_stmt)
        evaluation_id = upsert_result.scalar_one()

        await session.commit()

        evaluation = await session.get(RegistrationEvaluation, evaluation_id)
        if not evaluation:
            raise NotFoundError(
                f"Evaluation for registration {registration_id} was not found after upsert"
            )
        return evaluation

    @staticmethod
    async def mark_processing(
        session: AsyncSession,
        registration_id: int,
        evaluation_input: dict[str, Any],
        model_name: Optional[str] = None,
        prompt_version: Optional[str] = None,
    ) -> RegistrationEvaluation:
        """Set evaluation row to PROCESSING state (upsert)."""

        return await RegistrationEvaluationService.upsert_evaluation(
            session=session,
            registration_id=registration_id,
            evaluation_input=evaluation_input,
            job_status=EvaluationJobStatus.PROCESSING,
            score=None,
            recommendation=None,
            confidence_score=None,
            reasoning=None,
            model_name=model_name,
            prompt_version=prompt_version,
            evaluated_at=None,
            error_log=None,
        )

    @staticmethod
    async def mark_completed(
        session: AsyncSession,
        registration_id: int,
        evaluation_input: dict[str, Any],
        score: int,
        recommendation: EvaluationRecommendation,
        confidence_score: float,
        reasoning: str,
        model_name: Optional[str] = None,
        prompt_version: Optional[str] = None,
    ) -> RegistrationEvaluation:
        """Set evaluation row to COMPLETED state with AI output (upsert)."""

        return await RegistrationEvaluationService.upsert_evaluation(
            session=session,
            registration_id=registration_id,
            evaluation_input=evaluation_input,
            job_status=EvaluationJobStatus.COMPLETED,
            score=score,
            recommendation=recommendation,
            confidence_score=confidence_score,
            reasoning=reasoning,
            model_name=model_name,
            prompt_version=prompt_version,
            evaluated_at=datetime.now(timezone.utc),
            error_log=None,
        )

    @staticmethod
    async def mark_failed(
        session: AsyncSession,
        registration_id: int,
        evaluation_input: dict[str, Any],
        error_log: str,
        model_name: Optional[str] = None,
        prompt_version: Optional[str] = None,
    ) -> RegistrationEvaluation:
        """Set evaluation row to FAILED state (upsert)."""

        return await RegistrationEvaluationService.upsert_evaluation(
            session=session,
            registration_id=registration_id,
            evaluation_input=evaluation_input,
            job_status=EvaluationJobStatus.FAILED,
            score=None,
            recommendation=None,
            confidence_score=None,
            reasoning=None,
            model_name=model_name,
            prompt_version=prompt_version,
            evaluated_at=None,
            error_log=error_log,
        )

    @staticmethod
    async def list_failed_evaluations(
        session: AsyncSession,
        activity_id: int,
        track_id: Optional[int] = None,
        limit: int = 100,
    ) -> FailedEvaluationsResponse:
        """List failed AI evaluations for an activity (optionally filtered by track)."""

        stmt = (
            select(RegistrationEvaluation, ActivityRegistration)
            .join(
                ActivityRegistration,
                ActivityRegistration.id == RegistrationEvaluation.registration_id,
            )
            .where(
                ActivityRegistration.activity_id == activity_id,
                RegistrationEvaluation.job_status == EvaluationJobStatus.FAILED,
            )
            .order_by(RegistrationEvaluation.updated_at.desc())
            .limit(limit)
        )

        if track_id is not None:
            stmt = stmt.where(ActivityRegistration.track_id == track_id)

        result = await session.execute(stmt)
        rows = result.all()

        items: list[FailedEvaluationInfo] = []
        for evaluation, registration in rows:
            assert registration.id is not None, "Registration ID should not be None for persisted rows"
            items.append(
                FailedEvaluationInfo(
                    registration_id=registration.id,
                    student_id=registration.student_id,
                    track_id=registration.track_id,
                    status=evaluation.job_status,
                    error_log=evaluation.error_log,
                    model_name=evaluation.model_name,
                    prompt_version=evaluation.prompt_version,
                    updated_at=evaluation.updated_at,
                )
            )

        return FailedEvaluationsResponse(
            activity_id=activity_id,
            track_id=track_id,
            total_failed=len(items),
            items=items,
        )

    @staticmethod
    async def retry_failed_evaluation(
        session: AsyncSession,
        redis_client: redis.Redis,
        activity_id: int,
        registration_id: int,
    ) -> RetryFailedEvaluationResponse:
        """
        Requeue a failed evaluation for processing.

        This endpoint is for manual organizer intervention after terminal failures.
        """

        stmt = (
            select(RegistrationEvaluation, ActivityRegistration)
            .join(
                ActivityRegistration,
                ActivityRegistration.id == RegistrationEvaluation.registration_id,
            )
            .where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.id == registration_id,
            )
            .limit(1)
        )
        result = await session.execute(stmt)
        row = result.first()
        if not row:
            raise NotFoundError(
                f"Registration evaluation for registration {registration_id} not found"
            )

        evaluation, _ = row
        if evaluation.job_status != EvaluationJobStatus.FAILED:
            raise ValidationError(
                "Only FAILED evaluations can be manually retried."
            )

        message_id = await RegistrationEvaluationQueueService.enqueue_evaluation(
            redis_client=redis_client,
            registration_id=registration_id,
            evaluation_input=evaluation.evaluation_input or {},
            model_name=evaluation.model_name,
            prompt_version=evaluation.prompt_version,
        )

        await RegistrationEvaluationService.upsert_evaluation(
            session=session,
            registration_id=registration_id,
            evaluation_input=evaluation.evaluation_input or {},
            job_status=EvaluationJobStatus.PENDING,
            score=None,
            recommendation=None,
            confidence_score=None,
            reasoning=None,
            model_name=evaluation.model_name,
            prompt_version=evaluation.prompt_version,
            evaluated_at=None,
            error_log=None,
        )

        return RetryFailedEvaluationResponse(
            success=True,
            message="Evaluation retry has been queued.",
            registration_id=registration_id,
            queued_message_id=message_id,
        )