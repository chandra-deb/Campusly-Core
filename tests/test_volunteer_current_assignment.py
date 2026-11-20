"""
Tests for current volunteer assignment discovery.

Covers the pure eligibility/ranking rules in
``volunteer_service._select_current_assignment`` (including naive/aware
timestamps and cutoff boundaries) plus HTTP-level checks of
``GET /api/me/volunteer/current`` and the related shift APIs.
"""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.models import (
    Activity,
    ActivitySession,
    AttendanceWindow,
    SessionVolunteer,
    SpecialCheckWindow,
)
from app.models.enums import (
    ActivityStatus,
    ActivityType,
    AttendanceMode,
    SessionStatus,
)
from app.services.volunteer_service import (
    VolunteerService,
    _AssignmentCandidate,
    _select_current_assignment,
)


NOW = datetime(2026, 11, 17, 10, 30, tzinfo=timezone.utc)
_UNSET = object()


# ---------------------------------------------------------------------------
# Helpers for the pure selection rules
# ---------------------------------------------------------------------------

def _window(
    window_id: int,
    opens: datetime,
    closes: datetime,
    *,
    active: bool = True,
    mode: AttendanceMode = AttendanceMode.VOLUNTEER,
) -> AttendanceWindow:
    return AttendanceWindow(
        id=window_id,
        session_id=window_id,
        window_number=window_id,
        qr_token=f"qr-{window_id}-{uuid4().hex[:8]}",
        opens_at=opens,
        closes_at=closes,
        is_active=active,
        attendance_mode=mode,
    )


def _candidate(
    *,
    session_id: int = 1,
    activity_id: int = 789,
    session_number: int = 1,
    activity_status: ActivityStatus = ActivityStatus.ACTIVE,
    session_status: SessionStatus = SessionStatus.SCHEDULED,
    activity_end=_UNSET,
    session_start=_UNSET,
    windows: list[AttendanceWindow] | None = None,
    special_check_open: bool = False,
) -> _AssignmentCandidate:
    return _AssignmentCandidate(
        activity_id=activity_id,
        activity_title="Annual Hackathon",
        org_name="Green Club",
        session_id=session_id,
        session_number=session_number,
        activity_end_date=(
            NOW + timedelta(hours=2) if activity_end is _UNSET else activity_end
        ),
        activity_status=activity_status,
        session_status=session_status,
        session_start_time=(
            NOW - timedelta(minutes=30) if session_start is _UNSET else session_start
        ),
        attendance_windows=windows or [],
        special_check_window_open=special_check_open,
    )


def _ready_window(window_id: int = 1) -> AttendanceWindow:
    return _window(
        window_id,
        NOW - timedelta(minutes=5),
        NOW + timedelta(minutes=5),
    )


# ---------------------------------------------------------------------------
# Pure eligibility + ranking rules
# ---------------------------------------------------------------------------

class TestSelectionEligibility:
    def test_no_assignments(self):
        assert _select_current_assignment([], NOW) is None

    @pytest.mark.parametrize(
        "status",
        [ActivityStatus.DRAFT, ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED],
    )
    def test_excluded_activity_statuses(self, status):
        assert _select_current_assignment([_candidate(activity_status=status)], NOW) is None

    @pytest.mark.parametrize(
        "status",
        [ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE, ActivityStatus.COMPLETED],
    )
    def test_allowed_activity_statuses(self, status):
        assert _select_current_assignment([_candidate(activity_status=status)], NOW) is not None

    def test_cancelled_session_excluded(self):
        candidate = _candidate(session_status=SessionStatus.CANCELLED)
        assert _select_current_assignment([candidate], NOW) is None

    def test_missing_activity_end_excluded(self):
        assert _select_current_assignment([_candidate(activity_end=None)], NOW) is None


class TestAvailabilityComposition:
    def test_special_check_without_any_attendance_window(self):
        result = _select_current_assignment(
            [_candidate(windows=[], special_check_open=True)], NOW
        )
        assert result is not None
        assert result.attendance_status == "none"
        assert result.attendance_window is None
        assert result.candidate.special_check_window_open is True

    def test_open_attendance_without_special_check(self):
        window = _ready_window()
        result = _select_current_assignment([_candidate(windows=[window])], NOW)
        assert result is not None
        assert result.attendance_status == "ready"
        assert result.attendance_window is window
        assert result.candidate.special_check_window_open is False

    def test_both_windows_open_for_same_session(self):
        window = _ready_window()
        result = _select_current_assignment(
            [_candidate(windows=[window], special_check_open=True)], NOW
        )
        assert result is not None
        assert result.attendance_status == "ready"
        assert result.attendance_window is window
        assert result.candidate.special_check_window_open is True

    def test_inactive_and_static_windows_do_not_count(self):
        inactive = _ready_window(1)
        inactive.is_active = False
        static = _ready_window(2)
        static.attendance_mode = AttendanceMode.STATIC_QR
        result = _select_current_assignment(
            [_candidate(windows=[inactive, static], special_check_open=True)], NOW
        )
        assert result is not None
        assert result.attendance_status == "none"

    def test_ready_window_earliest_open_then_lowest_id(self):
        later = _window(9, NOW - timedelta(minutes=2), NOW + timedelta(minutes=10))
        earlier = _window(4, NOW - timedelta(minutes=8), NOW + timedelta(minutes=10))
        tied_low_id = _window(2, NOW - timedelta(minutes=8), NOW + timedelta(minutes=10))
        result = _select_current_assignment(
            [_candidate(windows=[later, earlier, tied_low_id])], NOW
        )
        assert result is not None
        assert result.attendance_window.id == 2

    def test_upcoming_window_uses_earliest_open(self):
        later = _window(1, NOW + timedelta(hours=2), NOW + timedelta(hours=3))
        earlier = _window(2, NOW + timedelta(minutes=10), NOW + timedelta(minutes=20))
        result = _select_current_assignment([_candidate(windows=[later, earlier])], NOW)
        assert result is not None
        assert result.attendance_status == "upcoming"
        assert result.attendance_window.id == 2

    def test_all_closed_windows_are_none(self):
        closed = _window(1, NOW - timedelta(hours=2), NOW - timedelta(hours=1))
        result = _select_current_assignment(
            [_candidate(windows=[closed], special_check_open=True)], NOW
        )
        assert result is not None
        assert result.attendance_status == "none"
        assert result.attendance_window is None


class TestSelectionRanking:
    def test_open_window_group_beats_nearer_upcoming_session(self):
        open_upcoming = _candidate(
            session_id=10,
            session_start=NOW + timedelta(hours=3),
            windows=[_ready_window()],
        )
        near_upcoming = _candidate(
            session_id=11, session_start=NOW + timedelta(minutes=5)
        )
        result = _select_current_assignment([near_upcoming, open_upcoming], NOW)
        assert result is not None
        assert result.candidate.session_id == 10

    def test_open_special_check_beats_nearer_upcoming_session(self):
        special = _candidate(
            session_id=10,
            session_start=NOW + timedelta(hours=3),
            special_check_open=True,
        )
        near = _candidate(session_id=11, session_start=NOW + timedelta(minutes=5))
        result = _select_current_assignment([near, special], NOW)
        assert result is not None
        assert result.candidate.session_id == 10

    def test_ready_attendance_preferred_within_group_one(self):
        only_special = _candidate(session_id=10, special_check_open=True)
        both = _candidate(
            session_id=11, special_check_open=True, windows=[_ready_window()]
        )
        result = _select_current_assignment([only_special, both], NOW)
        assert result is not None
        assert result.candidate.session_id == 11

    def test_group_one_prefers_started_then_most_recent(self):
        older = _candidate(
            session_id=10,
            session_start=NOW - timedelta(hours=3),
            windows=[_ready_window()],
            special_check_open=True,
        )
        newer = _candidate(
            session_id=11,
            session_start=NOW - timedelta(minutes=10),
            windows=[_ready_window()],
            special_check_open=True,
        )
        result = _select_current_assignment([older, newer], NOW)
        assert result is not None
        assert result.candidate.session_id == 11

    def test_group_one_upcoming_uses_earliest_start(self):
        later = _candidate(
            session_id=10,
            session_start=NOW + timedelta(hours=3),
            windows=[_ready_window()],
            special_check_open=True,
        )
        earlier = _candidate(
            session_id=11,
            session_start=NOW + timedelta(minutes=10),
            windows=[_ready_window()],
            special_check_open=True,
        )
        result = _select_current_assignment([later, earlier], NOW)
        assert result is not None
        assert result.candidate.session_id == 11

    def test_group_two_uses_nearest_upcoming_start(self):
        later = _candidate(session_id=10, session_start=NOW + timedelta(hours=3))
        earlier = _candidate(session_id=11, session_start=NOW + timedelta(minutes=10))
        result = _select_current_assignment([later, earlier], NOW)
        assert result is not None
        assert result.candidate.session_id == 11

    def test_group_three_uses_most_recent_start(self):
        older = _candidate(session_id=10, session_start=NOW - timedelta(hours=3))
        newer = _candidate(session_id=11, session_start=NOW - timedelta(minutes=10))
        result = _select_current_assignment([older, newer], NOW)
        assert result is not None
        assert result.candidate.session_id == 11

    def test_ties_break_by_session_id_ascending(self):
        higher = _candidate(session_id=20, session_start=NOW - timedelta(hours=1))
        lower = _candidate(session_id=5, session_start=NOW - timedelta(hours=1))
        result = _select_current_assignment([higher, lower], NOW)
        assert result is not None
        assert result.candidate.session_id == 5


class TestSelectionCutoff:
    @pytest.mark.parametrize(
        ("offset", "eligible"),
        [
            (timedelta(hours=1, seconds=-1), True),
            (timedelta(hours=1), True),   # inclusive boundary
            (timedelta(hours=1, seconds=1), False),
        ],
    )
    def test_activity_end_plus_one_hour_cutoff(self, offset, eligible):
        activity_end = NOW + timedelta(minutes=30)
        now = activity_end + offset
        result = _select_current_assignment(
            [_candidate(activity_end=activity_end)], now
        )
        assert (result is not None) is eligible

    def test_cutoff_with_multi_session_activity_and_open_special_check(self):
        activity_end = NOW + timedelta(minutes=30)
        now = activity_end + timedelta(hours=1)  # exactly at the boundary
        result = _select_current_assignment(
            [
                _candidate(
                    session_id=1,
                    activity_id=1,
                    activity_end=activity_end,
                    session_start=NOW - timedelta(hours=2),
                    special_check_open=True,
                ),
                _candidate(
                    session_id=2,
                    activity_id=1,
                    activity_end=activity_end,
                    session_start=NOW - timedelta(hours=1),
                    special_check_open=True,
                ),
            ],
            now,
        )
        assert result is not None
        assert result.candidate.session_id == 2  # most recent started session

    def test_naive_activity_end_and_window_times_are_normalized(self):
        naive_end = (NOW + timedelta(minutes=30)).replace(tzinfo=None)
        naive_open = (NOW - timedelta(minutes=5)).replace(tzinfo=None)
        naive_close = (NOW + timedelta(minutes=5)).replace(tzinfo=None)
        result = _select_current_assignment(
            [
                _candidate(
                    activity_end=naive_end,
                    windows=[_window(1, naive_open, naive_close)],
                )
            ],
            NOW,
        )
        assert result is not None
        assert result.attendance_status == "ready"


@pytest.mark.parametrize("source_timezone", [None, timezone(timedelta(hours=8))])
async def test_current_assignment_serializes_window_times_with_timezone(source_timezone):
    now = datetime.now(timezone.utc)
    opens = now - timedelta(minutes=10)
    closes = now + timedelta(minutes=10)
    if source_timezone is None:
        stored_opens = opens.replace(tzinfo=None)
        stored_closes = closes.replace(tzinfo=None)
    else:
        stored_opens = opens.astimezone(source_timezone)
        stored_closes = closes.astimezone(source_timezone)

    activity = SimpleNamespace(
        id=789, title="Annual Hackathon", organization=SimpleNamespace(name="Green Club"),
        end_date=now + timedelta(hours=2), status=ActivityStatus.ACTIVE,
    )
    activity_session = SimpleNamespace(
        id=12, activity_id=789, activity=activity, session_number=1,
        status=SessionStatus.ACTIVE, start_time=now - timedelta(hours=1),
        attendance_windows=[_window(1, stored_opens, stored_closes)],
    )
    volunteer = SimpleNamespace(session=activity_session)
    db = SimpleNamespace(exec=AsyncMock(side_effect=[
        SimpleNamespace(all=lambda: [volunteer]),
        SimpleNamespace(all=lambda: []),
    ]))

    response = await VolunteerService.get_current_assignment(db, student_id=1)
    payload = json.loads(response.model_dump_json())
    assert payload["assignment"]["attendance"]["status"] == "ready"
    window = payload["assignment"]["attendance"]["window"]
    for field, expected in (("starts_at", opens), ("ends_at", closes)):
        parsed = datetime.fromisoformat(window[field].replace("Z", "+00:00"))
        assert parsed.tzinfo is not None
        assert parsed == expected


# ---------------------------------------------------------------------------
# HTTP-level behaviour
# ---------------------------------------------------------------------------

async def _add_db_assignment(
    db_session,
    *,
    student_id: int,
    org_id: int,
    created_by: str,
    activity_id: int | None = None,
    activity_status: ActivityStatus = ActivityStatus.ACTIVE,
    session_status: SessionStatus = SessionStatus.SCHEDULED,
    session_start: datetime | None = None,
    activity_end: datetime | None = None,
    windows: tuple[tuple[datetime, datetime, AttendanceMode], ...] = (),
    special_check_open: bool = False,
    is_active: bool = True,
    on_shift: bool = False,
    session_number: int = 1,
):
    """Persist one assignment (and its optional windows/window) for HTTP tests."""
    now = datetime.now(timezone.utc)
    start = session_start or now - timedelta(minutes=30)
    end = activity_end or now + timedelta(hours=2)

    if activity_id is None:
        activity = Activity(
            org_id=org_id,
            created_by=created_by,
            title="Annual Hackathon",
            type=ActivityType.GENERAL,
            status=activity_status,
            start_date=start,
            end_date=end,
        )
        db_session.add(activity)
        await db_session.flush()
        activity_id = activity.id
    else:
        activity = await db_session.get(Activity, activity_id)
        assert activity is not None

    session = ActivitySession(
        activity_id=activity_id,
        session_number=session_number,
        session_date=start.date(),
        start_time=start,
        end_time=end,
        status=session_status,
    )
    db_session.add(session)
    await db_session.flush()

    for index, (opens, closes, mode) in enumerate(windows, start=1):
        db_session.add(
            AttendanceWindow(
                session_id=session.id,
                window_number=index,
                qr_token=f"qr-{uuid4().hex}",
                opens_at=opens,
                closes_at=closes,
                is_active=True,
                attendance_mode=mode,
            )
        )

    if special_check_open:
        db_session.add(
            SpecialCheckWindow(activity_id=activity_id, is_open=True, opened_at=now)
        )

    volunteer = SessionVolunteer(
        session_id=session.id,
        student_id=student_id,
        is_active=is_active,
        secret_key="test-secret" if on_shift else None,
        shift_started_at=now if on_shift else None,
    )
    db_session.add(volunteer)
    await db_session.flush()
    return activity, session, volunteer


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class TestCurrentAssignmentEndpoint:
    async def test_no_assignments_returns_null_with_server_time(
        self, client, student_token
    ):
        response = await client.get(
            "/api/me/volunteer/current", headers=_auth(student_token)
        )
        assert response.status_code == 200
        body = response.json()
        assert body["assignment"] is None
        assert body["server_time"]

    async def test_special_check_discoverable_without_attendance_window(
        self, client, db_session, student_profile, test_organization, admin_user,
        student_token,
    ):
        activity, session, _ = await _add_db_assignment(
            db_session,
            student_id=student_profile.id,
            org_id=test_organization.id,
            created_by=admin_user.id,
            special_check_open=True,
        )

        response = await client.get(
            "/api/me/volunteer/current", headers=_auth(student_token)
        )
        assert response.status_code == 200
        assignment = response.json()["assignment"]
        assert assignment is not None
        assert assignment["activity_id"] == activity.id
        assert assignment["session_id"] == session.id
        assert assignment["attendance"]["status"] == "none"
        assert assignment["attendance"]["window"] is None
        assert assignment["special_check"]["window_open"] is True
        assert "secret_key" not in assignment

    async def test_both_options_share_selected_activity_and_session(
        self, client, db_session, student_profile, test_organization, admin_user,
        student_token,
    ):
        now = datetime.now(timezone.utc)
        activity, session, _ = await _add_db_assignment(
            db_session,
            student_id=student_profile.id,
            org_id=test_organization.id,
            created_by=admin_user.id,
            windows=(
                (
                    now - timedelta(minutes=5),
                    now + timedelta(minutes=5),
                    AttendanceMode.VOLUNTEER,
                ),
            ),
            special_check_open=True,
        )

        response = await client.get(
            "/api/me/volunteer/current", headers=_auth(student_token)
        )
        assert response.status_code == 200
        assignment = response.json()["assignment"]
        assert assignment["activity_id"] == activity.id
        assert assignment["session_id"] == session.id
        assert assignment["attendance"]["status"] == "ready"
        assert assignment["attendance"]["window"] is not None
        assert assignment["special_check"]["window_open"] is True

    async def test_inactive_assignment_is_not_returned(
        self, client, db_session, student_profile, test_organization, admin_user,
        student_token,
    ):
        await _add_db_assignment(
            db_session,
            student_id=student_profile.id,
            org_id=test_organization.id,
            created_by=admin_user.id,
            is_active=False,
            special_check_open=True,
        )

        response = await client.get(
            "/api/me/volunteer/current", headers=_auth(student_token)
        )
        assert response.status_code == 200
        assert response.json()["assignment"] is None

    async def test_start_shift_succeeds_with_empty_attendance_windows(
        self, client, db_session, student_profile, test_organization, admin_user,
        student_token,
    ):
        _, session, _ = await _add_db_assignment(
            db_session,
            student_id=student_profile.id,
            org_id=test_organization.id,
            created_by=admin_user.id,
        )

        response = await client.get(
            f"/api/sessions/{session.id}/volunteer/start",
            headers=_auth(student_token),
        )
        assert response.status_code == 200
        assert response.json()["active_windows"] == []

    async def test_ending_one_session_keeps_other_shift_and_authorization(
        self, client, db_session, student_profile, test_organization, admin_user,
        student_token,
    ):
        activity, first, _ = await _add_db_assignment(
            db_session,
            student_id=student_profile.id,
            org_id=test_organization.id,
            created_by=admin_user.id,
            session_number=1,
            special_check_open=True,
        )
        # Both assignments belong to the same activity, mirroring a volunteer
        # who covers two sessions of one event.
        _, second, second_assignment = await _add_db_assignment(
            db_session,
            student_id=student_profile.id,
            org_id=test_organization.id,
            created_by=admin_user.id,
            activity_id=activity.id,
            session_number=2,
        )
        for session in (first, second):
            started = await client.get(
                f"/api/sessions/{session.id}/volunteer/start",
                headers=_auth(student_token),
            )
            assert started.status_code == 200

        ended = await client.post(
            f"/api/sessions/{first.id}/volunteer/end",
            headers=_auth(student_token),
        )
        assert ended.status_code == 200

        remaining = await db_session.get(SessionVolunteer, second_assignment.id)
        assert remaining is not None
        assert remaining.is_on_shift is True

        # Activity-wide Special Check authorization still succeeds via the
        # other on-shift session.
        status = await client.get(
            f"/api/activities/{activity.id}/special-checks/volunteer/status",
            headers=_auth(student_token),
        )
        assert status.status_code == 200
        assert status.json()["is_on_shift"] is True
