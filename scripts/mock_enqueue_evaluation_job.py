"""
Enqueue a mock AI-evaluation job without going through full registration flow.

Usage examples:
    python scripts/mock_enqueue_evaluation_job.py
    python scripts/mock_enqueue_evaluation_job.py --registration-id 42
  python scripts/mock_enqueue_evaluation_job.py --model openai/gpt-5.4-nano
    python scripts/mock_enqueue_evaluation_job.py --static-result
  python scripts/mock_enqueue_evaluation_job.py --use-db-input
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import redis.asyncio as redis
from sqlmodel import select

from app.core.config import settings
from app.core.database import async_session_maker, init_db, close_db
from app.models.enums import EvaluationJobStatus, RegistrationStatus
from app.services.registration_evaluation_llm_service import (
    RegistrationEvaluationLLMService,
)
from app.services.registration_evaluation_queue_service import (
    RegistrationEvaluationQueueService,
)
from app.services.registration_evaluation_service import RegistrationEvaluationService


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Queue a mock AI evaluation job for an existing registration.",
    )
    parser.add_argument(
        "--registration-id",
        type=int,
        default=42,
        help="Registration ID label for the queued job (default: 42).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=settings.AI_EVALUATION_MODEL,
        help="LiteLLM model name for this job.",
    )
    parser.add_argument(
        "--use-db-input",
        action="store_true",
        help="Use real DB-derived evaluation input for an existing registration.",
    )
    parser.add_argument(
        "--static-result",
        action="store_true",
        help="Attach static evaluation_result in payload (worker skips LiteLLM call).",
    )
    return parser.parse_args()


async def _resolve_registration_id_from_db(registration_id: int | None) -> int | None:
    from app.models.activity_registration import ActivityRegistration

    async with async_session_maker() as session:
        if registration_id is not None:
            stmt = (
                select(ActivityRegistration)
                .where(ActivityRegistration.id == registration_id)
                .limit(1)
            )
        else:
            stmt = (
                select(ActivityRegistration)
                .where(ActivityRegistration.status == RegistrationStatus.PENDING_APPROVAL)
                .order_by(ActivityRegistration.registered_at.desc())
                .limit(1)
            )

        result = await session.exec(stmt)
        registration = result.first()
        return registration.id if registration and registration.id is not None else None


def _build_mock_evaluation_input(registration_id: int) -> dict[str, Any]:
    return {
        "registration": {
            "id": registration_id,
            "activity_id": 999,
            "student_id": 1001,
            "track_id": 1,
            "status": "PENDING_APPROVAL",
            "submitted_at": datetime.now(timezone.utc).isoformat(),
        },
        "activity": {
            "id": 999,
            "title": "Mock Activity",
            "description": "Mock activity for worker evaluation test",
            "category": "Mock",
            "type": "GENERAL",
        },
        "track": {
            "id": 1,
            "name": "Mock Track",
            "description": "Mock track",
            "requires_approval": True,
        },
        "qa_pairs": [
            {
                "id": "why_join",
                "question": "Why do you want to join this activity?",
                "type": "long_text",
                "required": True,
                "answer": (
                    "I led two campus events, can commit full attendance, and want "
                    "to contribute as an organizer."
                ),
            },
            {
                "id": "experience",
                "question": "What relevant experience do you have?",
                "type": "long_text",
                "required": True,
                "answer": "I coordinated volunteers for 3 programs and handled logistics.",
            },
            {
                "id": "availability",
                "question": "Can you attend all sessions?",
                "type": "boolean",
                "required": True,
                "answer": True,
            },
        ],
        "questionnaire_schema": {
            "title": "Mock Evaluation Questionnaire",
            "questions": [
                {"id": "why_join", "type": "long_text", "required": True},
                {"id": "experience", "type": "long_text", "required": True},
                {"id": "availability", "type": "boolean", "required": True},
            ],
        },
    }


def _build_static_result() -> dict[str, Any]:
    """Deterministic mock result for quick worker validation."""
    return {
        "score": 83,
        "recommendation": "APPROVE",
        "confidence_score": 0.88,
        "reasoning": "Strong motivation, relevant experience, and clear commitment.",
    }


async def enqueue_mock_job(args: argparse.Namespace) -> int:
    registration_id = int(args.registration_id)
    evaluation_input: dict[str, Any]
    mock_mode = not args.use_db_input

    if args.use_db_input:
        await init_db()
        try:
            resolved_registration_id = await _resolve_registration_id_from_db(registration_id)
            if resolved_registration_id is None:
                print(
                    "No registration found in DB for --use-db-input mode. "
                    "Use plain mock mode or provide a valid registration id."
                )
                return 1

            registration_id = resolved_registration_id
            async with async_session_maker() as session:
                evaluation_input = (
                    await RegistrationEvaluationLLMService.build_evaluation_input_from_registration(
                        session=session,
                        registration_id=registration_id,
                    )
                )

            async with async_session_maker() as session:
                await RegistrationEvaluationService.upsert_evaluation(
                    session=session,
                    registration_id=registration_id,
                    evaluation_input=evaluation_input,
                    job_status=EvaluationJobStatus.PENDING,
                    score=None,
                    recommendation=None,
                    confidence_score=None,
                    reasoning=None,
                    model_name=args.model,
                    prompt_version=settings.AI_EVALUATION_PROMPT_VERSION,
                    evaluated_at=None,
                    error_log=None,
                )
        finally:
            await close_db()
    else:
        evaluation_input = _build_mock_evaluation_input(registration_id)

    redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
    try:
        message_id = await RegistrationEvaluationQueueService.enqueue_evaluation(
            redis_client=redis_client,
            registration_id=registration_id,
            evaluation_input=evaluation_input,
            model_name=args.model,
            prompt_version=settings.AI_EVALUATION_PROMPT_VERSION,
            mock_mode=mock_mode,
            evaluation_result=_build_static_result() if args.static_result else None,
        )
    finally:
        await redis_client.aclose()

    print("Queued evaluation job successfully")
    print(f"mode: {'MOCK' if mock_mode else 'DB'}")
    print(f"registration_id: {registration_id}")
    print(f"message_id: {message_id}")
    print(f"stream: {settings.REDIS_EVALUATION_STREAM}")
    print(f"model: {args.model}")
    if args.static_result:
        print("static_result: enabled")
    return 0


def main() -> None:
    args = parse_args()
    raise SystemExit(asyncio.run(enqueue_mock_job(args)))


if __name__ == "__main__":
    main()
