"""
Registration evaluation queue service.

Publishes AI-evaluation jobs to a dedicated Redis Stream so the evaluation
worker pool can scale independently from registration workers.
"""

import json
from datetime import datetime, timezone
from typing import Any, Optional

import redis.asyncio as redis

from app.core.config import settings


class RegistrationEvaluationQueueService:
    """Queue publisher for registration evaluation jobs."""

    @staticmethod
    async def enqueue_evaluation(
        redis_client: redis.Redis,
        registration_id: int,
        evaluation_input: dict[str, Any],
        model_name: Optional[str] = None,
        prompt_version: Optional[str] = None,
        evaluation_instructions: Optional[str] = None,
        mock_mode: bool = False,
        evaluation_result: Optional[dict[str, Any]] = None,
    ) -> str:
        """
        Publish a new evaluation job to the dedicated evaluation stream.

        Returns the Redis Stream message id.
        """
        payload = {
            "registration_id": registration_id,
            "evaluation_input": evaluation_input,
            "model_name": model_name,
            "prompt_version": prompt_version,
            "requested_at": datetime.now(timezone.utc).isoformat(),
            "retry_count": 0,
            "mock_mode": mock_mode,
        }

        if evaluation_instructions is not None:
            payload["evaluation_instructions"] = evaluation_instructions

        if evaluation_result is not None:
            payload["evaluation_result"] = evaluation_result

        message_id = await redis_client.xadd(
            settings.REDIS_EVALUATION_STREAM,
            {"payload": json.dumps(payload, ensure_ascii=False)},
        )
        return message_id
