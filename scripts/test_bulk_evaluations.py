import argparse
import asyncio
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import redis.asyncio as redis
from sqlmodel import select, func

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
    parser = argparse.ArgumentParser(description="Bulk test real LLM evaluation flow.")
    parser.add_argument("--count", type=int, default=50, help="Number of registrations to create.")
    parser.add_argument("--model", type=str, default="gpt-4o-mini", help="The LiteLLM model string to use.")
    return parser.parse_args()


async def provision_bulk_fake_data(session, count: int):
    """Create a single org/activity/track and COUNT registrations."""
    unique_suffix = str(uuid.uuid4())[:8]

    # 1. Organization & Activity
    org = Organization(
        name=f"Bulk AI Club {unique_suffix}",
        short_name=f"BAIC_{unique_suffix}",
        description="Testing throughput.",
    )
    session.add(org)
    await session.flush()

    user = User(
        id=str(uuid.uuid4()),
        email=f"admin_{unique_suffix}@example.com",
        name="Admin",
        password_hash="fake_hash",
        user_type=UserType.STUDENT,
    )
    session.add(user)
    await session.flush()

    activity = Activity(
        org_id=org.id,
        created_by=user.id,
        title=f"Bulk Evaluation Summit {unique_suffix}",
        description="Load test.",
        type=ActivityType.GENERAL,
        status=ActivityStatus.PUBLISHED,
        start_date=datetime.now(timezone.utc),
        end_date=datetime.now(timezone.utc),
    )
    session.add(activity)
    await session.flush()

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

    registration_ids = []
    
    print(f"Creating {count} students and registrations...")
    for i in range(count):
        # Alternate good and bad answers
        is_good = (i % 2 == 0)
        
        if is_good:
            answers = {
                "q_motivation": f"I have spent the last {(i % 5) + 2} years researching AI alignment and wish to share my findings on mitigating prompt injection vulnerabilities with the broader community.",
                "q_experience": "I have worked extensively with foundation models, fine-tuning them for enterprise use cases while establishing rigid guardrails and ethical standards."
            }
        else:
            answers = {
                "q_motivation": "I heard there is a free t-shirt and I like clicking buttons.",
                "q_experience": "I played with chatgpt to do my homework."
            }
        
        u = User(
            id=str(uuid.uuid4()),
            email=f"student_{i}_{unique_suffix}@example.com",
            name=f"Bulk Student {i}",
            password_hash="hash",
            user_type=UserType.STUDENT,
        )
        session.add(u)
        await session.flush()
        
        stud = Student(
            user_id=u.id,
            student_id=f"888{unique_suffix}{i}",
            department=Department.CST,
            year=2,
        )
        session.add(stud)
        await session.flush()
        
        reg = ActivityRegistration(
            student_id=stud.id,
            activity_id=activity.id,
            track_id=track.id,
            status=RegistrationStatus.PENDING_APPROVAL,
            questionnaire_answers=answers,
            questionnaire_submitted_at=datetime.now(timezone.utc),
        )
        session.add(reg)
        await session.flush()
        registration_ids.append(reg.id)

    await session.commit()
    print(f"Created Org: {org.id}, Activity: {activity.id}, Track: {track.id}")
    return registration_ids


async def main():
    args = parse_args()
    count = args.count
    effective_model = args.model

    print(f"=== Starting BULK ({count}) Real AI Evaluation ===")
    print(f"Model: {effective_model}")

    redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)

    async with async_session_maker() as session:
        registration_ids = await provision_bulk_fake_data(session, count)

        print("\nPushing events onto Redis Evaluation Stream...")
        start_enqueue = time.time()
        for rid in registration_ids:
            await RegistrationEvaluationQueueService.enqueue_evaluation(
                redis_client=redis_client,
                registration_id=rid,
                evaluation_input={},
                model_name=effective_model,
                mock_mode=False,
            )
        print(f"Enqueued {count} messages in {time.time() - start_enqueue:.2f}s.")

    print("\nWaiting for AI workers to process jobs (Polling DB...).")
    
    start_time = time.time()
    
    async with async_session_maker() as poll_session:
        while True:
            # Poll count of completed or failed evaluations among those we inserted
            stmt = select(func.count(RegistrationEvaluation.id)).where(
                RegistrationEvaluation.registration_id.in_(registration_ids),
                RegistrationEvaluation.job_status.in_([EvaluationJobStatus.COMPLETED, EvaluationJobStatus.FAILED])
            )
            result = await poll_session.exec(stmt)
            finished_count = result.one()
            
            elapsed = time.time() - start_time
            sys.stdout.write(f"\rProgress: {finished_count}/{count} completed in {elapsed:.1f}s")
            sys.stdout.flush()
            
            if finished_count >= count:
                print("\n\n✅ All evaluations finished!")
                
                print("\n--- Summary of Results ---")
                stmt_results = select(RegistrationEvaluation).where(
                    RegistrationEvaluation.registration_id.in_(registration_ids)
                )
                final_records = (await poll_session.exec(stmt_results)).all()
                for rec in final_records:
                    rec_val = rec.recommendation.value if rec.recommendation else "N/A"
                    score_val = rec.score if rec.score is not None else "N/A"
                    print(f"Registration {rec.registration_id:3} | Score: {score_val} | Status: {rec_val:7}")
                
                break
                
            await asyncio.sleep(1)

    await redis_client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
