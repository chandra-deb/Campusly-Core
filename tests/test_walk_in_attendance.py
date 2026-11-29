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
from app.services import attendance_service, volunteer_service
from app.services.attendance_service import AttendanceService
from app.services.registration_service import RegistrationService
from app.services.scheduler_service import reschedule_all_pending_expirations, send_attendance_reminders
from app.utils.volunteer_token import generate_current_token, generate_secret_key, generate_token_for_interval
from tests.factories import assign_president, create_registration, create_student
from tests.migrations import migrate


def auth(student):
    token = create_access_token({"sub": student.user_id, "student_id": student.id})
    return {"Authorization": f"Bearer {token}"}


def freeze_attendance_time(monkeypatch, when):
    class AttendanceClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return when.astimezone(tz) if tz else when.replace(tzinfo=None)

    monkeypatch.setattr(attendance_service, "datetime", AttendanceClock)
    monkeypatch.setattr(volunteer_service, "datetime", AttendanceClock)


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


async def test_walk_in_qr_marks_attendance_with_existing_live_progress(
    client, db_session, test_organization, monkeypatch,
):
    now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    freeze_attendance_time(monkeypatch, now)
    activity, event_session, volunteer, president = await seed_match(db_session, test_organization, now)
    full = await create_student(db_session)
    late = await create_student(db_session)
    owner = auth(president)
    windows = f"/api/attendance/sessions/{event_session.id}/windows"
    stats_url = f"/api/attendance/activities/{activity.id}/sessions/{event_session.id}/stats"
    progress_url = f"/api/activities/{activity.id}/progress"
    live = {"is_live": True, "duration_minutes": 10}

    def qr_payload(window_id, token=None):
        return {
            "type": "volunteer", "window_id": window_id, "volunteer_id": volunteer.student_id,
            "token": token or generate_current_token(volunteer.secret_key, volunteer.student_id, window_id),
        }

    static = await client.post(windows, headers=owner, json=live)
    assert static.status_code == 400, static.text
    opening = await client.post(windows, headers=owner, json=live | {"attendance_mode": "VOLUNTEER"})
    assert opening.status_code == 201, opening.text
    window_id = opening.json()["id"]
    expired = generate_token_for_interval(volunteer.secret_key, volunteer.student_id, window_id, 0)
    rejected = await client.post("/api/attendance/mark", headers=auth(full), json=qr_payload(window_id, expired))
    assert rejected.status_code == 400, rejected.text
    legacy = await client.post("/api/attendance/scan", headers=auth(full), json={
        "qr_token": opening.json()["qr_token"],
    })
    assert legacy.status_code == 400, legacy.text
    assert (await db_session.exec(select(ActivityRegistration))).all() == []

    marked = await client.post("/api/attendance/mark", headers=auth(full), json=qr_payload(window_id))
    assert marked.status_code == 200, marked.text
    duplicate = await client.post("/api/attendance/mark", headers=auth(full), json=qr_payload(window_id))
    assert duplicate.status_code == 409, duplicate.text

    # A new window immediately updates progress during the same session.
    freeze_attendance_time(monkeypatch, now + timedelta(minutes=30))
    closing = await client.post(windows, headers=owner, json=live | {"attendance_mode": "VOLUNTEER"})
    assert closing.status_code == 201, closing.text
    closing_id = closing.json()["id"]
    progress = await client.get(progress_url, headers=auth(full))
    assert progress.json()["summary"]["attended_windows"] == 1
    assert progress.json()["summary"]["total_windows"] == 2
    assert progress.json()["sessions"][0]["is_complete"] is False

    for student in (full, late):
        marked = await client.post("/api/attendance/mark", headers=auth(student), json=qr_payload(closing_id))
        assert marked.status_code == 200, marked.text
    registrations = (await db_session.exec(select(ActivityRegistration))).all()
    assert {reg.student_id: reg.source for reg in registrations} == {
        full.id: RegistrationSource.WALK_IN, late.id: RegistrationSource.WALK_IN,
    }
    assert len(registrations) == 2
    assert (await db_session.exec(select(func.count()).select_from(AttendanceCheck))).one() == 3

    live_stats = (await client.get(stats_url, headers=owner)).json()
    assert live_stats["total_registered"] == 2
    assert live_stats["completion_stats"] == {"completed_all": 1, "completed_partial": 1, "completed_none": 0}
    assert [window["total_scanned"] for window in live_stats["windows"]] == [1, 2]
    assert [window["scan_percentage"] for window in live_stats["windows"]] == [50.0, 100.0]
    assert "attendees" not in live_stats
    progress = await client.get(progress_url, headers=auth(full))
    assert progress.json()["sessions"][0]["is_complete"] is True
    history = await client.get("/api/me/participation-history", headers=auth(full))
    assert history.json()["activities"][0]["attended_sessions"] == 1


@pytest.mark.parametrize("entry_mode", [ActivityEntryMode.WALK_IN, ActivityEntryMode.REGISTERED])
async def test_manual_lookup_and_first_mark_respect_entry_mode(
    client, db_session, test_organization, monkeypatch, entry_mode,
):
    now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    freeze_attendance_time(monkeypatch, now)
    activity, event_session, _, president = await seed_match(db_session, test_organization, now)
    activity.entry_mode = entry_mode
    student = await create_student(db_session, name="Manual Match Student")
    other = await create_student(db_session, name="Manual Match Other")
    is_walk_in = entry_mode == ActivityEntryMode.WALK_IN
    if not is_walk_in:
        await create_registration(db_session, student=other, activity=activity)

    owner = auth(president)
    windows = f"/api/attendance/sessions/{event_session.id}/windows"
    session_url = f"/api/sessions/{event_session.id}/volunteer"
    search_url = f"{session_url}/registered-students"
    live = {"is_live": True, "duration_minutes": 10, "attendance_mode": "VOLUNTEER"}
    if is_walk_in:
        before_open = await client.get(search_url, headers=owner, params={"q": "Manual Match"})
        assert before_open.json()["results"] == []
    opening = await client.post(windows, headers=owner, json=live)
    assert opening.status_code == 201, opening.text
    window_id = opening.json()["id"]
    mark_url = f"{session_url}/windows/{window_id}/mark-manual"

    results = await client.get(search_url, headers=owner, params={"q": "manual match"})
    expected_matches = {other.id, student.id} if is_walk_in else {other.id}
    assert {row["student_id"] for row in results.json()["results"]} == expected_matches
    outsider = await client.get(search_url, headers=auth(student), params={"q": "Manual Match"})
    assert outsider.status_code in (403, 404)

    payload = {"student_number": student.student_id}
    first = await client.post(mark_url, headers=owner, json=payload)
    assert first.status_code == (200 if is_walk_in else 403), first.text
    if not is_walk_in:
        existing = await client.post(mark_url, headers=owner, json={"student_number": other.student_id})
        assert existing.status_code == 200, existing.text
        assert (await db_session.exec(select(ActivityRegistration.student_id))).all() == [other.id]
        return

    number_match = await client.get(search_url, headers=owner, params={"q": student.student_id[-4:]})
    assert student.id in {row["student_id"] for row in number_match.json()["results"]}
    wildcard = await client.get(search_url, headers=owner, params={"q": "%%"})
    assert wildcard.json()["results"] == []
    duplicate = await client.post(mark_url, headers=owner, json=payload)
    assert duplicate.status_code == 409, duplicate.text
    registration = (await db_session.exec(select(ActivityRegistration))).one()
    assert registration.student_id == student.id
    assert registration.source == RegistrationSource.WALK_IN
    first_registration_id = registration.id

    freeze_attendance_time(monkeypatch, now + timedelta(minutes=30))
    expired = await client.get(search_url, headers=owner, params={"q": "Manual Match"})
    assert expired.json()["results"] == []
    second = await client.post(windows, headers=owner, json=live)
    assert second.status_code == 201, second.text
    second_url = f"{session_url}/windows/{second.json()['id']}/mark-manual"
    for attendee in (student, other):
        marked = await client.post(second_url, headers=owner, json={"student_number": attendee.student_id})
        assert marked.status_code == 200, marked.text
    registrations = (await db_session.exec(select(ActivityRegistration))).all()
    assert len(registrations) == 2
    assert {reg.student_id: reg.id for reg in registrations}[student.id] == first_registration_id
    assert (await db_session.exec(select(func.count()).select_from(AttendanceCheck))).one() == 3


async def test_first_manual_and_qr_mark_race_on_independent_connections(postgres_url, monkeypatch):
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
