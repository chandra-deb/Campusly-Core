"""Cross-worker scheduled-job claim tests."""

from datetime import datetime, timedelta, timezone

from app.models.enums import RegistrationStatus
from app.services import notification_service, scheduler_service
from app.services.scheduler_claim_service import (
    claim_scheduled_job,
    release_scheduled_job_claim,
)
from tests.factories import create_activity, create_registration, create_student


async def test_scheduled_job_claim_is_exclusive_and_releasable(db_session):
    assert await claim_scheduled_job("job_1", "job_1:occ-1") is True
    assert await claim_scheduled_job("job_1", "job_1:occ-1") is False
    assert await claim_scheduled_job("job_1", "job_1:occ-2") is True

    await release_scheduled_job_claim("job_1:occ-1")
    assert await claim_scheduled_job("job_1", "job_1:occ-1") is True


async def test_attendance_reminder_dispatches_once_per_claim_key(
    db_session, monkeypatch
):
    activity = await create_activity(
        db_session, start_date=datetime.now(timezone.utc) + timedelta(hours=5)
    )
    student = await create_student(db_session)
    await create_registration(
        db_session,
        student=student,
        activity=activity,
        status=RegistrationStatus.REGISTERED,
    )
    dispatched = []
    monkeypatch.setattr(
        notification_service,
        "notify_activity_reminder_background",
        lambda sid, aid: dispatched.append((sid, aid)),
    )
    claim_key = "attendance_reminder_7:2026-12-18T12:00:00+00:00"

    assert await scheduler_service.send_attendance_reminders(activity.id, claim_key) == 1
    assert await scheduler_service.send_attendance_reminders(activity.id, claim_key) == 0
    assert len(dispatched) == 1

    # A later re-schedule with a different occurrence key runs again.
    assert (
        await scheduler_service.send_attendance_reminders(
            activity.id, "attendance_reminder_7:2026-12-19T12:00:00+00:00"
        )
        == 1
    )
    assert len(dispatched) == 2
