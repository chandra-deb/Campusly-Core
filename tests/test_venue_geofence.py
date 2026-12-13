"""Tests for reusable venues and per-session check-in geofences."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlmodel import select

from app.core.security import create_access_token
from app.exceptions import ValidationError
from app.models import Activity, ActivitySession, ActivityStatus, ActivityType, AttendanceCheck, SessionVolunteer
from app.models.enums import ActivityEntryMode, GeofenceMode, UserType
from app.services.geofence_service import (
    ACCURACY_BUFFER_M,
    evaluate_geofence,
    haversine_m,
)
from app.utils.volunteer_token import generate_current_token, generate_secret_key
from tests.factories import assign_president, create_student
from tests.migrations import migrate  # noqa: F401 - ensures revision history is exercised


def auth(user):
    student_id = getattr(user, "user_id", None) or user.id
    return {"Authorization": f"Bearer {create_access_token({'sub': student_id, 'student_id': student_id})}"}


def freeze_attendance_time(monkeypatch, when):
    from app.services import attendance_service

    class AttendanceClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return when.astimezone(tz) if tz else when.replace(tzinfo=None)

    monkeypatch.setattr(attendance_service, "datetime", AttendanceClock)


class FakeLocation:
    def __init__(self, latitude=None, longitude=None, accuracy_m=None, captured_at=None):
        self.latitude = latitude
        self.longitude = longitude
        self.accuracy_m = accuracy_m
        self.location_captured_at = captured_at


def fake_session(mode=GeofenceMode.OFF, radius=75):
    return SimpleNamespace(
        geofence_mode=mode,
        latitude=32.0,
        longitude=118.0,
        radius_m=radius,
    )


def test_haversine_distance():
    assert haversine_m(32.0, 118.0, 32.0, 118.0) == 0
    # One degree of latitude is about 111.2 km on Earth.
    assert 111_000 < haversine_m(32.0, 118.0, 33.0, 118.0) < 111_500


def test_geofence_modes_and_failure_codes():
    inside = FakeLocation(32.0, 118.0, accuracy_m=8)
    outside = FakeLocation(32.01, 118.0, accuracy_m=8)  # ~1.1 km away

    assert evaluate_geofence(fake_session(GeofenceMode.OFF), outside).result is None

    advisory = evaluate_geofence(fake_session(GeofenceMode.ADVISORY), outside)
    assert advisory.result == "OUTSIDE"
    assert advisory.distance_m > 1000

    passed = evaluate_geofence(fake_session(GeofenceMode.ENFORCED), inside)
    assert passed.result == "PASS"

    with pytest.raises(ValidationError) as exc:
        evaluate_geofence(fake_session(GeofenceMode.ENFORCED), outside)
    assert exc.value.details["error_code"] == "OUTSIDE_GEOFENCE"

    with pytest.raises(ValidationError) as exc:
        evaluate_geofence(fake_session(GeofenceMode.ENFORCED), None)
    assert exc.value.details["error_code"] == "LOCATION_REQUIRED"

    inaccurate = FakeLocation(32.0, 118.0, accuracy_m=200)
    assert evaluate_geofence(fake_session(GeofenceMode.ADVISORY), inaccurate).result == "INACCURATE"

    stale = FakeLocation(
        32.0, 118.0, accuracy_m=5,
        captured_at=datetime.now(timezone.utc) - timedelta(minutes=5),
    )
    assert evaluate_geofence(fake_session(GeofenceMode.ADVISORY), stale).result == "STALE"


def test_accuracy_buffer_allows_edge_case():
    # 80 m away, 30 m accuracy, 75 m radius: within radius + capped buffer.
    near_edge = FakeLocation(32.0, 118.0009, accuracy_m=100)
    result = evaluate_geofence(fake_session(GeofenceMode.ENFORCED, 75), near_edge)
    assert result.result == "PASS"
    assert result.distance_m <= 75 + ACCURACY_BUFFER_M


async def test_president_can_manage_org_venue_but_not_campus_venue(
    client, db_session, test_organization, admin_user,
):
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    outsider = await create_student(db_session)

    created = await client.post("/api/venues", headers=auth(president), json={
        "name": "Sports Field", "latitude": 32.1, "longitude": 118.1,
        "default_radius_m": 100, "org_id": test_organization.id,
    })
    assert created.status_code == 201, created.text
    venue = created.json()
    assert venue["org_id"] == test_organization.id

    denied = await client.patch(f"/api/venues/{venue['id']}", headers=auth(outsider), json={"name": "Hacked"})
    assert denied.status_code == 403

    updated = await client.patch(f"/api/venues/{venue['id']}", headers=auth(president), json={"default_radius_m": 150})
    assert updated.status_code == 200, updated.text
    assert updated.json()["default_radius_m"] == 150

    campus = await client.post("/api/venues", headers=auth(admin_user), json={
        "name": "Campus Stadium", "latitude": 32.2, "longitude": 118.2,
    })
    assert campus.status_code == 201, campus.text
    assert campus.json()["org_id"] is None

    denied_global = await client.patch(
        f"/api/venues/{campus.json()['id']}", headers=auth(president), json={"name": "Hacked"}
    )
    assert denied_global.status_code == 403

    listed = await client.get("/api/venues", headers=auth(president))
    assert {row["id"] for row in listed.json()} == {venue["id"], campus.json()["id"]}

    deactivated = await client.delete(f"/api/venues/{venue['id']}", headers=auth(president))
    assert deactivated.status_code == 200
    listed = await client.get("/api/venues", headers=auth(president))
    assert venue["id"] not in {row["id"] for row in listed.json()}


async def _seed_walk_in(db_session, org, now):
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=org)
    activity = Activity(
        org_id=org.id, created_by=president.user_id, title="Walk-in match",
        type=ActivityType.GENERAL, status=ActivityStatus.PUBLISHED,
        entry_mode=ActivityEntryMode.WALK_IN,
        start_date=now - timedelta(minutes=10), end_date=now + timedelta(hours=1),
    )
    db_session.add(activity)
    await db_session.flush()
    event_session = ActivitySession(
        activity_id=activity.id, session_number=1, session_date=now.date(),
        start_time=activity.start_date, end_time=activity.end_date,
    )
    db_session.add(event_session)
    await db_session.flush()
    volunteer = SessionVolunteer(
        session_id=event_session.id, student_id=president.id,
        assigned_by_user_id=president.user_id,
        secret_key=generate_secret_key(), shift_started_at=now,
    )
    db_session.add(volunteer)
    await db_session.flush()
    return activity, event_session, volunteer, president


async def test_geofence_copy_from_venue_survives_venue_edit(
    client, db_session, test_organization, monkeypatch,
):
    now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    freeze_attendance_time(monkeypatch, now)
    activity, event_session, _, president = await _seed_walk_in(db_session, test_organization, now)

    venue = (await client.post("/api/venues", headers=auth(president), json={
        "name": "North Field", "latitude": 32.05, "longitude": 118.05,
        "default_radius_m": 75, "org_id": test_organization.id,
    })).json()

    response = await client.patch(
        f"/api/activities/{activity.id}/sessions/{event_session.id}/geofence",
        headers=auth(president),
        json={"mode": "ENFORCED", "venue_id": venue["id"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["geofence"]["latitude"] == 32.05
    assert response.json()["geofence"]["radius_m"] == 75

    await client.patch(f"/api/venues/{venue['id']}", headers=auth(president), json={
        "latitude": 40.0, "longitude": 120.0,
    })
    unchanged = await client.get(f"/api/activities/{activity.id}", headers=auth(president))
    sessions = unchanged.json()["sessions"]
    applied = next(row for row in sessions if row["id"] == event_session.id)
    assert applied["geofence"]["latitude"] == 32.05


async def test_enforced_geofence_blocks_outside_check_in(
    client, db_session, test_organization, monkeypatch,
):
    now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    freeze_attendance_time(monkeypatch, now)
    activity, event_session, volunteer, president = await _seed_walk_in(db_session, test_organization, now)
    student = await create_student(db_session)

    await client.patch(
        f"/api/activities/{activity.id}/sessions/{event_session.id}/geofence",
        headers=auth(president),
        json={"mode": "ENFORCED", "latitude": 32.0, "longitude": 118.0, "radius_m": 75},
    )
    opened = await client.post(
        f"/api/attendance/sessions/{event_session.id}/windows",
        headers=auth(president),
        json={"is_live": True, "duration_minutes": 10, "attendance_mode": "VOLUNTEER"},
    )
    assert opened.status_code == 201, opened.text
    window_id = opened.json()["id"]

    def payload(**location):
        return {
            "type": "volunteer",
            "window_id": window_id,
            "volunteer_id": volunteer.student_id,
            "token": generate_current_token(volunteer.secret_key, volunteer.student_id, window_id),
            **location,
        }

    outside = await client.post("/api/attendance/mark", headers=auth(student), json=payload(
        latitude=32.01, longitude=118.0, accuracy_m=8,
    ))
    assert outside.status_code == 400, outside.text
    assert outside.json()["details"]["error_code"] == "OUTSIDE_GEOFENCE"
    assert (await db_session.exec(select(AttendanceCheck))).all() == []

    inside = await client.post("/api/attendance/mark", headers=auth(student), json=payload(
        latitude=32.0001, longitude=118.0, accuracy_m=8,
    ))
    assert inside.status_code == 200, inside.text
    check = (await db_session.exec(select(AttendanceCheck))).one()
    assert check.geofence_result == "PASS"
    assert check.distance_m is not None and check.distance_m < 75


async def test_advisory_geofence_logs_outside_without_blocking(
    client, db_session, test_organization, monkeypatch,
):
    now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    freeze_attendance_time(monkeypatch, now)
    activity, event_session, volunteer, president = await _seed_walk_in(db_session, test_organization, now)
    student = await create_student(db_session)

    await client.patch(
        f"/api/activities/{activity.id}/sessions/{event_session.id}/geofence",
        headers=auth(president),
        json={"mode": "ADVISORY", "latitude": 32.0, "longitude": 118.0, "radius_m": 75},
    )
    opened = await client.post(
        f"/api/attendance/sessions/{event_session.id}/windows",
        headers=auth(president),
        json={"is_live": True, "duration_minutes": 10, "attendance_mode": "VOLUNTEER"},
    )
    window_id = opened.json()["id"]

    marked = await client.post("/api/attendance/mark", headers=auth(student), json={
        "type": "volunteer", "window_id": window_id,
        "volunteer_id": volunteer.student_id,
        "token": generate_current_token(volunteer.secret_key, volunteer.student_id, window_id),
        "latitude": 33.0, "longitude": 118.0, "accuracy_m": 8,
    })
    assert marked.status_code == 200, marked.text
    check = (await db_session.exec(select(AttendanceCheck))).one()
    assert check.geofence_result == "OUTSIDE"
    assert check.distance_m > 1000


async def test_manual_mark_requires_location_when_enforced(
    client, db_session, test_organization, monkeypatch,
):
    now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    freeze_attendance_time(monkeypatch, now)
    activity, event_session, _, president = await _seed_walk_in(db_session, test_organization, now)
    student = await create_student(db_session)

    await client.patch(
        f"/api/activities/{activity.id}/sessions/{event_session.id}/geofence",
        headers=auth(president),
        json={"mode": "ENFORCED", "latitude": 32.0, "longitude": 118.0, "radius_m": 75},
    )
    opened = await client.post(
        f"/api/attendance/sessions/{event_session.id}/windows",
        headers=auth(president),
        json={"is_live": True, "duration_minutes": 10, "attendance_mode": "VOLUNTEER"},
    )
    window_id = opened.json()["id"]
    url = f"/api/sessions/{event_session.id}/volunteer/windows/{window_id}/mark-manual"

    denied = await client.post(url, headers=auth(president), json={"student_number": student.student_id})
    assert denied.status_code == 400, denied.text
    assert denied.json()["details"]["error_code"] == "LOCATION_REQUIRED"

    allowed = await client.post(url, headers=auth(president), json={
        "student_number": student.student_id,
        "latitude": 32.0, "longitude": 118.0, "accuracy_m": 8,
    })
    assert allowed.status_code == 200, allowed.text
