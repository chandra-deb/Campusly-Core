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

from app.core.config import settings
from app.exceptions import NotFoundError, ValidationError
from app.models.activity_registration import ActivityRegistration
from app.models.enums import (
    EvaluationJobStatus,
    EvaluationRecommendation,
    RegistrationStatus,
)
from app.models.registration_evaluation import RegistrationEvaluation
from app.models.registration_track import RegistrationTrack
from app.schemas.registration import (
    EvaluatePendingRegistrationsRequest,
    EvaluatePendingRegistrationsResponse,
    FailedEvaluationInfo,
    FailedEvaluationsResponse,
    RetryFailedEvaluationResponse,
)
from app.services.registration_evaluation_llm_service import (
    RegistrationEvaluationLLMService,
)
from app.services.registration_evaluation_queue_service import (
    RegistrationEvaluationQueueService,
)


class RegistrationEvaluationService:
    """Service for creating/updating AI evaluation rows."""

    @staticmethod
    async def trigger_pending_track_evaluations(
        session: AsyncSession,
        redis_client: redis.Redis,
        activity_id: int,
        request: EvaluatePendingRegistrationsRequest,
    ) -> EvaluatePendingRegistrationsResponse:
        """Queue AI evaluations for pending registrations in a track."""

        instructions = request.evaluation_instructions
        if instructions is not None:
            instructions = instructions.strip()
            if not instructions:
                raise ValidationError("evaluation_instructions cannot be blank")

        track_stmt = select(RegistrationTrack.id).where(
            RegistrationTrack.id == request.track_id,
            RegistrationTrack.activity_id == activity_id,
        )
        track_result = await session.execute(track_stmt)
        track_id = track_result.scalar_one_or_none()
        if track_id is None:
            raise NotFoundError(
                f"Track {request.track_id} was not found for activity {activity_id}"
            )

        pending_stmt = (
            select(ActivityRegistration.id)
            .where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.track_id == request.track_id,
                ActivityRegistration.status == RegistrationStatus.PENDING_APPROVAL,
            )
            .order_by(ActivityRegistration.registered_at.asc())
        )
        pending_result = await session.execute(pending_stmt)
        pending_registration_ids = [
            registration_id for registration_id in pending_result.scalars().all()
            if registration_id is not None
        ]

        total_pending = len(pending_registration_ids)
        if total_pending == 0:
            return EvaluatePendingRegistrationsResponse(
                success=True,
                message="No pending registrations found for this track.",
                activity_id=activity_id,
                track_id=request.track_id,
                total_pending_found=0,
                total_queued=0,
                total_skipped=0,
                total_failed=0,
                queued_registration_ids=[],
                failed_registration_ids=[],
            )

        existing_eval_stmt = select(RegistrationEvaluation).where(
            RegistrationEvaluation.registration_id.in_(pending_registration_ids)
        )
        existing_eval_result = await session.execute(existing_eval_stmt)
        existing_by_registration = {
            evaluation.registration_id: evaluation
            for evaluation in existing_eval_result.scalars().all()
        }

        queued_registration_ids: list[int] = []
        failed_registration_ids: list[int] = []
        total_skipped = 0

        for registration_id in pending_registration_ids:
            existing_evaluation = existing_by_registration.get(registration_id)
            if existing_evaluation is not None:
                if existing_evaluation.job_status in {
                    EvaluationJobStatus.PENDING,
                    EvaluationJobStatus.PROCESSING,
                }:
                    total_skipped += 1
                    continue

                if (
                    existing_evaluation.job_status == EvaluationJobStatus.COMPLETED
                    and not request.force_re_evaluate_completed
                ):
                    total_skipped += 1
                    continue

            try:
                evaluation_input = (
                    await RegistrationEvaluationLLMService.build_evaluation_input_from_registration(
                        session=session,
                        registration_id=registration_id,
                    )
                )

                await RegistrationEvaluationService.upsert_evaluation(
                    session=session,
                    registration_id=registration_id,
                    evaluation_input=evaluation_input,
                    job_status=EvaluationJobStatus.PENDING,
                    score=None,
                    recommendation=None,
                    confidence_score=None,
                    reasoning=None,
                    model_name=settings.AI_EVALUATION_MODEL,
                    prompt_version=settings.AI_EVALUATION_PROMPT_VERSION,
                    evaluated_at=None,
                    error_log=None,
                )

                await RegistrationEvaluationQueueService.enqueue_evaluation(
                    redis_client=redis_client,
                    registration_id=registration_id,
                    evaluation_input=evaluation_input,
                    model_name=settings.AI_EVALUATION_MODEL,
                    prompt_version=settings.AI_EVALUATION_PROMPT_VERSION,
                    evaluation_instructions=instructions,
                )
                queued_registration_ids.append(registration_id)
            except Exception:
                failed_registration_ids.append(registration_id)

        total_failed = len(failed_registration_ids)
        total_queued = len(queued_registration_ids)

        message = (
            f"Queued {total_queued} evaluation job(s), skipped {total_skipped}, "
            f"failed {total_failed}."
        )

        return EvaluatePendingRegistrationsResponse(
            success=total_failed == 0,
            message=message,
            activity_id=activity_id,
            track_id=request.track_id,
            total_pending_found=total_pending,
            total_queued=total_queued,
            total_skipped=total_skipped,
            total_failed=total_failed,
            queued_registration_ids=queued_registration_ids,
            failed_registration_ids=failed_registration_ids,
        )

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