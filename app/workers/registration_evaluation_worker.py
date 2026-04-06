"""
Registration Evaluation Worker - Consumes AI evaluation jobs from Redis Stream.

This worker is intentionally independent from registration_worker:
- Separate stream key
- Separate consumer group
- Separate scaling knobs

How to run:
    python -m app.workers.registration_evaluation_worker

Payload contract (stream field "payload" JSON):
{
  "registration_id": 123,
  "evaluation_input": {...},
  "model_name": "optional",
  "prompt_version": "optional",
  "evaluation_result": {
      "score": 84,
      "recommendation": "APPROVE|REJECT|HOLD",
      "confidence_score": 0.91,
      "reasoning": "short text"
  }
}

Note:
- This worker persists evaluation states via RegistrationEvaluationService.
- You can later replace _extract_evaluation_result() with real LLM calls.
"""

import asyncio
import json
import signal
import sys
from datetime import datetime, timezone
from typing import Any

import redis.asyncio as redis

from app.core.config import settings
from app.core.database import async_session_maker, init_db, close_db
from app.exceptions import ValidationError
from app.models.enums import EvaluationRecommendation
from app.services.registration_evaluation_service import RegistrationEvaluationService


CONSUMER_GROUP = settings.REDIS_EVALUATION_CONSUMER_GROUP
CONSUMER_NAME = f"eval_worker_{datetime.now(timezone.utc).timestamp()}"
STREAM_KEY = settings.REDIS_EVALUATION_STREAM
DLQ_STREAM_KEY = settings.REDIS_EVALUATION_DLQ_STREAM
BATCH_SIZE = settings.REDIS_EVALUATION_BATCH_SIZE
BLOCK_MS = settings.REDIS_EVALUATION_BLOCK_MS
MAX_RETRIES = settings.REDIS_EVALUATION_MAX_RETRIES
RETRY_BACKOFF_SECONDS = settings.REDIS_EVALUATION_RETRY_BACKOFF_SECONDS
RETRY_BACKOFF_MAX_SECONDS = settings.REDIS_EVALUATION_RETRY_BACKOFF_MAX_SECONDS

shutdown_requested = False


def signal_handler(signum, frame):
    """Handle shutdown signals gracefully."""
    del frame
    global shutdown_requested
    print(f"\nReceived signal {signum}. Shutting down gracefully...")
    shutdown_requested = True


async def create_consumer_group(redis_client: redis.Redis) -> None:
    """Create the evaluation consumer group if it does not exist."""
    try:
        await redis_client.xgroup_create(STREAM_KEY, CONSUMER_GROUP, id="0", mkstream=True)
        print(f"Created consumer group '{CONSUMER_GROUP}'")
    except redis.ResponseError as exc:
        if "BUSYGROUP" in str(exc):
            print(f"Consumer group '{CONSUMER_GROUP}' already exists")
            return
        raise


def _extract_payload(fields: dict[str, str]) -> dict[str, Any]:
    payload_json = fields.get("payload")
    if not payload_json:
        raise ValidationError("Invalid evaluation message: missing payload field")

    try:
        payload = json.loads(payload_json)
    except json.JSONDecodeError as exc:
        raise ValidationError("Invalid evaluation message: payload is not valid JSON") from exc

    if not isinstance(payload, dict):
        raise ValidationError("Invalid evaluation message: payload must be a JSON object")

    return payload


def _extract_evaluation_result(payload: dict[str, Any]) -> tuple[int, EvaluationRecommendation, float, str]:
    """
    Extract and validate evaluation_result from payload.

    This is a deliberate seam for plugging in a real LLM call later.
    """
    result = payload.get("evaluation_result")
    if not isinstance(result, dict):
        raise ValidationError(
            "evaluation_result is required in payload for registration evaluation worker"
        )

    score = int(result.get("score"))
    confidence_score = float(result.get("confidence_score"))
    reasoning = str(result.get("reasoning") or "").strip()
    recommendation_raw = str(result.get("recommendation") or "").upper().strip()

    if not reasoning:
        raise ValidationError("evaluation_result.reasoning is required")

    try:
        recommendation = EvaluationRecommendation(recommendation_raw)
    except ValueError as exc:
        raise ValidationError(
            "evaluation_result.recommendation must be APPROVE, REJECT, or HOLD"
        ) from exc

    return score, recommendation, confidence_score, reasoning


def _compute_backoff_seconds(retry_count: int) -> int:
    """Exponential backoff for automatic retries."""
    backoff = RETRY_BACKOFF_SECONDS * (2 ** retry_count)
    return min(backoff, RETRY_BACKOFF_MAX_SECONDS)


async def _mark_failed_safely(
    registration_id: int | None,
    evaluation_input: dict[str, Any],
    model_name: str | None,
    prompt_version: str | None,
    error_message: str,
) -> None:
    if registration_id is None:
        return

    async with async_session_maker() as session:
        try:
            await RegistrationEvaluationService.mark_failed(
                session=session,
                registration_id=registration_id,
                evaluation_input=evaluation_input,
                error_log=error_message,
                model_name=model_name,
                prompt_version=prompt_version,
            )
        except Exception as exc:  # best effort for failure-state persistence
            print(
                "Could not persist FAILED state for registration "
                f"{registration_id}: {exc}"
            )


async def run_worker() -> None:
    """Main evaluation worker loop."""
    global shutdown_requested

    print("Starting registration evaluation worker...")
    await init_db()

    redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
    await create_consumer_group(redis_client)

    print(f"Listening on stream: {STREAM_KEY}")
    print(f"Consumer group: {CONSUMER_GROUP}")
    print(f"Consumer name: {CONSUMER_NAME}")

    while not shutdown_requested:
        try:
            messages = await redis_client.xreadgroup(
                groupname=CONSUMER_GROUP,
                consumername=CONSUMER_NAME,
                streams={STREAM_KEY: ">"},
                count=BATCH_SIZE,
                block=BLOCK_MS,
            )

            if not messages:
                continue

            for _, message_list in messages:
                for message_id, fields in message_list:
                    registration_id: int | None = None
                    evaluation_input: dict[str, Any] = {}
                    model_name: str | None = None
                    prompt_version: str | None = None
                    payload: dict[str, Any] = {}
                    retry_count = 0

                    try:
                        payload = _extract_payload(fields)

                        registration_id = int(payload["registration_id"])
                        retry_count = int(payload.get("retry_count", 0))
                        evaluation_input = payload.get("evaluation_input") or {}
                        if not isinstance(evaluation_input, dict):
                            raise ValidationError("evaluation_input must be a JSON object")

                        model_name = payload.get("model_name")
                        prompt_version = payload.get("prompt_version")

                        async with async_session_maker() as session:
                            await RegistrationEvaluationService.mark_processing(
                                session=session,
                                registration_id=registration_id,
                                evaluation_input=evaluation_input,
                                model_name=model_name,
                                prompt_version=prompt_version,
                            )

                        score, recommendation, confidence_score, reasoning = _extract_evaluation_result(
                            payload
                        )

                        async with async_session_maker() as session:
                            await RegistrationEvaluationService.mark_completed(
                                session=session,
                                registration_id=registration_id,
                                evaluation_input=evaluation_input,
                                score=score,
                                recommendation=recommendation,
                                confidence_score=confidence_score,
                                reasoning=reasoning,
                                model_name=model_name,
                                prompt_version=prompt_version,
                            )

                        await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, message_id)
                        print(
                            f"Processed evaluation message {message_id} "
                            f"for registration {registration_id}"
                        )

                    except Exception as exc:
                        error_message = str(exc)

                        should_retry = not isinstance(exc, ValidationError) and retry_count < MAX_RETRIES
                        if should_retry:
                            next_retry_count = retry_count + 1
                            backoff_seconds = _compute_backoff_seconds(retry_count)

                            payload["retry_count"] = next_retry_count
                            payload["last_error"] = error_message
                            payload["last_failed_at"] = datetime.now(timezone.utc).isoformat()

                            if backoff_seconds > 0:
                                await asyncio.sleep(backoff_seconds)

                            await redis_client.xadd(
                                STREAM_KEY,
                                {"payload": json.dumps(payload, ensure_ascii=False)},
                            )
                            await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, message_id)
                            print(
                                "Retrying evaluation message "
                                f"{message_id} (attempt {next_retry_count}/{MAX_RETRIES}) "
                                f"for registration {registration_id}"
                            )
                            continue

                        await _mark_failed_safely(
                            registration_id=registration_id,
                            evaluation_input=evaluation_input,
                            model_name=model_name,
                            prompt_version=prompt_version,
                            error_message=error_message,
                        )

                        failed_payload = {
                            "message_id": message_id,
                            "stream": STREAM_KEY,
                            "error": error_message,
                            "failed_at": datetime.now(timezone.utc).isoformat(),
                            "payload": fields.get("payload") or "",
                        }
                        await redis_client.xadd(DLQ_STREAM_KEY, failed_payload)
                        await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, message_id)
                        print(f"Failed evaluation message {message_id}: {error_message}")

        except asyncio.CancelledError:
            break
        except Exception as exc:
            print(f"Unexpected worker loop error: {exc}")
            await asyncio.sleep(1)

    await redis_client.close()
    await close_db()
    print("Evaluation worker shutdown complete")


def main() -> None:
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
