"""
End-to-End Real AI Evaluation Flow Simulator.

This script provisions fake database entries (User, Student, Organization, Activity, RegistrationTrack, Registration),
publishes a real evaluation event to Redis, and monitors the event status.

Usage:
  # Export your API key first (and base URL if you're using a custom server proxy)
  export OPENAI_API_KEY="sk-..."
  # export OPENAI_API_BASE="http://your-server/v1" # If needed
  
  python scripts/test_real_evaluation_flow.py --model openai/gpt-5.4-nano
"""

import argparse
import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import redis.asyncio as redis
from sqlmodel import select

from app.core.config import settings
from app.core.database import async_session_maker
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.enums import ActivityStatus, ActivityType, EvaluationJobStatus, RegistrationStatus, UserType, Department
from app.models.organization import Organization
from app.models.registration_evaluation import RegistrationEvaluation
from app.models.registration_track import RegistrationTrack
from app.models.student import Student
from app.models.user import User
from app.services.registration_evaluation_queue_service import RegistrationEvaluationQueueService


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Test real LLM evaluation flow with fake data.")
    parser.add_argument("--model", type=str, default="openai/gpt-5.4-nano", help="The LiteLLM model string to use.")
    parser.add_argument("--good", action="store_true", help="Submit a high-quality registration that should be approved.")
    parser.add_argument("--bad", action="store_true", help="Submit a low-quality registration that should be rejected.")
    return parser.parse_args()


async def provision_fake_data(session, is_good: bool) -> int:
    """Create a completely fake DB hierarchy up to the registration."""
    unique_suffix = str(uuid.uuid4())[:8]

    # 1. User & Student
    user = User(
        id=str(uuid.uuid4()),
        email=f"fake_student_{unique_suffix}@example.com",
        name=f"Fake Student {unique_suffix}",
        password_hash="fake_hash",
        user_type=UserType.STUDENT,
    )
    session.add(user)
    await session.flush()

    student = Student(
        user_id=user.id,
        student_id=f"999{unique_suffix}",
        department=Department.CST,
        year=2,
    )
    session.add(student)

    # 2. Organization
    org = Organization(
        name=f"AI Ethics Club {unique_suffix}",
        short_name=f"AIEC_{unique_suffix}",
        description="A club for testing AI.",
    )
    session.add(org)
    await session.flush()

    # 3. Activity
    activity = Activity(
        org_id=org.id,
        created_by=user.id,
        title=f"Ethical Prompt Engineering Summit {unique_suffix}",
        description="Write the best prompts securely and safely.",
        type=ActivityType.GENERAL,
        status=ActivityStatus.PUBLISHED,
        start_date=datetime.now(timezone.utc),
        end_date=datetime.now(timezone.utc),
    )
    session.add(activity)
    await session.flush()

    # 4. Registration Track (With a Questionnaire Schema)
    track = RegistrationTrack(
        activity_id=activity.id,
        name="Speaker Application",
        description="Apply to be a keynote speaker.",
        requires_approval=True,
        questionnaire_schema={
            "questions": [
                {
                    "id": "q_motivation",
                    "type": "text",
                    "label": "Why do you want to speak at this summit?",
                    "required": True
                },
                {
                    "id": "q_experience",
                    "type": "text",
                    "label": "Detail your experience with AI systems.",
                    "required": True
                }
            ]
        }
    )
    session.add(track)
    await session.flush()

    # 5. Activity Registration (With the actual answers)
    if is_good:
        answers = {
            "q_motivation": "I have spent the last three years researching AI alignment and wish to share my findings on mitigating prompt injection vulnerabilities with the broader community.",
            "q_experience": "I have worked extensively with foundation models, fine-tuning them for enterprise use cases while establishing rigid guardrails and ethical standards."
        }
    else:
        answers = {
            "q_motivation": "I heard there is free food and networking.",
            "q_experience": "I used ChatGPT a few times to write my essays."
        }

    registration = ActivityRegistration(
        student_id=student.id,
        activity_id=activity.id,
        track_id=track.id,
        status=RegistrationStatus.PENDING_APPROVAL,
        questionnaire_answers=answers,
        questionnaire_submitted_at=datetime.now(timezone.utc),
    )
    session.add(registration)
    await session.commit()
    
    print(f"[Fake Data] Student ID: {student.id}")
    print(f"[Fake Data] Activity ID: {activity.id} ({activity.title})")
    print(f"[Fake Data] Registration ID: {registration.id}")
    print(f"[Fake Data] Answers Provided:")
    for k, v in answers.items():
        print(f"  - {k}: {v}")

    return registration.id


async def main():
    args = parse_args()
    is_good = args.good or (not args.bad)
    effective_model = args.model or settings.AI_EVALUATION_MODEL
    # LiteLLM OpenAI provider reads OPENAI_API_KEY from env.
    # We also support settings-backed key loaded from .env.
    settings_openai_key = (settings.OPENAI_API_KEY or "").strip()
    env_openai_key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    has_openai_key = bool(env_openai_key or settings_openai_key)

    print(f"=== Starting Real AI Evaluation E2E Test ===")
    print(f"Requested Model: {args.model}")
    print(f"Effective Model: {effective_model}")
    print(f"Fallback Model from Settings: {settings.AI_EVALUATION_MODEL}")
    print(f"OPENAI_API_KEY Loaded: {'YES' if has_openai_key else 'NO'}")
    print(f"Payload Quality: {'GOOD' if is_good else 'BAD'}\n")

    if not has_openai_key and effective_model.startswith("openai/"):
        raise RuntimeError(
            "OPENAI_API_KEY is missing. Export it (or set it in .env) before running this script."
        )

    if settings_openai_key and not env_openai_key:
        os.environ["OPENAI_API_KEY"] = settings_openai_key

    # Connect DB
    redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)

    async with async_session_maker() as session:
        # Step 1: Provision DB
        print("1. Provisioning fake database records...")
        registration_id = await provision_fake_data(session, is_good)

        # Step 2: Resolve input and publish to Redis
        print("\n2. Pushing event onto Real Redis Evaluation Stream...")
        message_id = await RegistrationEvaluationQueueService.enqueue_evaluation(
            redis_client=redis_client,
            registration_id=registration_id,
            evaluation_input={}, # The worker will auto-resolve this from DB if left empty!
            model_name=effective_model,
            mock_mode=False, # We want real LiteLLM inference
        )
        print(f"Enqueued Message ID: {message_id}")

    # Step 3: Monitor Evaluation State in DB via polling
    print("\n3. Waiting for AI worker to process job (Polling DB...).")
    print("   Make sure `python -m app.workers.registration_evaluation_worker` is running in another terminal!")
    
    start_time = datetime.now(timezone.utc)
    estimated_max_wait = (
        settings.AI_EVALUATION_TIMEOUT_SECONDS + 20
    ) * (settings.REDIS_EVALUATION_MAX_RETRIES + 1)
    max_wait = max(180, estimated_max_wait)
    poll_interval = 2.0

    print(f"   Poll timeout window: {max_wait}s")

    async with async_session_maker() as session:
        while True:
            # We must explicitly read without caching, so create a short-lived session per poll
            async with async_session_maker() as poll_session:
                stmt = select(RegistrationEvaluation).where(
                    RegistrationEvaluation.registration_id == registration_id
                )
                result = await poll_session.exec(stmt)
                eval_record = result.first()

            if eval_record:
                if eval_record.job_status == EvaluationJobStatus.COMPLETED:
                    print("\n✅ AI Evaluation Finished (COMPLETED)!")
                    print(f"   Model Used: {eval_record.model_name}")
                    print(f"   Score:      {eval_record.score}/100")
                    print(f"   Confidence: {eval_record.confidence_score}")
                    print(f"   Recommend:  {eval_record.recommendation.value}")
                    print(f"\n   Reasoning:\n   {eval_record.reasoning}")
                    break
                elif eval_record.job_status == EvaluationJobStatus.FAILED:
                    print("\n❌ AI Evaluation FAILED.")
                    print(f"   Error Log:\n   {eval_record.error_log}")
                    break
                else:
                    sys.stdout.write(".")
                    sys.stdout.flush()
            else:
                sys.stdout.write("x")
                sys.stdout.flush()

            await asyncio.sleep(poll_interval)
            
            elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
            if elapsed > max_wait:
                print(f"\n⏳ Timed out waiting for worker after {max_wait}s.")
                break

    await redis_client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
