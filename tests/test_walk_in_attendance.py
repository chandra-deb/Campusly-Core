import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import create_access_token
from app.exceptions import ConflictError
from app.models import Activity, ActivityRegistration, ActivitySession, AttendanceCheck, SessionVolunteer, VolunteerScanLog
from app.models.enums import ActivityEntryMode, ActivityStatus, ActivityType, RegistrationSource
from app.services import attendance_service, eligibility_service, student_service
from app.services.attendance_service import AttendanceService
from app.services.registration_service import RegistrationService
from app.services.scheduler_service import reschedule_all_pending_expirations, send_attendance_reminders
from app.utils.volunteer_token import generate_current_token, generate_secret_key, generate_token_for_interval
from tests.factories import assign_president, create_student
from tests.migrations import migrate


def auth(student):
    token = create_access_token({"sub": student.user_id, "student_id": student.id})
    return {"Authorization": f"Bearer {token}"}


def freeze_attendance_time(monkeypatch, when):
    class AttendanceClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return when.astimezone(tz) if tz else when.replace(tzinfo=None)

    for service in (attendance_service, eligibility_service, student_service):
        monkeypatch.setattr(service, "datetime", AttendanceClock)


async def seed_match(db, org, now):
    president = await create_student(db)
    await assign_president(db, student=president, organization=org)
    activity = Activity(
        org_id=org.id, created_by=president.user_id, title="Walk-in match",
        type=ActivityType.GENERAL, status=ActivityStatus.PUBLISHED, entry_mode=ActivityEntryMode.WALK_IN,
        start_date=now - timedelta(minutes=10), end_date=now + timedelta(hours=1),
    )
    db.add(activity)
    await db.flush()
    event_session = ActivitySession(
        activity_id=activity.id, session_number=1, session_date=now.date(),
        start_time=activity.start_date, end_time=activity.end_date,
    )
    db.add(event_session)
    await db.flush()
    volunteer = SessionVolunteer(
        session_id=event_session.id, student_id=president.id, assigned_by_user_id=president.user_id,
        secret_key=generate_secret_key(), shift_started_at=now,
    )
    db.add(volunteer)
    await db.flush()
    return activity, event_session, volunteer, president


async def test_walk_in_creation_and_publication_skip_advance_admission(
    client, db_session, test_organization, fake_redis, monkeypatch,
):
    from app.services import activity_service, scheduler_service

    reminders = []
    monkeypatch.setattr(activity_service, "schedule_attendance_reminder", lambda *args: reminders.append(args))
    monkeypatch.setattr(scheduler_service, "schedule_attendance_reminder", lambda *args: reminders.append(args))

    president = await create_student(db_session)
    student = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    payload = {
        "org_id": test_organization.id, "title": "Spectators", "type": "GENERAL", "entry_mode": "WALK_IN",
    }
    for extra in (
        {"max_participants": 30}, {"has_waitlist": True}, {"requires_approval": True},
        {"registration_mode": "TEAM"}, {"registration_close": "2030-01-01T12:00:00Z"},
        {"required_platform_for_competition": "HACKERRANK"},
    ):
        denied = await client.post("/api/activities", headers=auth(president), json=payload | extra)
        assert denied.status_code == 400, denied.text

    created = await client.post("/api/activities", headers=auth(president), json=payload)
    assert created.status_code == 201, created.text
    activity_id = created.json()["id"]
    assert created.json()["entry_mode"] == "WALK_IN"
    start = (datetime.now(timezone.utc) + timedelta(days=2)).replace(hour=12, minute=0)
    response = await client.post(f"/api/activities/{activity_id}/sessions", headers=auth(president), json={
        "session_date": start.date().isoformat(), "start_time": start.isoformat(),
        "end_time": (start + timedelta(hours=1)).isoformat(),
    })
    assert response.status_code == 201, response.text
    response = await client.patch(f"/api/activities/{activity_id}/publish", headers=auth(president))
    assert response.status_code == 200, response.text
    assert response.json()["entry_mode"] == "WALK_IN"
    assert await fake_redis.hget(f"activity:{activity_id}:config", "entry_mode") == "WALK_IN"

    await reschedule_all_pending_expirations(db_session)
    assert reminders == []
    assert await send_attendance_reminders(activity_id) == 0

    for cold in (False, True):
        if cold:
            await fake_redis.delete(f"activity:{activity_id}:config")
        response = await client.post(f"/api/activities/{activity_id}/register", headers=auth(student))
        assert response.status_code == 400, response.text
        assert response.json()["details"]["code"] == "WALK_IN_CHECK_IN_REQUIRED"
    response = await client.get(f"/api/activities/{activity_id}/for-student", headers=auth(student))
    assert response.status_code == 200, response.text
    assert response.json()["entry_mode"] == "WALK_IN"
    assert not any(response.json()["registration_status"]["actions"].values())
    assert (await db_session.exec(select(ActivityRegistration))).all() == []

    # A delayed event from the advance-registration worker must not admit anyone.
    assert not await RegistrationService.save_atomic_registration(db_session, {
        "status": "REGISTERED", "activity_id": activity_id, "student_id": student.id,
        "registered_at_sec": int(start.timestamp()),
    })


async def test_two_windows_verify_attendance_and_finalize_after_session(
    client, db_session, test_organization, monkeypatch,
):
    now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    freeze_attendance_time(monkeypatch, now)
    activity, event_session, volunteer, president = await seed_match(db_session, test_organization, now)
    full = await create_student(db_session)
    late = await create_student(db_session)
    spectator = await create_student(db_session)
    owner = auth(president)
    windows = f"/api/attendance/sessions/{event_session.id}/windows"
    search_url = f"/api/sessions/{event_session.id}/volunteer/registered-students"
    stats_url = f"/api/attendance/activities/{activity.id}/sessions/{event_session.id}/stats"
    live = {"is_live": True, "duration_minutes": 10}
    static = await client.post(windows, headers=owner, json=live)
    assert static.status_code == 400, static.text
    opening = await client.post(windows, headers=owner, json=live | {"attendance_mode": "VOLUNTEER"})
    assert opening.status_code == 201, opening.text
    window_id = opening.json()["id"]
    qr = {
        "window_id": window_id,
        "volunteer_id": volunteer.student_id,
        "token": generate_current_token(volunteer.secret_key, volunteer.student_id, window_id),
    }
    readiness = await client.get("/api/attendance/check", headers=auth(full), params=qr)
    assert readiness.json()["status"] == "ready", readiness.text
    expired = generate_token_for_interval(volunteer.secret_key, volunteer.student_id, window_id, 0)
    rejected = await client.post("/api/attendance/mark", headers=auth(spectator), json=qr | {
        "type": "volunteer", "token": expired,
    })
    assert rejected.status_code == 400, rejected.text
    legacy = await client.post("/api/attendance/scan", headers=auth(spectator), json={
        "qr_token": opening.json()["qr_token"],
    })
    assert legacy.status_code == 400, legacy.text
    assert (await db_session.exec(select(ActivityRegistration))).all() == []
    marked = await client.post("/api/attendance/mark", headers=auth(full), json=qr | {"type": "volunteer"})
    assert marked.status_code == 200, marked.text
    duplicate = await client.post("/api/attendance/mark", headers=auth(full), json=qr | {"type": "volunteer"})
    assert duplicate.status_code == 409, duplicate.text
    deleted = await client.delete(f"/api/attendance/windows/{window_id}", headers=owner)
    assert deleted.status_code == 409, deleted.text
    stopped = await client.post(f"/api/attendance/windows/{window_id}/deactivate", headers=owner)
    assert stopped.status_code == 200, stopped.text
    opening_stats_url = f"/api/attendance/activities/{activity.id}/windows/{window_id}/stats"
    assert (await client.get(opening_stats_url, headers=owner)).json()["is_active"] is False
    closed = await client.post("/api/attendance/mark", headers=auth(spectator), json=qr | {"type": "volunteer"})
    assert closed.status_code == 400, closed.text
    history = await client.get("/api/me/participation-history", headers=auth(full))
    assert history.json()["activities"][0]["attended_sessions"] == 0
    organization_history = f"/api/organizations/{test_organization.id}/students/{full.id}/activities"
    organizer_view = await client.get(organization_history, headers=owner)
    assert organizer_view.json()["activities"][0]["completed_sessions"] == 0

    eligibility_url = f"/api/activities/{activity.id}/check-eligibility?min_sessions=1"
    upload = {"file": ("students.csv", f"student id\n{full.student_id}\n", "text/csv")}
    denied_eligibility = await client.post(eligibility_url, headers=auth(spectator), files=upload)
    assert denied_eligibility.status_code == 403, denied_eligibility.text
    eligibility = await client.post(eligibility_url, headers=owner, files=upload)
    assert eligibility.json()["results"][0]["sessions_attended"] == 0

    # The president opens another live window during the same match.
    freeze_attendance_time(monkeypatch, now + timedelta(minutes=30))
    # Volunteer search shares the same clock in this test.
    from app.services import volunteer_service
    monkeypatch.setattr(volunteer_service, "datetime", attendance_service.datetime)
    closing = await client.post(windows, headers=owner, json=live | {"attendance_mode": "VOLUNTEER"})
    assert closing.status_code == 201, closing.text
    closing_id = closing.json()["id"]
    found = await client.get(search_url, headers=owner, params={"q": late.student_id})
    assert found.json()["total"] == 1, found.text
    partial_lookup = await client.get(search_url, headers=owner, params={"q": late.student_id[:-1]})
    assert partial_lookup.json()["total"] == 0, partial_lookup.text

    manual_url = f"/api/sessions/{event_session.id}/volunteer/windows/{closing_id}/mark-manual"
    denied = await client.post(manual_url, headers=auth(spectator), json={"student_number": spectator.student_id})
    assert denied.status_code in (403, 404), denied.text
    for student in (full, late):
        marked = await client.post(manual_url, headers=owner, json={"student_number": student.student_id})
        assert marked.status_code == 200, marked.text
    registrations = (await db_session.exec(select(ActivityRegistration))).all()
    assert {reg.student_id: reg.source for reg in registrations} == {
        full.id: RegistrationSource.WALK_IN, late.id: RegistrationSource.WALK_IN,
    }
    assert len(registrations) == 2
    pending = (await client.get(stats_url, headers=owner)).json()
    assert pending["completion_stats"] is None
    assert pending["unique_checked_in"] == 2
    assert all(attendee["is_complete"] is None for attendee in pending["attendees"])
    assert [window["total_scanned"] for window in pending["windows"]] == [1, 2]
    assert all(window["scan_percentage"] is None for window in pending["windows"])
    assert pending["total_registered"] is None

    freeze_attendance_time(monkeypatch, now + timedelta(hours=2))
    final = (await client.get(stats_url, headers=owner)).json()
    assert final["completion_stats"] == {"completed_all": 1, "completed_partial": 1, "completed_none": None}
    assert {row["student_id"]: row["is_complete"] for row in final["attendees"]} == {full.id: True, late.id: False}
    stats = await client.get(opening_stats_url, headers=owner)
    assert [row["student_id"] for row in stats.json()["students"]] == [full.id]
    progress = await client.get(f"/api/activities/{activity.id}/progress", headers=auth(full))
    assert progress.json()["sessions"][0]["is_complete"] is True
    history = await client.get("/api/me/participation-history", headers=auth(full))
    assert history.json()["activities"][0]["attended_sessions"] == 1
    organizer_view = await client.get(organization_history, headers=owner)
    assert organizer_view.json()["activities"][0]["completed_sessions"] == 1
    eligibility = await client.post(eligibility_url, headers=owner, files=upload)
    assert eligibility.json()["results"][0]["sessions_attended"] == 1
    my_registrations = await client.get("/api/me/registrations", headers=auth(full))
    assert my_registrations.json()["registrations"][0]["source"] == "WALK_IN"
    participants = await client.get(f"/api/activities/{activity.id}/participants", headers=auth(full))
    assert participants.json()["participant_count"] == 2
    assert participants.json()["participants"] == []


async def test_first_qr_and_manual_mark_race_on_independent_connections(postgres_url, monkeypatch):
    from app.schemas.attendance import AttendanceWindowCreateRequest
    from tests.factories import create_organization

    schema = f"walk_in_race_{uuid4().hex}"
    engine = create_async_engine(postgres_url, poolclass=NullPool)
    scoped = create_async_engine(
        postgres_url, poolclass=NullPool, connect_args={"server_settings": {"search_path": schema}},
    )
    maker = async_sessionmaker(scoped, class_=AsyncSession, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        async with scoped.connect() as connection:
            await connection.run_sync(migrate)
        async with maker() as db:
            now = datetime.now(timezone.utc).replace(hour=12, minute=0)
            freeze_attendance_time(monkeypatch, now)
            org = await create_organization(db)
            activity, event_session, volunteer, _ = await seed_match(db, org, now)
            student = await create_student(db)
            window = await AttendanceService.create_window(db, event_session.id, AttendanceWindowCreateRequest(
                is_live=True, duration_minutes=10, attendance_mode="VOLUNTEER",
            ))

        # Force an attendance write failure after the registration INSERT.
        async with maker() as db:
            with pytest.raises(DBAPIError, match="value too long"):
                await AttendanceService.mark_attendance_manual(
                    db, event_session.id, window.id, volunteer.student_id, student.student_id,
                    device_info="x" * 501,
                )
        async with maker() as db:
            assert (await db.exec(select(ActivityRegistration))).all() == []
            assert (await db.exec(select(AttendanceCheck))).all() == []
            assert (await db.exec(select(VolunteerScanLog))).all() == []

        # Both requests reach the insert with no registration visible yet.
        first_reads = asyncio.Barrier(2)
        get_status = AttendanceService._walk_in_registration_status

        async def synchronized_status(session, activity, student_id):
            status = await get_status(session, activity, student_id)
            if status is None:
                await first_reads.wait()
            return status

        monkeypatch.setattr(AttendanceService, "_walk_in_registration_status", staticmethod(synchronized_status))

        async def qr_scan():
            async with maker() as db:
                return await AttendanceService.mark_attendance_volunteer(
                    db, window.id, volunteer.student_id,
                    generate_current_token(volunteer.secret_key, volunteer.student_id, window.id), student.id,
                )

        async def manual_mark():
            async with maker() as db:
                return await AttendanceService.mark_attendance_manual(
                    db, event_session.id, window.id, volunteer.student_id, student.student_id,
                )

        results = await asyncio.wait_for(asyncio.gather(qr_scan(), manual_mark(), return_exceptions=True), timeout=10)
        assert sum(isinstance(result, ConflictError) for result in results) == 1, results
        assert sum(not isinstance(result, BaseException) for result in results) == 1, results
        async with maker() as db:
            registration = (await db.exec(select(ActivityRegistration).where(
                ActivityRegistration.activity_id == activity.id, ActivityRegistration.student_id == student.id,
            ))).one()
            assert registration.source == RegistrationSource.WALK_IN
            assert (await db.exec(select(func.count()).select_from(AttendanceCheck))).one() == 1
            assert (await db.exec(select(func.count()).select_from(VolunteerScanLog))).one() == 1
    finally:
        await scoped.dispose()
        async with engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await engine.dispose()
