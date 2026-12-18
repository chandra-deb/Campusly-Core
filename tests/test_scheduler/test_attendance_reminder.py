"""
Tests for the three-hours-before reminder scheduler job.

Scheduling uses a fake APScheduler; the job body uses the real test database and
a patched notification dispatcher so we can check who is selected.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.core.constants import ATTENDANCE_REMINDER_HOURS_BEFORE
from app.models.enums import ActivityStatus, RegistrationStatus
from app.services import notification_service, scheduler_service
from tests.factories import create_activity, create_registration, create_student


class _FakeScheduler:
    def __init__(self):
        self.jobs = {}

    def get_job(self, job_id):
        return self.jobs.get(job_id)

    def remove_job(self, job_id):
        self.jobs.pop(job_id, None)

    def add_job(self, **kwargs):
        self.jobs[kwargs["id"]] = kwargs


@pytest.fixture
def fake_scheduler(monkeypatch):
    fake = _FakeScheduler()
    monkeypatch.setattr(scheduler_service, "scheduler", fake)
    return fake


def test_job_id_is_stable():
    assert (
        scheduler_service.get_attendance_reminder_job_id(42)
        == "attendance_reminder_42"
    )


def test_schedule_sets_trigger_three_hours_before_start(fake_scheduler):
    start = datetime.now(timezone.utc) + timedelta(hours=5)

    job_id = scheduler_service.schedule_attendance_reminder(7, start)

    assert job_id == "attendance_reminder_7"
    job = fake_scheduler.jobs[job_id]
    assert job["func"] is scheduler_service.send_attendance_reminders
    assert job["args"][0] == 7
    assert job["args"][1].startswith("attendance_reminder_7:")
    expected = start - timedelta(hours=ATTENDANCE_REMINDER_HOURS_BEFORE)
    assert job["trigger"].run_date == expected
    # Every Gunicorn worker computes the same claim key for this run.
    job_id_again = scheduler_service.schedule_attendance_reminder(7, start)
    assert job_id_again == job_id
    assert fake_scheduler.jobs[job_id]["args"] == job["args"]


def test_schedule_skips_past_trigger(fake_scheduler):
    start = datetime.now(timezone.utc) + timedelta(hours=1)

    assert scheduler_service.schedule_attendance_reminder(7, start) is None
    assert fake_scheduler.jobs == {}


def test_cancel_removes_scheduled_job(fake_scheduler):
    start = datetime.now(timezone.utc) + timedelta(hours=5)
    scheduler_service.schedule_attendance_reminder(7, start)

    assert scheduler_service.cancel_attendance_reminder(7) is True
    assert fake_scheduler.jobs == {}
    assert scheduler_service.cancel_attendance_reminder(7) is False


async def test_job_notifies_only_registered_students(db_session, monkeypatch):
    activity = await create_activity(
        db_session, start_date=datetime.now(timezone.utc) + timedelta(hours=5)
    )
    registered = [await create_student(db_session) for _ in range(2)]
    not_registered = [
        (await create_student(db_session), RegistrationStatus.WITHDRAWN),
        (await create_student(db_session), RegistrationStatus.CANCELLED),
    ]
    for student in registered:
        await create_registration(
            db_session, student=student, activity=activity,
            status=RegistrationStatus.REGISTERED,
        )
    for student, status in not_registered:
        await create_registration(db_session, student=student, activity=activity, status=status)

    notified = []
    monkeypatch.setattr(
        notification_service,
        "notify_activity_reminder_background",
        lambda sid, aid: notified.append((sid, aid)),
    )

    count = await scheduler_service.send_attendance_reminders(activity.id)

    assert count == 2
    assert sorted(sid for sid, _ in notified) == sorted(s.id for s in registered)
    assert all(aid == activity.id for _, aid in notified)


async def test_job_skips_cancelled_activity(db_session, monkeypatch):
    activity = await create_activity(
        db_session,
        status=ActivityStatus.CANCELLED,
        start_date=datetime.now(timezone.utc) + timedelta(hours=5),
    )
    student = await create_student(db_session)
    await create_registration(
        db_session, student=student, activity=activity,
        status=RegistrationStatus.REGISTERED,
    )
    notified = []
    monkeypatch.setattr(
        notification_service,
        "notify_activity_reminder_background",
        lambda sid, aid: notified.append((sid, aid)),
    )

    assert await scheduler_service.send_attendance_reminders(activity.id) == 0
    assert notified == []
