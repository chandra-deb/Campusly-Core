"""
Registration evaluation service - AI advisory persistence logic.

This service enforces overwrite behavior by upserting on registration_id.
"""

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import NotFoundError, ValidationError
from app.models.activity_registration import ActivityRegistration
from app.models.enums import EvaluationJobStatus, EvaluationRecommendation
from app.models.registration_evaluation import RegistrationEvaluation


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