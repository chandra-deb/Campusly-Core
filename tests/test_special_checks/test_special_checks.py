"""Behavioral tests for the activity-wide special student check feature.

Covers the full lifecycle through the real API routes:
president opens/closes the window, registered students activate their
rotating QR, on-shift volunteers scan / mark manually, duplicates return
ALREADY_MARKED, and closing the window invalidates outstanding secrets.
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlmodel import select

from app.core.security import create_access_token, hash_password
from app.models import (
    ActivitySession,
    ActivityRegistration,
    OrganizationRole,
    SessionVolunteer,
    SpecialCheck,
    SpecialCheckWindow,
    SpecialQrKey,
    Student,
    User,
)
from app.models.enums import (
    Department,
    OrgRole,
    RegistrationStatus,
    SessionStatus,
    UserType,
)
from app.utils.special_qr_token import (
    build_qr_payload,
    generate_secret_key,
    generate_token_for_interval,
    get_current_interval,
)

_counter = {"n": 0}


async def make_student(db, *, email=None, student_number=None):
    _counter["n"] += 1
    n = _counter["n"]
    user = User(
        id=str(uuid.uuid4()),
        email=email or f"sc{n}@test.com",
        password_hash=hash_password("pw123456"),
        name=f"Special Test Student {n}",
        user_type=UserType.STUDENT,
        is_active=True,
    )
    db.add(user)
    await db.flush()
    student = Student(
        user_id=user.id,
        student_id=student_number or f"STU-SC-{n:04d}",
        department=Department.CST,
        year=2,
    )
    db.add(student)
    await db.flush()
    return user, student


def auth(user) -> dict:
    return {"Authorization": f"Bearer {create_access_token({'sub': user.id})}"}


@pytest_asyncio.fixture
async def setup(db_session, published_activity):
    """President, on-shift volunteer, two registered students, one session."""
    president_user, president_student = await make_student(db_session)
    db_session.add(
        OrganizationRole(
            student_id=president_student.id,
            org_id=published_activity.org_id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )

    volunteer_user, volunteer_student = await make_student(db_session)
    participant_user, participant_student = await make_student(db_session)
    participant2_user, participant2_student = await make_student(db_session)
    outsider_user, outsider_student = await make_student(db_session)  # not registered

    now = datetime.now(timezone.utc)
    activity_session = ActivitySession(
        activity_id=published_activity.id,
        session_number=1,
        session_date=now.date() + timedelta(days=14),
        start_time=now + timedelta(days=14),
        end_time=now + timedelta(days=14, hours=2),
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(activity_session)
    await db_session.flush()

    db_session.add(
        SessionVolunteer(
            session_id=activity_session.id,
            student_id=volunteer_student.id,
            assigned_by_user_id=president_user.id,
            secret_key=uuid.uuid4().hex + uuid.uuid4().hex,  # on shift
            shift_started_at=now,
            is_active=True,
        )
    )
    for s in (participant_student, participant2_student):
        db_session.add(
            ActivityRegistration(
                student_id=s.id,
                activity_id=published_activity.id,
                status=RegistrationStatus.REGISTERED,
            )
        )
    await db_session.flush()

    return {
        "activity": published_activity,
        "president": president_user,
        "volunteer": volunteer_user,
        "volunteer_student": volunteer_student,
        "participant": participant_user,
        "participant2": participant2_user,
        "participant2_student": participant2_student,
        "outsider": outsider_user,
        "outsider_student": outsider_student,
    }


@pytest_asyncio.fixture
async def open_window(client, setup):
    """Open the special check window before the test."""
    activity = setup["activity"]
    resp = await client.post(
        f"/api/activities/{activity.id}/special-checks/window/open",
        headers=auth(setup["president"]),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def activate_qr(client, setup, which="participant"):
    activity = setup["activity"]
    resp = await client.post(
        f"/api/activities/{activity.id}/special-checks/my-qr",
        headers=auth(setup[which]),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def current_qr_payload(qr_response):
    token = generate_token_for_interval(
        qr_response["secret_key"],
        qr_response["student_id"],
        qr_response["activity_id"],
        get_current_interval(),
    )
    return build_qr_payload(qr_response["student_id"], qr_response["activity_id"], token)


@pytest.mark.asyncio
async def test_full_lifecycle(client, setup, open_window, db_session):
    activity = setup["activity"]
    volunteer_h = auth(setup["volunteer"])

    # Duplicate open -> 409
    dup = await client.post(
        f"/api/activities/{activity.id}/special-checks/window/open",
        headers=auth(setup["president"]),
    )
    assert dup.status_code == 409, dup.text

    qr = await activate_qr(client, setup)
    assert qr["secret_key"]
    assert qr["rotation_interval_seconds"] == 30

    # Volunteer scans the student's QR -> MARKED
    scan = await client.post(
        f"/api/activities/{activity.id}/special-checks/scan",
        headers=volunteer_h,
        json={"qr_payload": current_qr_payload(qr)},
    )
    assert scan.status_code == 200, scan.text
    assert scan.json()["status"] == "MARKED"
    assert scan.json()["student"]["student_id"] == qr["student_id"]

    # Second scan -> ALREADY_MARKED, not an error
    dup_scan = await client.post(
        f"/api/activities/{activity.id}/special-checks/scan",
        headers=volunteer_h,
        json={"qr_payload": current_qr_payload(qr)},
    )
    assert dup_scan.status_code == 200, dup_scan.text
    assert dup_scan.json()["status"] == "ALREADY_MARKED"

    # Manual mark for the second participant.
    manual = await client.post(
        f"/api/activities/{activity.id}/special-checks/mark-manual",
        headers=volunteer_h,
        json={"student_number": setup["participant2_student"].student_id},
    )
    assert manual.status_code == 200, manual.text
    assert manual.json()["status"] == "MARKED"
    assert manual.json()["method"] == "MANUAL"

    dup_manual = await client.post(
        f"/api/activities/{activity.id}/special-checks/mark-manual",
        headers=volunteer_h,
        json={"student_number": setup["participant2_student"].student_id},
    )
    assert dup_manual.status_code == 200, dup_manual.text
    assert dup_manual.json()["status"] == "ALREADY_MARKED"

    # President sees both marks
    listing = await client.get(
        f"/api/activities/{activity.id}/special-checks",
        headers=auth(setup["president"]),
    )
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["total"] == 2
    assert body["window_open"] is True

    # Student history
    mine = await client.get("/api/me/special-checks", headers=auth(setup["participant"]))
    assert mine.status_code == 200, mine.text
    assert mine.json()["total"] == 1
    assert mine.json()["checks"][0]["method"] == "QR_SCAN"

    # Close -> outstanding secrets cleared
    close = await client.post(
        f"/api/activities/{activity.id}/special-checks/window/close",
        headers=auth(setup["president"]),
    )
    assert close.status_code == 200, close.text
    assert close.json()["total_marked"] == 2

    keys = (await db_session.exec(select(SpecialQrKey))).all()
    assert keys, "QR key rows should exist"
    assert all(k.secret_key is None and not k.is_active for k in keys)

    # QR activation and scanning rejected once the window is closed
    after = await client.post(
        f"/api/activities/{activity.id}/special-checks/my-qr",
        headers=auth(setup["participant"]),
    )
    assert after.status_code == 400, after.text

    expired_scan = await client.post(
        f"/api/activities/{activity.id}/special-checks/scan",
        headers=volunteer_h,
        json={"qr_payload": current_qr_payload(qr)},
    )
    assert expired_scan.status_code == 400, expired_scan.text


@pytest.mark.asyncio
async def test_scan_rejects_bad_payloads(client, setup, open_window):
    activity = setup["activity"]
    volunteer_h = auth(setup["volunteer"])

    bad = await client.post(
        f"/api/activities/{activity.id}/special-checks/scan",
        headers=volunteer_h,
        json={"qr_payload": "not-a-valid-payload"},
    )
    assert bad.status_code == 400, bad.text

    # Valid shape, wrong activity id
    qr = await activate_qr(client, setup)
    wrong_activity = current_qr_payload(qr).replace(
        f':{qr["activity_id"]}:', ":999999:", 1
    )
    resp = await client.post(
        f"/api/activities/{activity.id}/special-checks/scan",
        headers=volunteer_h,
        json={"qr_payload": wrong_activity},
    )
    assert resp.status_code == 400, resp.text

    # Tampered token -> expired/invalid
    tampered = build_qr_payload(qr["student_id"], qr["activity_id"], "0" * 16)
    resp = await client.post(
        f"/api/activities/{activity.id}/special-checks/scan",
        headers=volunteer_h,
        json={"qr_payload": tampered},
    )
    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_student_must_be_registered_to_activate(client, setup, open_window):
    activity = setup["activity"]
    resp = await client.post(
        f"/api/activities/{activity.id}/special-checks/my-qr",
        headers=auth(setup["outsider"]),
    )
    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_non_volunteer_cannot_scan(client, setup, open_window):
    """A student who is not an on-shift volunteer cannot scan."""
    activity = setup["activity"]
    qr = await activate_qr(client, setup)
    payload = current_qr_payload(qr)

    resp = await client.post(
        f"/api/activities/{activity.id}/special-checks/scan",
        headers=auth(setup["participant"]),  # registered student, not a volunteer
        json={"qr_payload": payload},
    )
    assert resp.status_code == 404, resp.text


@pytest.mark.asyncio
async def test_volunteer_must_be_on_shift(client, setup, open_window, db_session):
    """An assigned-but-off-shift volunteer is rejected with a clear error."""
    activity = setup["activity"]
    stmt = select(SessionVolunteer).where(
        SessionVolunteer.student_id == setup["volunteer_student"].id
    )
    vol = (await db_session.exec(stmt)).first()
    vol.secret_key = None
    vol.shift_started_at = None

    qr = await activate_qr(client, setup)
    payload = current_qr_payload(qr)
    resp = await client.post(
        f"/api/activities/{activity.id}/special-checks/scan",
        headers=auth(setup["volunteer"]),
        json={"qr_payload": payload},
    )
    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_concurrent_duplicate_scan_returns_already_marked(
    client, setup, open_window, db_session, monkeypatch
):
    """A losing duplicate insert returns the original mark.

    Simulate the race: the pre-insert existence check finds nothing (as it
    would in a racing transaction), but the atomic insert finds a conflict.
    The service must report ALREADY_MARKED.
    """
    from app.services import special_check_service as svc

    activity = setup["activity"]
    qr = await activate_qr(client, setup)

    scan_url = f"/api/activities/{activity.id}/special-checks/scan"
    first = await client.post(
        scan_url, headers=auth(setup["volunteer"]), json={"qr_payload": current_qr_payload(qr)}
    )
    assert first.status_code == 200
    assert first.json()["status"] == "MARKED"

    original = svc._get_existing_check
    first_lookup = True

    async def racing_existing(session, activity_id, student_id):
        nonlocal first_lookup
        if first_lookup:
            first_lookup = False
            return None  # simulate the pre-insert lookup losing the race
        return await original(session, activity_id, student_id)

    with monkeypatch.context() as patch:
        patch.setattr(svc, "_get_existing_check", racing_existing)
        second = await client.post(
            scan_url,
            headers=auth(setup["volunteer"]),
            json={"qr_payload": current_qr_payload(qr)},
        )

    assert second.status_code == 200, second.text
    assert second.json()["status"] == "ALREADY_MARKED"

    checks = (await db_session.exec(select(SpecialCheck))).all()
    assert len(checks) == 1, "Only one SpecialCheck row must exist"


@pytest.mark.asyncio
async def test_concurrent_window_open_returns_conflict(
    client, setup, open_window, db_session, monkeypatch
):
    """A racing open_window must surface as 409."""
    from app.services import special_check_service as svc

    activity = setup["activity"]
    url = f"/api/activities/{activity.id}/special-checks/window/open"
    headers = auth(setup["president"])

    async def racing_open_window(session, activity_id):
        return None  # hide the open window from the pre-check

    with monkeypatch.context() as patch:
        patch.setattr(svc, "_get_open_window", racing_open_window)
        resp = await client.post(url, headers=headers)

    assert resp.status_code == 409, resp.text
    from app.models import SpecialCheckWindow

    windows = (await db_session.exec(
        select(SpecialCheckWindow).where(SpecialCheckWindow.activity_id == activity.id)
    )).all()
    assert len(windows) == 1


async def test_reopen_preserves_count_and_requires_new_qr(client, setup, open_window):
    activity = setup["activity"]
    prefix = f"/api/activities/{activity.id}/special-checks"
    president = auth(setup["president"])
    volunteer = auth(setup["volunteer"])
    old_qr = await activate_qr(client, setup)
    marked = await client.post(f"{prefix}/scan", headers=volunteer,
        json={"qr_payload": current_qr_payload(old_qr)})
    assert marked.status_code == 200, marked.text
    closed = await client.post(f"{prefix}/window/close", headers=president)
    assert closed.status_code == 200, closed.text
    reopened = await client.post(f"{prefix}/window/open", headers=president)
    assert reopened.status_code == 201, reopened.text
    assert reopened.json()["window"]["total_marked"] == 1
    status = await client.get(f"{prefix}/window", headers=president)
    assert status.json()["total_marked"] == 1
    rejected = await client.post(f"{prefix}/scan", headers=volunteer,
        json={"qr_payload": current_qr_payload(old_qr)})
    assert rejected.status_code == 400, rejected.text
    new_qr = await activate_qr(client, setup)
    assert new_qr["secret_key"] != old_qr["secret_key"]
    duplicate = await client.post(f"{prefix}/scan", headers=volunteer,
        json={"qr_payload": current_qr_payload(new_qr)})
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["status"] == "ALREADY_MARKED"


async def test_scan_rejects_key_from_previous_window(client, setup, open_window, db_session):
    activity = setup["activity"]
    prefix = f"/api/activities/{activity.id}/special-checks"
    qr = await activate_qr(client, setup)
    key = (await db_session.exec(select(SpecialQrKey).where(
        SpecialQrKey.activity_id == activity.id))).one()
    old_window_id = key.window_id
    closed = await client.post(f"{prefix}/window/close", headers=auth(setup["president"]))
    assert closed.status_code == 200, closed.text
    reopened = await client.post(f"{prefix}/window/open", headers=auth(setup["president"]))
    assert reopened.status_code == 201, reopened.text
    # Simulate a legacy key left active by the old activation/closure race.
    key.secret_key = qr["secret_key"]
    key.is_active = True
    assert key.window_id == old_window_id
    await db_session.flush()
    rejected = await client.post(f"{prefix}/scan", headers=auth(setup["volunteer"]),
        json={"qr_payload": current_qr_payload(qr)})
    assert rejected.status_code == 400, rejected.text
    assert not (await db_session.exec(select(SpecialCheck))).all()


@pytest.mark.parametrize("active_on_shift", [False, True])
async def test_mixed_assignments_require_an_active_shift(
    client, setup, open_window, db_session, active_on_shift,
):
    activity = setup["activity"]
    prefix = f"/api/activities/{activity.id}/special-checks"
    volunteer = (await db_session.exec(select(SessionVolunteer).where(
        SessionVolunteer.student_id == setup["volunteer_student"].id))).one()
    volunteer.is_active = False  # stale on-shift secret must not grant access
    now = datetime.now(timezone.utc)
    second_session = ActivitySession(activity_id=activity.id, session_number=2,
        session_date=now.date(), start_time=now, end_time=now + timedelta(hours=2))
    db_session.add(second_session)
    await db_session.flush()
    db_session.add(SessionVolunteer(session_id=second_session.id,
        student_id=volunteer.student_id, assigned_by_user_id=setup["president"].id,
        is_active=True, secret_key="active-secret" if active_on_shift else None,
        shift_started_at=now if active_on_shift else None))
    await db_session.flush()
    qr = await activate_qr(client, setup)
    headers = auth(setup["volunteer"])
    responses = [
        await client.get(f"{prefix}/volunteer/status", headers=headers),
        await client.get(f"{prefix}/volunteer/registered-students?q=STU", headers=headers),
        await client.post(f"{prefix}/scan", headers=headers,
            json={"qr_payload": current_qr_payload(qr)}),
        await client.post(f"{prefix}/mark-manual", headers=headers,
            json={"student_number": setup["participant2_student"].student_id}),
    ]
    for response in responses:
        assert response.status_code == (200 if active_on_shift else 400), response.text
    if not active_on_shift:
        assert not (await db_session.exec(select(SpecialCheck))).all()


# ==================== Volunteer: preview/resolve QR (confirmation step) ====================

async def _count_checks(db_session, activity_id):
    return len((await db_session.exec(
        select(SpecialCheck).where(SpecialCheck.activity_id == activity_id)
    )).all())


async def _preview(client, setup, payload, headers=None):
    url = f"/api/activities/{setup['activity'].id}/special-checks/preview"
    return await client.post(
        url, headers=headers or auth(setup["volunteer"]),
        json={"qr_payload": payload},
    )


async def _scan(client, setup, payload, headers=None):
    url = f"/api/activities/{setup['activity'].id}/special-checks/scan"
    return await client.post(
        url, headers=headers or auth(setup["volunteer"]),
        json={"qr_payload": payload},
    )


@pytest.mark.asyncio
async def test_preview_eligible_returns_student_and_creates_no_mark(
    client, setup, open_window, db_session
):
    """A valid QR resolves to ELIGIBLE with full student detail but NO insert."""
    assert await _count_checks(db_session, setup["activity"].id) == 0

    qr = await activate_qr(client, setup)
    payload = current_qr_payload(qr)

    resp = await _preview(client, setup, payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["status"] == "ELIGIBLE"
    assert body["marked_at"] is None
    assert body["marked_by_name"] is None
    assert setup["participant"].name in body["message"]

    student = (await db_session.exec(
        select(Student).where(Student.user_id == setup["participant"].id)
    )).one()
    assert body["student"] == {
        "student_id": student.id,
        "university_id": student.student_id,
        "name": setup["participant"].name,
        "department": student.department.value,
        "year": student.year,
    }

    # Pure read: preview must not create a mark.
    assert await _count_checks(db_session, setup["activity"].id) == 0


@pytest.mark.asyncio
async def test_preview_already_marked_returns_original_mark_details(
    client, setup, open_window, db_session
):
    """A second resolve returns ALREADY_MARKED with the ORIGINAL mark info."""
    qr = await activate_qr(client, setup)
    payload = current_qr_payload(qr)

    first = await _scan(client, setup, payload)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "MARKED"
    original = first.json()
    assert await _count_checks(db_session, setup["activity"].id) == 1

    resp = await _preview(client, setup, payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["status"] == "ALREADY_MARKED"
    assert body["student"] == original["student"]
    assert body["marked_at"] == original["marked_at"]
    assert body["marked_by_name"] == original["marked_by_name"]
    assert setup["participant"].name in body["message"]

    # Still exactly one mark after preview.
    assert await _count_checks(db_session, setup["activity"].id) == 1


@pytest.mark.asyncio
async def test_preview_bad_payloads_match_scan_errors(client, setup, open_window):
    """Malformed / wrong-activity / tampered / expired QRs -> same 400 as scan."""
    qr = await activate_qr(client, setup)

    bad_payloads = [
        "not-a-valid-payload",  # malformed
        current_qr_payload(qr).replace(f':{qr["activity_id"]}:', ":999999:", 1),
        build_qr_payload(qr["student_id"], qr["activity_id"], "0" * 16),  # tampered
        build_qr_payload(  # expired (beyond the 1-interval grace window)
            qr["student_id"], qr["activity_id"],
            generate_token_for_interval(
                qr["secret_key"], qr["student_id"], qr["activity_id"],
                get_current_interval() - 5,
            ),
        ),
    ]

    for payload in bad_payloads:
        scan = await _scan(client, setup, payload)
        preview = await _preview(client, setup, payload)
        assert scan.status_code == 400, scan.text
        assert preview.status_code == 400, preview.text
        assert preview.json()["message"] == scan.json()["message"]


@pytest.mark.asyncio
async def test_preview_unregistered_student_matches_scan_error(
    client, setup, open_window, db_session
):
    """A valid token for an unregistered student -> same 400 as scan."""
    activity = setup["activity"]
    window = (await db_session.exec(
        select(SpecialCheckWindow).where(
            SpecialCheckWindow.activity_id == activity.id,
            SpecialCheckWindow.is_open == True,  # noqa: E712
        )
    )).one()
    secret = generate_secret_key()
    db_session.add(SpecialQrKey(
        activity_id=activity.id,
        student_id=setup["outsider_student"].id,
        window_id=window.id,
        secret_key=secret,
        is_active=True,
        activated_at=datetime.now(timezone.utc),
    ))
    await db_session.flush()

    token = generate_token_for_interval(
        secret, setup["outsider_student"].id, activity.id, get_current_interval()
    )
    payload = build_qr_payload(setup["outsider_student"].id, activity.id, token)

    scan = await _scan(client, setup, payload)
    preview = await _preview(client, setup, payload)
    assert scan.status_code == 400, scan.text
    assert preview.status_code == 400, preview.text
    assert preview.json()["message"] == scan.json()["message"] == (
        "Student is not registered for this activity"
    )


@pytest.mark.asyncio
async def test_preview_closed_window_matches_scan_error(client, setup, open_window):
    """Once the window closes, preview fails with the same window-closed 400."""
    qr = await activate_qr(client, setup)
    payload = current_qr_payload(qr)

    closed = await client.post(
        f"/api/activities/{setup['activity'].id}/special-checks/window/close",
        headers=auth(setup["president"]),
    )
    assert closed.status_code == 200, closed.text

    scan = await _scan(client, setup, payload)
    preview = await _preview(client, setup, payload)
    assert scan.status_code == 400, scan.text
    assert preview.status_code == 400, preview.text
    assert preview.json()["message"] == scan.json()["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reuse_scan_request", [True, False])
async def test_preview_reuses_scan_request_validation(
    client, setup, open_window, reuse_scan_request
):
    """The preview request body uses ScanSpecialQrRequest verbatim (10..100)."""
    url_suffix = "scan" if reuse_scan_request else "preview"
    resp = await client.post(
        f"/api/activities/{setup['activity'].id}/special-checks/{url_suffix}",
        headers=auth(setup["volunteer"]),
        json={"qr_payload": "short"},  # < 10 chars
    )
    assert resp.status_code == 422, resp.text


async def _assert_auth_rejected_like_scan(client, setup, headers, payload):
    scan = await _scan(client, setup, payload, headers=headers)
    preview = await _preview(client, setup, payload, headers=headers)
    assert 400 <= scan.status_code < 500, scan.text
    assert preview.status_code == scan.status_code, preview.text
    body = preview.json()
    # No student PII must leak from a rejected caller.
    assert "student" not in body
    assert "marked_at" not in body
    assert "marked_by_name" not in body
    return preview


@pytest.mark.asyncio
async def test_preview_non_volunteer_rejected(client, setup, open_window):
    qr = await activate_qr(client, setup)
    resp = await _assert_auth_rejected_like_scan(
        client, setup, auth(setup["participant"]), current_qr_payload(qr)
    )
    assert resp.status_code == 404, resp.text  # same as scan for non-volunteers


@pytest.mark.asyncio
async def test_preview_off_shift_volunteer_rejected(
    client, setup, open_window, db_session
):
    vol = (await db_session.exec(select(SessionVolunteer).where(
        SessionVolunteer.student_id == setup["volunteer_student"].id
    ))).one()
    vol.secret_key = None
    vol.shift_started_at = None

    qr = await activate_qr(client, setup)
    resp = await _assert_auth_rejected_like_scan(
        client, setup, auth(setup["volunteer"]), current_qr_payload(qr)
    )
    assert resp.status_code == 400, resp.text  # same as scan for off-shift


@pytest.mark.asyncio
async def test_preview_deactivated_volunteer_rejected(
    client, setup, open_window, db_session
):
    vol = (await db_session.exec(select(SessionVolunteer).where(
        SessionVolunteer.student_id == setup["volunteer_student"].id
    ))).one()
    vol.is_active = False

    qr = await activate_qr(client, setup)
    resp = await _assert_auth_rejected_like_scan(
        client, setup, auth(setup["volunteer"]), current_qr_payload(qr)
    )
    assert resp.status_code == 403, resp.text  # same as scan for deactivated


async def _student_for_user(db_session, user):
    return (await db_session.exec(select(Student).where(Student.user_id == user.id))).one()


@pytest.mark.asyncio
async def test_president_bulk_mark_without_any_window(client, setup, db_session):
    """The president can mark students before a window has ever been opened."""
    activity = setup["activity"]
    participant = await _student_for_user(db_session, setup["participant"])
    participant2 = setup["participant2_student"]
    outsider = setup["outsider_student"]
    president = await _student_for_user(db_session, setup["president"])

    resp = await client.post(
        f"/api/activities/{activity.id}/special-checks/bulk-mark",
        headers=auth(setup["president"]),
        json={
            "student_numbers": [
                participant.student_id,
                participant2.student_id,
                outsider.student_id,
                "STU-DOES-NOT-EXIST",
            ]
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 4
    assert body["marked"] == 2
    assert body["already_marked"] == 0
    assert body["failed"] == 2
    assert [result["status"] for result in body["results"]] == [
        "MARKED", "MARKED", "NOT_REGISTERED", "NOT_FOUND",
    ]
    assert body["results"][0]["student"]["university_id"] == participant.student_id
    assert body["results"][0]["marked_by_name"] == setup["president"].name

    checks = (await db_session.exec(select(SpecialCheck).where(
        SpecialCheck.activity_id == activity.id
    ))).all()
    assert len(checks) == 2
    for check in checks:
        assert check.window_id is None
        assert check.method.value == "MANUAL"
        assert check.marked_by_student_id == president.id


@pytest.mark.asyncio
async def test_president_bulk_mark_is_window_independent_and_idempotent(
    client, setup, open_window, db_session
):
    """Closing the scanning window must not block or erase president marks."""
    activity = setup["activity"]
    close = await client.post(
        f"/api/activities/{activity.id}/special-checks/window/close",
        headers=auth(setup["president"]),
    )
    assert close.status_code == 200, close.text

    participant = await _student_for_user(db_session, setup["participant"])
    url = f"/api/activities/{activity.id}/special-checks/bulk-mark"
    first = await client.post(
        url,
        headers=auth(setup["president"]),
        json={"student_numbers": [participant.student_id]},
    )
    assert first.status_code == 200, first.text
    assert first.json()["marked"] == 1
    check = (await db_session.exec(select(SpecialCheck).where(
        SpecialCheck.activity_id == activity.id,
        SpecialCheck.student_id == participant.id,
    ))).one()
    assert check.window_id is None

    again = await client.post(
        url,
        headers=auth(setup["president"]),
        json={"student_numbers": [participant.student_id]},
    )
    assert again.status_code == 200, again.text
    result = again.json()
    assert result["marked"] == 0
    assert result["already_marked"] == 1
    assert result["results"][0]["status"] == "ALREADY_MARKED"
    assert result["results"][0]["marked_by_name"] == setup["president"].name
    assert len((await db_session.exec(select(SpecialCheck).where(
        SpecialCheck.activity_id == activity.id
    ))).all()) == 1


@pytest.mark.asyncio
async def test_president_bulk_mark_deduplicates_and_keeps_volunteer_marks(
    client, setup, open_window, db_session
):
    """Duplicate input is processed once; volunteer marks stay visible."""
    activity = setup["activity"]
    participant = await _student_for_user(db_session, setup["participant"])
    participant2 = setup["participant2_student"]

    manual = await client.post(
        f"/api/activities/{activity.id}/special-checks/mark-manual",
        headers=auth(setup["volunteer"]),
        json={"student_number": participant.student_id},
    )
    assert manual.status_code == 200, manual.text

    resp = await client.post(
        f"/api/activities/{activity.id}/special-checks/bulk-mark",
        headers=auth(setup["president"]),
        json={
            "student_numbers": [
                participant.student_id,
                participant.student_id,
                participant2.student_id,
                f"  {participant2.student_id}  ",
            ]
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 2  # whitespace-normalised duplicates collapsed
    assert body["marked"] == 1
    assert body["already_marked"] == 1
    assert body["results"][0]["status"] == "ALREADY_MARKED"
    assert body["results"][0]["marked_by_name"] == setup["volunteer"].name
    assert body["results"][1]["status"] == "MARKED"

    checks = (await db_session.exec(select(SpecialCheck).where(
        SpecialCheck.activity_id == activity.id
    ))).all()
    assert len(checks) == 2
    original = next(c for c in checks if c.student_id == participant.id)
    assert original.window_id is not None  # volunteer mark keeps its window


@pytest.mark.asyncio
async def test_non_president_cannot_bulk_mark(client, setup, db_session):
    activity = setup["activity"]
    participant = await _student_for_user(db_session, setup["participant"])
    for user in (setup["volunteer"], setup["participant"]):
        resp = await client.post(
            f"/api/activities/{activity.id}/special-checks/bulk-mark",
            headers=auth(user),
            json={"student_numbers": [participant.student_id]},
        )
        assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_president_bulk_mark_rejects_blank_ids(client, setup):
    resp = await client.post(
        f"/api/activities/{setup['activity'].id}/special-checks/bulk-mark",
        headers=auth(setup["president"]),
        json={"student_numbers": ["   "]},
    )
    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_bulk_mark_then_window_status_counts_windowless_marks(
    client, setup, db_session
):
    """With no window ever created, status must agree with bulk result and marks list."""
    activity = setup["activity"]
    url = f"/api/activities/{activity.id}/special-checks/window"
    headers = auth(setup["president"])

    before = await client.get(url, headers=headers)
    assert before.status_code == 200, before.text
    assert before.json()["id"] == 0  # synthetic "never opened" sentinel
    assert before.json()["total_marked"] == 0

    participant = await _student_for_user(db_session, setup["participant"])
    bulk = await client.post(
        f"/api/activities/{activity.id}/special-checks/bulk-mark",
        headers=headers,
        json={
            "student_numbers": [
                participant.student_id,
                setup["participant2_student"].student_id,
            ]
        },
    )
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["marked"] == 2

    status = await client.get(url, headers=headers)
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["id"] == 0  # sentinel preserved for the frontend
    assert body["is_open"] is False
    assert body["total_marked"] == 2

    listing = await client.get(
        f"/api/activities/{activity.id}/special-checks", headers=headers
    )
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == body["total_marked"]
    assert listing.json()["window_open"] is False
