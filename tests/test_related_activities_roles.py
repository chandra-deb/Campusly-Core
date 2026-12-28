"""Comprehensive verification suite for ADR 0030 — Related Activities & Multi-Role Participation.

Covers:
- Real PostgreSQL invariants & triggers (depth, org, unique role_label, single WALK_IN,
  no child sessions, status ordering, matched_activity_id eligibility, deferred attendance
  removal guard, and cross-table single active role exclusivity).
- Role lifecycle endpoints (create, retroactive link, unlink, list roles, set session roles)
  and all 8 retroactive-link guardrails + §10 Frozen JSON Wire Contract conformance.
- Role switching, manual organizer cancellation (`403 CANCELLED_FROM_EVENT`), org blocks,
  and `for-student` `other_active_role`.
- Per-session eligibility, mixed Registered + Walk-In unified attendance (rotating QR &
  manual mark), legacy static-QR rejection (`400 VOLUNTEER_VERIFICATION_REQUIRED`),
  volunteer search/scans/summary, `_is_session_complete` across progress/stats/histories/
  eligibility/writing, and `role_breakdown[]`.
- Schedule propagation, job sync, Redis cluster cache sync, visibility/draft-leak prevention,
  Host status cascades, and all AI callers audited in §4.2.
"""
from __future__ import annotations

import io
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import UploadFile
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlmodel import select

from app.core.config import settings
from app.core.security import create_access_token
from app.exceptions import ConflictError, ValidationError
from app.models import (
    Activity,
    ActivityRegistration,
    ActivitySession,
    ActivitySessionRole,
    AttendanceCheck,
    AttendanceWindow,
    BlockBatch,
    RegistrationWaitlist,
    SessionVolunteer,
    StudentBlock,
    User,
    VolunteerScanLog,
)
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    ActivityType,
    AttendanceMode,
    RegistrationMode,
    RegistrationSource,
    RegistrationStatus,
    UserRegistrationState,
    UserType,
    WaitlistStatus,
)
from app.models.team_registration import ActivityTeam, ActivityTeamMembership
from app.schemas.ai_tools_v2 import (
    AddSessionAction,
    SessionSpec,
    ValidateProposalInput,
)
from app.schemas.team_registration import TeamCreate, TeamScheduleCorrection
from app.services import activity_service, attendance_service, volunteer_service
from app.services.activity_service import ActivityService
from app.services.ai_assistant_service import load_linked_activities
from app.services.ai_tools_service import build_public_activity
from app.services.ai_tools_v2_service import AIToolsV2Service
from app.services.eligibility_service import EligibilityService
from app.services.personal_assistant_executor import validate_proposal_in_readonly_tx
from app.services.registration_service import RegistrationService
from app.services.team_activity_commands import TeamActivityCommandService
from app.services.team_registration_service import TeamRegistrationService
from app.services.writing.attendance import (
    list_eligible_activities as writing_list_eligible_activities,
    validate_eligible_activities as writing_validate_eligible_activities,
)
from app.utils.volunteer_token import generate_current_token, generate_secret_key
from tests.factories import (
    assign_president,
    create_organization,
    create_registration,
    create_student,
)


def _pg_constraint_name(exc: DBAPIError) -> str:
    orig = getattr(exc, "orig", None)
    for obj in (orig, getattr(orig, "__cause__", None), getattr(orig, "diag", None)):
        name = getattr(obj, "constraint_name", None)
        if name:
            return str(name)
    return ""


def auth(student):
    token = create_access_token({"sub": student.user_id, "student_id": student.id})
    return {"Authorization": f"Bearer {token}"}


def freeze_attendance_time(monkeypatch, when: datetime) -> None:
    class FrozenClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return when.astimezone(tz) if tz else when.replace(tzinfo=None)

    monkeypatch.setattr(attendance_service, "datetime", FrozenClock)
    monkeypatch.setattr(volunteer_service, "datetime", FrozenClock)


async def _seed_host_with_two_sessions(
    client,
    db_session,
    org,
    president,
    *,
    registration_mode: str = "INDIVIDUAL",
    entry_mode: str = "REGISTERED",
    max_participants: int | None = 30,
    max_teams: int | None = None,
    team_size_min: int | None = None,
    team_size_max: int | None = None,
    base_time: datetime | None = None,
):
    now = base_time or datetime.now(timezone.utc).replace(microsecond=0)
    s1_start = now + timedelta(days=5)
    s2_start = now + timedelta(days=6)
    payload = {
        "org_id": org.id,
        "title": "Annual Hackathon 2026",
        "description": "48-hour campus buildathon",
        "category": "Technology",
        "type": "GENERAL",
        "entry_mode": entry_mode,
        "registration_mode": registration_mode,
    }
    if entry_mode == "REGISTERED":
        payload["registration_open"] = (now - timedelta(days=1)).isoformat()
        payload["registration_close"] = (now + timedelta(days=3)).isoformat()
        if registration_mode == "TEAM":
            payload["team_size_min"] = team_size_min or 2
            payload["team_size_max"] = team_size_max or 4
            payload["max_teams"] = max_teams or 5
            payload["has_waitlist"] = True
            payload["max_waitlisted_teams"] = 2
        else:
            payload["max_participants"] = max_participants
            payload["has_waitlist"] = True
            payload["waitlist_max"] = 5

    r_create = await client.post("/api/activities", headers=auth(president), json=payload)
    assert r_create.status_code == 201, r_create.text
    host_id = r_create.json()["id"]

    r_s1 = await client.post(
        f"/api/activities/{host_id}/sessions",
        headers=auth(president),
        json={
            "session_date": s1_start.date().isoformat(),
            "start_time": s1_start.isoformat(),
            "end_time": (s1_start + timedelta(hours=2)).isoformat(),
            "location": "Main Hall",
        },
    )
    assert r_s1.status_code == 201, r_s1.text
    s1_id = r_s1.json()["id"]

    r_s2 = await client.post(
        f"/api/activities/{host_id}/sessions",
        headers=auth(president),
        json={
            "session_date": s2_start.date().isoformat(),
            "start_time": s2_start.isoformat(),
            "end_time": (s2_start + timedelta(hours=3)).isoformat(),
            "location": "Auditorium",
        },
    )
    assert r_s2.status_code == 201, r_s2.text
    s2_id = r_s2.json()["id"]
    return host_id, s1_id, s2_id, s1_start, s2_start


# =============================================================================
# 1. PostgreSQL Invariants & Triggers (Real DB)
# =============================================================================


async def test_pg_invariants_depth_org_labels_walkin_sessions_status_and_attendance(
    db_session, test_organization
):
    org_id = test_organization.id
    president = await create_student(db_session)
    other_org = await create_organization(db_session, name="Other Org", created_by=president.user_id)
    student = await create_student(db_session)
    now = datetime.now(timezone.utc)

    host = Activity(
        org_id=test_organization.id,
        created_by=president.user_id,
        title="PG Invariants Host",
        type=ActivityType.GENERAL,
        status=ActivityStatus.PUBLISHED,
        role_label="Participant",
        start_date=now + timedelta(days=5),
        end_date=now + timedelta(days=6),
    )
    db_session.add(host)
    await db_session.flush()

    s1 = ActivitySession(
        activity_id=host.id,
        session_number=1,
        session_date=(now + timedelta(days=5)).date(),
        start_time=now + timedelta(days=5),
        end_time=now + timedelta(days=5, hours=2),
        applies_to_all_roles=False,
    )
    s2 = ActivitySession(
        activity_id=host.id,
        session_number=2,
        session_date=(now + timedelta(days=6)).date(),
        start_time=now + timedelta(days=6),
        end_time=now + timedelta(days=6, hours=2),
        applies_to_all_roles=True,
    )
    db_session.add(s1)
    db_session.add(s2)
    await db_session.flush()
    db_session.add(ActivitySessionRole(session_id=s1.id, activity_id=host.id))

    child = Activity(
        org_id=test_organization.id,
        created_by=president.user_id,
        parent_activity_id=host.id,
        role_label="Audience",
        title="PG Invariants Host",
        type=ActivityType.GENERAL,
        entry_mode=ActivityEntryMode.WALK_IN,
        status=ActivityStatus.PUBLISHED,
        start_date=s2.start_time,
        end_date=s2.end_time,
    )
    db_session.add(child)
    await db_session.commit()

    # 1a. Depth > 1: child of child rejected
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            db_session.add(
                Activity(
                    org_id=test_organization.id,
                    created_by=president.user_id,
                    parent_activity_id=child.id,
                    role_label="Grandchild",
                    title="Grandchild",
                    type=ActivityType.GENERAL,
                    status=ActivityStatus.DRAFT,
                )
            )
            await db_session.flush()
            await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert _pg_constraint_name(exc_info.value) == "ck_cluster_max_depth"

    # 1b. Depth > 1: parent becoming child rejected
    another_root = Activity(
        org_id=test_organization.id,
        created_by=president.user_id,
        title="Another Root",
        type=ActivityType.GENERAL,
        status=ActivityStatus.PUBLISHED,
    )
    db_session.add(another_root)
    await db_session.commit()
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            await db_session.exec(
                text("UPDATE activities SET parent_activity_id = :p, role_label = 'Sub' WHERE id = :id"),
                params={"p": another_root.id, "id": host.id},
            )
            await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert _pg_constraint_name(exc_info.value) == "ck_cluster_max_depth"

    # 1c. Cross-org child rejected
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            db_session.add(
                Activity(
                    org_id=other_org.id,
                    created_by=president.user_id,
                    parent_activity_id=host.id,
                    role_label="CrossOrg",
                    title="CrossOrg",
                    type=ActivityType.GENERAL,
                    status=ActivityStatus.DRAFT,
                )
            )
            await db_session.flush()
            await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert _pg_constraint_name(exc_info.value) == "ck_cluster_same_org"

    # 1d. Duplicate role_label (case-insensitive & colliding with Host default "Participant")
    for dup_label in ("audience", "PARTICIPANT"):
        with pytest.raises(DBAPIError) as exc_info:
            async with db_session.begin_nested():
                db_session.add(
                    Activity(
                        org_id=test_organization.id,
                        created_by=president.user_id,
                        parent_activity_id=host.id,
                        role_label=dup_label,
                        title="Dup Label",
                        type=ActivityType.GENERAL,
                        status=ActivityStatus.DRAFT,
                    )
                )
                await db_session.flush()
                await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
        assert _pg_constraint_name(exc_info.value) == "ck_cluster_unique_role_label"

    # 1e. Second WALK_IN in cluster rejected
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            db_session.add(
                Activity(
                    org_id=test_organization.id,
                    created_by=president.user_id,
                    parent_activity_id=host.id,
                    role_label="Second Walk-In",
                    title="Second Walk-In",
                    type=ActivityType.GENERAL,
                    entry_mode=ActivityEntryMode.WALK_IN,
                    status=ActivityStatus.DRAFT,
                )
            )
            await db_session.flush()
            await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert _pg_constraint_name(exc_info.value) == "ck_cluster_single_walk_in"

    # 1f. Child session insert rejected
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            db_session.add(
                ActivitySession(
                    activity_id=child.id,
                    session_number=1,
                    session_date=now.date(),
                    start_time=now + timedelta(days=7),
                    end_time=now + timedelta(days=7, hours=1),
                )
            )
            await db_session.flush()
    assert _pg_constraint_name(exc_info.value) == "ck_child_no_sessions"

    # 1g. Status ordering: child ahead of Host rejected
    draft_host = Activity(
        org_id=test_organization.id,
        created_by=president.user_id,
        title="Draft Host",
        type=ActivityType.GENERAL,
        status=ActivityStatus.DRAFT,
        role_label="Participant",
    )
    db_session.add(draft_host)
    await db_session.commit()
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            db_session.add(
                Activity(
                    org_id=test_organization.id,
                    created_by=president.user_id,
                    parent_activity_id=draft_host.id,
                    role_label="Early Child",
                    title="Early Child",
                    type=ActivityType.GENERAL,
                    status=ActivityStatus.PUBLISHED,
                )
            )
            await db_session.flush()
            await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert _pg_constraint_name(exc_info.value) == "ck_cluster_status_order"

    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            await db_session.exec(
                text("UPDATE activities SET status = 'ACTIVE' WHERE id = :id"),
                params={"id": child.id},
            )
            await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert _pg_constraint_name(exc_info.value) == "ck_cluster_status_order"

    # 1h. matched_activity_id trigger + deferred attendance removal guard
    w1 = AttendanceWindow(
        session_id=s1.id,
        window_number=1,
        qr_token=f"tok-{uuid4().hex}",
        opens_at=now - timedelta(minutes=5),
        closes_at=now + timedelta(minutes=20),
        attendance_mode=AttendanceMode.VOLUNTEER,
    )
    w2 = AttendanceWindow(
        session_id=s2.id,
        window_number=1,
        qr_token=f"tok-{uuid4().hex}",
        opens_at=now - timedelta(minutes=5),
        closes_at=now + timedelta(minutes=20),
        attendance_mode=AttendanceMode.VOLUNTEER,
    )
    db_session.add(w1)
    db_session.add(w2)
    await db_session.commit()

    # Invalid: child is NOT eligible for s1
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            db_session.add(
                AttendanceCheck(
                    window_id=w1.id,
                    student_id=student.id,
                    matched_activity_id=child.id,
                    is_valid=True,
                )
            )
            await db_session.flush()
    assert _pg_constraint_name(exc_info.value) == "ck_attendance_check_matched_activity"

    # Invalid: unrelated activity (another_root)
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            db_session.add(
                AttendanceCheck(
                    window_id=w2.id,
                    student_id=student.id,
                    matched_activity_id=another_root.id,
                    is_valid=True,
                )
            )
            await db_session.flush()
    assert _pg_constraint_name(exc_info.value) == "ck_attendance_check_matched_activity"

    # Valid invalid-marked check on s2 for child still blocks removing child's eligibility!
    db_session.add(
        AttendanceCheck(
            window_id=w2.id,
            student_id=student.id,
            matched_activity_id=child.id,
            is_valid=False,
        )
    )
    await db_session.commit()

    # Removing child's eligibility from s2 must be blocked by deferred trigger on commit / IMMEDIATE
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            await db_session.exec(
                text("UPDATE activity_sessions SET applies_to_all_roles = FALSE WHERE id = :sid"),
                params={"sid": s2.id},
            )
            await db_session.exec(
                text(
                    "INSERT INTO activity_session_roles (session_id, activity_id) VALUES (:sid, :hid)"
                ),
                params={"sid": s2.id, "hid": host.id},
            )
            await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert _pg_constraint_name(exc_info.value) == "ck_session_role_has_attendance"

    # 1i. Single active role DB trigger across registrations, waitlist, and teams
    team_child = Activity(
        org_id=test_organization.id,
        created_by=president.user_id,
        parent_activity_id=host.id,
        role_label="Team Competitor",
        title="PG Invariants Host",
        type=ActivityType.GENERAL,
        registration_mode=RegistrationMode.TEAM,
        team_size_min=2,
        team_size_max=4,
        max_teams=5,
        team_grace_seconds=1800,
        status=ActivityStatus.PUBLISHED,
        start_date=s1.start_time,
        end_date=s2.end_time,
    )
    db_session.add(team_child)
    await db_session.commit()

    s_a = await create_student(db_session)
    s_b = await create_student(db_session)
    await create_registration(db_session, student=s_a, activity=host, status=RegistrationStatus.REGISTERED)
    await db_session.commit()

    # Registration vs Registration in sibling
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            db_session.add(
                ActivityRegistration(
                    activity_id=child.id,
                    student_id=s_a.id,
                    status=RegistrationStatus.REGISTERED,
                )
            )
            await db_session.flush()
            await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert _pg_constraint_name(exc_info.value) == "ck_cluster_single_active_role"

    # Registration vs Waitlist in sibling
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            db_session.add(
                RegistrationWaitlist(
                    activity_id=child.id,
                    student_id=s_a.id,
                    status=WaitlistStatus.WAITING,
                )
            )
            await db_session.flush()
            await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert _pg_constraint_name(exc_info.value) == "ck_cluster_single_active_role"

    # Registration vs Team membership in sibling
    team = ActivityTeam(
        activity_id=team_child.id,
        name="Alpha",
        leader_student_id=s_b.id,
        status="CONFIRMED",
        confirmed_at=now,
    )
    db_session.add(team)
    await db_session.flush()
    db_session.add(
        ActivityTeamMembership(
            team_id=team.id,
            activity_id=team_child.id,
            student_id=s_b.id,
            role="LEADER",
        )
    )
    await db_session.commit()

    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            db_session.add(
                ActivityTeamMembership(
                    team_id=team.id,
                    activity_id=team_child.id,
                    student_id=s_a.id,
                    role="MEMBER",
                )
            )
            await db_session.flush()
            await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert _pg_constraint_name(exc_info.value) == "ck_cluster_single_active_role"

    # Waitlist in sibling vs existing Team membership (s_b is CONFIRMED in team_child)
    with pytest.raises(DBAPIError) as exc_info:
        async with db_session.begin_nested():
            db_session.add(
                RegistrationWaitlist(
                    activity_id=host.id,
                    student_id=s_b.id,
                    status=WaitlistStatus.WAITING,
                )
            )
            await db_session.flush()
            await db_session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert _pg_constraint_name(exc_info.value) == "ck_cluster_single_active_role"


# =============================================================================
# 2. Role Lifecycle: Create, Retroactive Link (8 Guardrails), Unlink, §10 Contract
# =============================================================================


async def test_role_lifecycle_create_link_unlink_and_guardrails(
    client, db_session, test_organization, fake_redis
):
    org_id = test_organization.id
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    other_org = await create_organization(db_session, name="Rival Club", created_by=president.user_id)
    await assign_president(db_session, student=president, organization=other_org)

    stu_host = await create_student(db_session, name="Host Reg")
    stu_child = await create_student(db_session, name="Child Reg")
    stu_redis = await create_student(db_session, name="Redis Overlap")

    host_id, s1_id, s2_id, s1_start, s2_start = await _seed_host_with_two_sessions(
        client, db_session, test_organization, president
    )
    # Publish Host first
    r_pub = await client.post(f"/api/activities/{host_id}/publish", headers=auth(president))
    assert r_pub.status_code == 200, r_pub.text

    # Path A: Create child role (Audience, WALK_IN, Session 2 only)
    r_role = await client.post(
        f"/api/activities/{host_id}/roles",
        headers=auth(president),
        json={
            "role_label": "Audience",
            "host_role_label": "Participant",
            "description": "Watch live demos",
            "entry_mode": "WALK_IN",
            "eligible_session_ids": [s2_id],
        },
    )
    assert r_role.status_code == 201, r_role.text
    child_data = r_role.json()
    child_id = child_data["id"]

    # Verify §10.1 & §10.2 frozen contract fields
    assert child_data["parent_activity_id"] == host_id
    assert child_data["role_label"] == "Audience"
    assert child_data["entry_mode"] == "WALK_IN"
    assert child_data["parent_summary"]["id"] == host_id
    assert child_data["parent_summary"]["org_id"] == test_organization.id
    assert child_data["parent_summary"]["org_name"] == test_organization.name
    assert [s["id"] for s in child_data["sessions"]] == [s2_id]
    assert child_data["sessions"][0]["applies_to_all_roles"] is True
    assert set(child_data["sessions"][0]["eligible_activity_ids"]) == {host_id, child_id}
    assert child_data["start_date"] is not None and child_data["end_date"] is not None

    # Child session mutations rejected with 400 CHILD_SESSIONS_MANAGED_ON_HOST
    r_bad_sess = await client.post(
        f"/api/activities/{child_id}/sessions",
        headers=auth(president),
        json={
            "session_date": s2_start.date().isoformat(),
            "start_time": s2_start.isoformat(),
            "end_time": (s2_start + timedelta(hours=1)).isoformat(),
        },
    )
    assert r_bad_sess.status_code == 400, r_bad_sess.text
    assert r_bad_sess.json()["details"]["error_code"] == "CHILD_SESSIONS_MANAGED_ON_HOST"

    # Stamp rule rejected on child
    r_stamp = await client.post(
        f"/api/activities/{child_id}/stamp-rules",
        headers=auth(president),
        json={"rule_type": "ALL_SESSIONS", "name": "No Child Stamp"},
    )
    assert r_stamp.status_code == 400

    # Duplicate role_label & 2nd WALK_IN rejected with exact §10.4 codes
    r_dup = await client.post(
        f"/api/activities/{host_id}/roles",
        headers=auth(president),
        json={"role_label": "audience"},
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["details"]["error_code"] == "DUPLICATE_ROLE_LABEL"

    r_2nd_wi = await client.post(
        f"/api/activities/{host_id}/roles",
        headers=auth(president),
        json={"role_label": "Guest", "entry_mode": "WALK_IN"},
    )
    assert r_2nd_wi.status_code == 409
    assert r_2nd_wi.json()["details"]["error_code"] == "WALK_IN_ROLE_ALREADY_EXISTS"

    # Unlink clean DRAFT child succeeds -> §10.2 exact response
    r_unlink = await client.delete(
        f"/api/activities/{host_id}/roles/{child_id}/link",
        headers=auth(president),
    )
    assert r_unlink.status_code == 200, r_unlink.text
    assert r_unlink.json() == {
        "unlinked": True,
        "host_activity_id": host_id,
        "child_activity_id": child_id,
    }
    unlinked_obj = await db_session.get(Activity, child_id)
    assert unlinked_obj.parent_activity_id is None
    assert unlinked_obj.start_date is None and unlinked_obj.end_date is None

    # Path B: Retroactive link guardrails
    # Create standalone PUBLISHED activity with a non-overlapping student
    r_sa = await client.post(
        "/api/activities",
        headers=auth(president),
        json={
            "org_id": test_organization.id,
            "title": "Standalone Judges",
            "type": "GENERAL",
            "max_participants": 10,
        },
    )
    assert r_sa.status_code == 201
    judge_id = r_sa.json()["id"]
    await client.post(
        f"/api/activities/{judge_id}/sessions",
        headers=auth(president),
        json={
            "session_date": s2_start.date().isoformat(),
            "start_time": s2_start.isoformat(),
            "end_time": (s2_start + timedelta(hours=1)).isoformat(),
        },
    )
    assert (await client.post(f"/api/activities/{judge_id}/publish", headers=auth(president))).status_code == 200

    # Add overlapping registration in DB -> 409 OVERLAPPING_REGISTRATIONS
    host_obj = await db_session.get(Activity, host_id)
    judge_obj = await db_session.get(Activity, judge_id)
    reg_host = await create_registration(db_session, student=stu_host, activity=host_obj)
    reg_overlap = await create_registration(db_session, student=stu_host, activity=judge_obj)
    await create_registration(db_session, student=stu_child, activity=judge_obj)
    await db_session.commit()

    r_overlap = await client.post(
        f"/api/activities/{host_id}/roles/link",
        headers=auth(president),
        json={"child_activity_id": judge_id, "role_label": "Judge", "eligible_session_ids": [s2_id]},
    )
    assert r_overlap.status_code == 409, r_overlap.text
    ov_details = r_overlap.json()["details"]
    assert ov_details["error_code"] == "OVERLAPPING_REGISTRATIONS"
    assert ov_details["overlap_count"] == 1
    assert ov_details["conflicting_student_ids"] == [stu_host.id]

    # Withdraw DB overlap, inject in-flight Redis receipt overlap -> STILL 409!
    reg_overlap.status = RegistrationStatus.WITHDRAWN
    db_session.add(reg_overlap)
    await db_session.commit()

    await fake_redis.hset(
        f"activity:{host_id}:participants",
        str(stu_redis.id),
        json.dumps({"status": "REGISTERED", "activity_id": host_id, "ticket_number": 1}),
    )
    await fake_redis.hset(
        f"activity:{judge_id}:participants",
        str(stu_redis.id),
        json.dumps({"status": "WAITLIST", "activity_id": judge_id, "ticket_number": 2}),
    )
    r_redis_ov = await client.post(
        f"/api/activities/{host_id}/roles/link",
        headers=auth(president),
        json={"child_activity_id": judge_id, "role_label": "Judge", "eligible_session_ids": [s2_id]},
    )
    assert r_redis_ov.status_code == 409
    assert r_redis_ov.json()["details"]["conflicting_student_ids"] == [stu_redis.id]

    # Clear Redis overlap -> link succeeds! Old sessions deleted, dates derived from Host s2
    await fake_redis.hdel(f"activity:{judge_id}:participants", str(stu_redis.id))
    r_link_ok = await client.post(
        f"/api/activities/{host_id}/roles/link",
        headers=auth(president),
        json={"child_activity_id": judge_id, "role_label": "Judge", "eligible_session_ids": [s2_id]},
    )
    assert r_link_ok.status_code == 200, r_link_ok.text
    linked_data = r_link_ok.json()
    assert linked_data["parent_activity_id"] == host_id
    assert linked_data["role_label"] == "Judge"
    assert [s["id"] for s in linked_data["sessions"]] == [s2_id]
    # Old standalone sessions of judge_id were deleted
    remaining_own = (
        await db_session.exec(select(ActivitySession).where(ActivitySession.activity_id == judge_id))
    ).all()
    assert remaining_own == []

    # Unlink blocked on PUBLISHED child
    r_unlink_pub = await client.delete(
        f"/api/activities/{host_id}/roles/{judge_id}/link",
        headers=auth(president),
    )
    assert r_unlink_pub.status_code == 400

    # Unlink blocked on DRAFT child with registration row
    r_draft_child = await client.post(
        f"/api/activities/{host_id}/roles",
        headers=auth(president),
        json={"role_label": "Mentor"},
    )
    assert r_draft_child.status_code == 201
    mentor_id = r_draft_child.json()["id"]
    db_session.add(
        ActivityRegistration(
            activity_id=mentor_id,
            student_id=stu_redis.id,
            status=RegistrationStatus.WITHDRAWN,
        )
    )
    await db_session.commit()
    assert (
        await client.delete(f"/api/activities/{host_id}/roles/{mentor_id}/link", headers=auth(president))
    ).status_code == 400

    # Cross-org & COMPLETED/check-bearing link rejected
    r_other_org = await client.post(
        "/api/activities",
        headers=auth(president),
        json={"org_id": other_org.id, "title": "Other Org Act", "type": "GENERAL"},
    )
    assert r_other_org.status_code == 201
    assert (
        await client.post(
            f"/api/activities/{host_id}/roles/link",
            headers=auth(president),
            json={"child_activity_id": r_other_org.json()["id"], "role_label": "Alien"},
        )
    ).status_code == 400

    # Child with an attendance window cannot be linked
    r_win_act = await client.post(
        "/api/activities",
        headers=auth(president),
        json={"org_id": test_organization.id, "title": "Had Window", "type": "GENERAL"},
    )
    win_act_id = r_win_act.json()["id"]
    r_ws = await client.post(
        f"/api/activities/{win_act_id}/sessions",
        headers=auth(president),
        json={
            "session_date": s2_start.date().isoformat(),
            "start_time": s2_start.isoformat(),
            "end_time": (s2_start + timedelta(hours=1)).isoformat(),
        },
    )
    db_session.add(
        AttendanceWindow(
            session_id=r_ws.json()["id"],
            window_number=1,
            qr_token=f"tok-{uuid4().hex}",
            opens_at=s2_start,
            closes_at=s2_start + timedelta(minutes=15),
        )
    )
    await db_session.commit()
    assert (
        await client.post(
            f"/api/activities/{host_id}/roles/link",
            headers=auth(president),
            json={"child_activity_id": win_act_id, "role_label": "BlockedWin"},
        )
    ).status_code == 400

    # GET /api/activities/{activity_id}/roles returns Host first, children ASC
    r_roles = await client.get(f"/api/activities/{judge_id}/roles", headers=auth(president))
    assert r_roles.status_code == 200, r_roles.text
    roles_payload = r_roles.json()
    assert roles_payload["host_activity_id"] == host_id
    assert [r["id"] for r in roles_payload["roles"]] == [host_id, judge_id, mentor_id]
    # Student caller does NOT see DRAFT Mentor role
    r_roles_stu = await client.get(f"/api/activities/{judge_id}/roles", headers=auth(stu_child))
    assert r_roles_stu.status_code == 200
    assert [r["id"] for r in r_roles_stu.json()["roles"]] == [host_id, judge_id]


# =============================================================================
# 3. Role Switching, Manual Organizer Cancel, Org Block & `other_active_role`
# =============================================================================


async def test_role_switching_manual_cancel_org_block_and_for_student_other_active_role(
    client, db_session, test_organization, fake_redis
):
    org_id = test_organization.id
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    stu1 = await create_student(db_session, name="Switcher")
    stu_cancelled = await create_student(db_session, name="Manually Cancelled")
    stu_sys_cancelled = await create_student(db_session, name="System Cancelled")
    stu_blocked = await create_student(db_session, name="Org Blocked")

    host_id, s1_id, s2_id, s1_start, s2_start = await _seed_host_with_two_sessions(
        client, db_session, test_organization, president
    )
    r_child = await client.post(
        f"/api/activities/{host_id}/roles",
        headers=auth(president),
        json={
            "role_label": "Volunteer Helper",
            "host_role_label": "Participant",
            "max_participants": 10,
            "has_waitlist": True,
            "waitlist_max": 5,
            "registration_open": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            "registration_close": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat(),
        },
    )
    assert r_child.status_code == 201
    child_id = r_child.json()["id"]

    r_app_child = await client.post(
        f"/api/activities/{host_id}/roles",
        headers=auth(president),
        json={
            "role_label": "Speaker",
            "requires_approval": True,
            "questionnaire_schema": {
                "questions": [{"id": "topic", "type": "text", "label": "Topic", "required": True}]
            },
            "max_participants": 5,
            "registration_open": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            "registration_close": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat(),
        },
    )
    assert r_app_child.status_code == 201
    speaker_id = r_app_child.json()["id"]

    r_pub = await client.post(
        f"/api/activities/{host_id}/publish",
        headers=auth(president),
        params={"publish_children": "true"},
    )
    assert r_pub.status_code == 200, r_pub.text

    # Student 1 registers on Host via atomic endpoint + worker persistence
    r_reg = await client.post(f"/api/activities/{host_id}/register", headers=auth(stu1))
    assert r_reg.status_code == 201, r_reg.text
    now = datetime.now(timezone.utc)
    assert await RegistrationService.save_atomic_registration(
        db_session,
        {
            "status": "REGISTERED",
            "activity_id": host_id,
            "student_id": stu1.id,
            "ticket_number": r_reg.json()["ticket_number"],
            "registered_at_sec": int(now.timestamp()),
        },
    ) is True

    # GET /for-student on sibling Child shows `other_active_role` and disables actions
    r_fs = await client.get(f"/api/activities/{child_id}/for-student", headers=auth(stu1))
    assert r_fs.status_code == 200, r_fs.text
    fs_status = r_fs.json()["registration_status"]
    assert fs_status["other_active_role"] == {
        "activity_id": host_id,
        "role_label": "Participant",
        "user_state": UserRegistrationState.REGISTERED.value,
    }
    assert fs_status["actions"]["can_register"] is False
    assert fs_status["actions"]["can_apply"] is False
    assert fs_status["actions"]["can_join_waitlist"] is False

    # Trying to register on sibling Child returns 409 ALREADY_IN_OTHER_ROLE
    r_conflict = await client.post(f"/api/activities/{child_id}/register", headers=auth(stu1))
    assert r_conflict.status_code == 409, r_conflict.text
    assert r_conflict.json()["details"]["error_code"] == "ALREADY_IN_OTHER_ROLE"
    assert r_conflict.json()["details"]["active_activity_id"] == host_id
    assert r_conflict.json()["details"]["active_role_label"] == "Participant"

    # Trying to apply on Speaker role also returns 409 ALREADY_IN_OTHER_ROLE
    r_app_conflict = await client.post(
        f"/api/activities/{speaker_id}/register-application",
        headers=auth(stu1),
        json={"questionnaire_answers": {"topic": "AI"}},
    )
    assert r_app_conflict.status_code == 409
    assert r_app_conflict.json()["details"]["error_code"] == "ALREADY_IN_OTHER_ROLE"

    # Student 1 withdraws from Host -> can IMMEDIATELY switch to Child role!
    r_wd = await client.post(f"/api/activities/{host_id}/withdraw", headers=auth(stu1))
    assert r_wd.status_code == 200, r_wd.text

    r_switch = await client.post(f"/api/activities/{child_id}/register", headers=auth(stu1))
    assert r_switch.status_code == 201, r_switch.text

    # Manual organizer CANCELLED blocks joining sibling (both hot Redis & re-warmed cold Redis)
    host_obj = await db_session.get(Activity, host_id)
    await create_registration(db_session, student=stu_cancelled, activity=host_obj)
    await db_session.commit()
    r_cancel = await client.post(
        f"/api/activities/{host_id}/registrations/{stu_cancelled.id}/cancel",
        headers=auth(president),
        json={"reason": "Code of conduct violation"},
    )
    assert r_cancel.status_code == 200, r_cancel.text

    # Hot Redis check
    r_denied_hot = await client.post(
        f"/api/activities/{child_id}/register", headers=auth(stu_cancelled)
    )
    assert r_denied_hot.status_code == 403, r_denied_hot.text
    assert r_denied_hot.json()["details"]["error_code"] == "CANCELLED_FROM_EVENT"

    # Cold re-warmed Redis check (flush Redis and re-warm both)
    await fake_redis.flushdb()
    await ActivityService.warm_activity_cache(db_session, fake_redis, host_id)
    await ActivityService.warm_activity_cache(db_session, fake_redis, child_id)
    r_denied_cold = await client.post(
        f"/api/activities/{child_id}/register", headers=auth(stu_cancelled)
    )
    assert r_denied_cold.status_code == 403, r_denied_cold.text
    assert r_denied_cold.json()["details"]["error_code"] == "CANCELLED_FROM_EVENT"

    # Also denied on Speaker application
    r_denied_app = await client.post(
        f"/api/activities/{speaker_id}/register-application",
        headers=auth(stu_cancelled),
        json={"questionnaire_answers": {"topic": "Blocked"}},
    )
    assert r_denied_app.status_code == 403
    assert r_denied_app.json()["details"]["error_code"] == "CANCELLED_FROM_EVENT"

    # System cancellation (`cancelled_by IS NULL`) DOES allow switching to sibling!
    db_session.add(
        ActivityRegistration(
            activity_id=host_id,
            student_id=stu_sys_cancelled.id,
            status=RegistrationStatus.CANCELLED,
            cancelled_by=None,
            cancelled_at=now,
            cancellation_reason="System auto-cancel",
        )
    )
    await db_session.commit()
    r_sys_ok = await client.post(
        f"/api/activities/{child_id}/register", headers=auth(stu_sys_cancelled)
    )
    assert r_sys_ok.status_code == 201, r_sys_ok.text

    # Org block denies every role
    batch = BlockBatch(
        organization_id=test_organization.id,
        created_by=president.user_id,
        reason="No-show penalty",
        max_activities=1,
    )
    db_session.add(batch)
    await db_session.flush()
    db_session.add(
        StudentBlock(
            batch_id=batch.id,
            organization_id=test_organization.id,
            student_id=stu_blocked.id,
            created_by=president.user_id,
            reason="No-show penalty",
            max_activities=1,
        )
    )
    await db_session.commit()
    await fake_redis.flushdb()
    await ActivityService.warm_activity_cache(db_session, fake_redis, host_id)
    await ActivityService.warm_activity_cache(db_session, fake_redis, child_id)
    r_blk = await client.post(f"/api/activities/{child_id}/register", headers=auth(stu_blocked))
    assert r_blk.status_code == 403, r_blk.text


# =============================================================================
# 4. Per-Session Eligibility, Unified Attendance, Walk-In, Volunteer & Reports
# =============================================================================


async def test_per_session_eligibility_unified_attendance_walk_in_volunteer_search_and_reports(
    client, db_session, test_organization, monkeypatch
):
    now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    freeze_attendance_time(monkeypatch, now)

    president = await create_student(db_session, name="Club President")
    await assign_president(db_session, student=president, organization=test_organization)
    participant = await create_student(db_session, name="Hackathon Coder")
    audience_full = await create_student(db_session, name="Audience Full")
    audience_partial = await create_student(db_session, name="Audience Partial")
    cancelled_stu = await create_student(db_session, name="Audience Cancelled")

    # Seed Host (Participant, REGISTERED) + Child (Audience, WALK_IN)
    host_id, s1_id, s2_id, s1_start, s2_start = await _seed_host_with_two_sessions(
        client, db_session, test_organization, president, base_time=now
    )
    r_aud = await client.post(
        f"/api/activities/{host_id}/roles",
        headers=auth(president),
        json={
            "role_label": "Audience",
            "host_role_label": "Participant",
            "entry_mode": "WALK_IN",
            "eligible_session_ids": [s2_id],
        },
    )
    assert r_aud.status_code == 201, r_aud.text
    aud_id = r_aud.json()["id"]

    # Confirm PUT /sessions/{s1_id}/roles works explicitly (Session 1 = Participants only)
    r_s1_roles = await client.put(
        f"/api/activities/{host_id}/sessions/{s1_id}/roles",
        headers=auth(president),
        json={"applies_to_all_roles": False, "activity_ids": [host_id]},
    )
    assert r_s1_roles.status_code == 200, r_s1_roles.text
    assert r_s1_roles.json()["applies_to_all_roles"] is False
    assert r_s1_roles.json()["eligible_activity_ids"] == [host_id]

    assert (
        await client.post(
            f"/api/activities/{host_id}/publish",
            headers=auth(president),
            params={"publish_children": "true"},
        )
    ).status_code == 200

    # Register participant & manually cancel cancelled_stu on Host
    host_obj = await db_session.get(Activity, host_id)
    await create_registration(db_session, student=participant, activity=host_obj)
    db_session.add(
        ActivityRegistration(
            activity_id=host_id,
            student_id=cancelled_stu.id,
            status=RegistrationStatus.CANCELLED,
            cancelled_by=president.user_id,
            cancelled_at=now,
            cancellation_reason="Removed by organizer",
        )
    )
    # Give creator volunteer secret_key & active shift on both Host sessions
    vol_s1 = (
        await db_session.exec(
            select(SessionVolunteer).where(
                SessionVolunteer.session_id == s1_id,
                SessionVolunteer.student_id == president.id,
            )
        )
    ).one()
    vol_s2 = (
        await db_session.exec(
            select(SessionVolunteer).where(
                SessionVolunteer.session_id == s2_id,
                SessionVolunteer.student_id == president.id,
            )
        )
    ).one()
    for v in (vol_s1, vol_s2):
        v.secret_key = generate_secret_key()
        v.shift_started_at = now
        db_session.add(v)
    await db_session.commit()

    def qr_payload(vol, wid):
        return {
            "type": "volunteer",
            "window_id": wid,
            "volunteer_id": vol.student_id,
            "token": generate_current_token(vol.secret_key, vol.student_id, wid),
        }

    # --- Open VOLUNTEER window on Session 1 (Participants only) ---
    freeze_attendance_time(monkeypatch, s1_start + timedelta(minutes=5))
    r_w1 = await client.post(
        f"/api/attendance/sessions/{s1_id}/windows",
        headers=auth(president),
        json={"is_live": True, "duration_minutes": 15, "attendance_mode": "VOLUNTEER"},
    )
    assert r_w1.status_code == 201, r_w1.text
    s1_w1_id = r_w1.json()["id"]
    s1_w1_qr = r_w1.json()["qr_token"]

    # Legacy static-QR paths reject clustered activities with 400 VOLUNTEER_VERIFICATION_REQUIRED
    r_legacy_scan = await client.post(
        "/api/attendance/scan",
        headers=auth(participant),
        json={"qr_token": s1_w1_qr},
    )
    assert r_legacy_scan.status_code == 400
    assert r_legacy_scan.json()["details"]["error_code"] == "VOLUNTEER_VERIFICATION_REQUIRED"

    r_legacy_check = await client.get(
        "/api/attendance/check",
        headers=auth(participant),
        params={"token": s1_w1_qr},
    )
    assert r_legacy_check.status_code == 400
    assert r_legacy_check.json()["details"]["error_code"] == "VOLUNTEER_VERIFICATION_REQUIRED"

    r_legacy_mark = await client.post(
        "/api/attendance/mark",
        headers=auth(participant),
        json={"token": s1_w1_qr},
    )
    assert r_legacy_mark.status_code == 400
    assert r_legacy_mark.json()["details"]["error_code"] == "VOLUNTEER_VERIFICATION_REQUIRED"

    # Session 1: Participant succeeds via volunteer QR
    r_p_s1 = await client.post(
        "/api/attendance/mark",
        headers=auth(participant),
        json=qr_payload(vol_s1, s1_w1_id),
    )
    assert r_p_s1.status_code == 200, r_p_s1.text
    assert r_p_s1.json()["matched_activity_id"] == host_id
    assert r_p_s1.json()["role_label"] == "Participant"

    # Session 1: Unregistered audience candidate blocked (no walk-in role on Session 1)
    r_unreg_s1 = await client.post(
        "/api/attendance/mark",
        headers=auth(audience_full),
        json=qr_payload(vol_s1, s1_w1_id),
    )
    assert r_unreg_s1.status_code == 403

    # Session 1 volunteer search shows ONLY registered Participant, NOT walk-in candidates
    r_search_s1 = await client.get(
        f"/api/sessions/{s1_id}/volunteer/registered-students",
        headers=auth(president),
        params={"q": "Audience"},
    )
    assert r_search_s1.status_code == 200
    assert r_search_s1.json()["results"] == []

    # --- Open 2 VOLUNTEER windows on Session 2 (Participants + Audience) ---
    freeze_attendance_time(monkeypatch, s2_start + timedelta(minutes=5))
    r_s2_w1 = await client.post(
        f"/api/attendance/sessions/{s2_id}/windows",
        headers=auth(president),
        json={"is_live": True, "duration_minutes": 15, "attendance_mode": "VOLUNTEER"},
    )
    assert r_s2_w1.status_code == 201, r_s2_w1.text
    s2_w1_id = r_s2_w1.json()["id"]

    # Volunteer search on Session 2 returns BOTH registered Participant AND walk-in Audience candidates,
    # while excluding manually cancelled sibling!
    r_search_p = await client.get(
        f"/api/sessions/{s2_id}/volunteer/registered-students",
        headers=auth(president),
        params={"q": "Hackathon"},
    )
    assert r_search_p.status_code == 200
    p_rows = r_search_p.json()["results"]
    assert len(p_rows) == 1
    assert p_rows[0]["student_id"] == participant.id
    assert p_rows[0]["activity_id"] == host_id
    assert p_rows[0]["role_label"] == "Participant"
    assert p_rows[0]["is_walk_in_candidate"] is False

    r_search_a = await client.get(
        f"/api/sessions/{s2_id}/volunteer/registered-students",
        headers=auth(president),
        params={"q": "Audience"},
    )
    assert r_search_a.status_code == 200
    a_by_id = {row["student_id"]: row for row in r_search_a.json()["results"]}
    assert set(a_by_id.keys()) == {audience_full.id, audience_partial.id}
    assert cancelled_stu.id not in a_by_id
    assert a_by_id[audience_full.id]["activity_id"] == aud_id
    assert a_by_id[audience_full.id]["role_label"] == "Audience"
    assert a_by_id[audience_full.id]["is_walk_in_candidate"] is True

    # Manually cancelled student cannot walk in on Session 2 either (403 CANCELLED_FROM_EVENT)
    r_can_walkin = await client.post(
        "/api/attendance/mark",
        headers=auth(cancelled_stu),
        json=qr_payload(vol_s2, s2_w1_id),
    )
    assert r_can_walkin.status_code == 403
    assert r_can_walkin.json()["details"]["error_code"] == "CANCELLED_FROM_EVENT"

    # Session 2 Window 1 check-ins:
    # - Participant via QR
    # - Audience Full via QR (auto-enrolls walk-in!)
    # - Audience Partial via manual mark (auto-enrolls walk-in!)
    r_p_w1 = await client.post(
        "/api/attendance/mark",
        headers=auth(participant),
        json=qr_payload(vol_s2, s2_w1_id),
    )
    assert r_p_w1.status_code == 200
    assert r_p_w1.json()["matched_activity_id"] == host_id

    r_af_w1 = await client.post(
        "/api/attendance/mark",
        headers=auth(audience_full),
        json=qr_payload(vol_s2, s2_w1_id),
    )
    assert r_af_w1.status_code == 200, r_af_w1.text
    assert r_af_w1.json()["matched_activity_id"] == aud_id
    assert r_af_w1.json()["role_label"] == "Audience"

    r_ap_w1 = await client.post(
        f"/api/sessions/{s2_id}/volunteer/windows/{s2_w1_id}/mark-manual",
        headers=auth(president),
        json={"student_number": audience_partial.student_id},
    )
    assert r_ap_w1.status_code == 200, r_ap_w1.text
    assert r_ap_w1.json()["matched_activity_id"] == aud_id
    assert r_ap_w1.json()["role_label"] == "Audience"

    # Now Audience Full IS registered in Audience -> scanning Session 1 returns 403 ROLE_NOT_ELIGIBLE_FOR_SESSION!
    freeze_attendance_time(monkeypatch, s1_start + timedelta(minutes=6))
    r_wrong_sess = await client.post(
        "/api/attendance/mark",
        headers=auth(audience_full),
        json=qr_payload(vol_s1, s1_w1_id),
    )
    assert r_wrong_sess.status_code == 403, r_wrong_sess.text
    assert r_wrong_sess.json()["details"]["error_code"] == "ROLE_NOT_ELIGIBLE_FOR_SESSION"

    # Open Session 2 Window 2 (30 mins later): only Participant and Audience Full check in
    freeze_attendance_time(monkeypatch, s2_start + timedelta(minutes=35))
    r_s2_w2 = await client.post(
        f"/api/attendance/sessions/{s2_id}/windows",
        headers=auth(president),
        json={"is_live": True, "duration_minutes": 15, "attendance_mode": "VOLUNTEER"},
    )
    assert r_s2_w2.status_code == 201
    s2_w2_id = r_s2_w2.json()["id"]

    assert (
        await client.post(
            "/api/attendance/mark",
            headers=auth(participant),
            json=qr_payload(vol_s2, s2_w2_id),
        )
    ).status_code == 200
    r_af_w2 = await client.post(
        f"/api/sessions/{s2_id}/volunteer/windows/{s2_w2_id}/mark-manual",
        headers=auth(president),
        json={"student_number": audience_full.student_id},
    )
    assert r_af_w2.status_code == 200
    assert r_af_w2.json()["matched_activity_id"] == aud_id

    # --- Verify `_is_session_complete` across ALL readers ---
    # 1. Student Progress (child role: stamp_status is None)
    prog_full = (await client.get(f"/api/activities/{aud_id}/progress", headers=auth(audience_full))).json()
    assert prog_full["stamp_status"] is None
    assert prog_full["summary"]["total_sessions"] == 1
    assert prog_full["summary"]["completed_sessions"] == 1
    assert prog_full["sessions"][0]["is_complete"] is True

    prog_partial = (await client.get(f"/api/activities/{aud_id}/progress", headers=auth(audience_partial))).json()
    assert prog_partial["summary"]["completed_sessions"] == 0
    assert prog_partial["summary"]["attended_windows"] == 1
    assert prog_partial["summary"]["total_windows"] == 2
    assert prog_partial["sessions"][0]["is_complete"] is False

    # 2. Window stats (both via host_id AND child aud_id!)
    for query_aid in (host_id, aud_id):
        w_stats = (
            await client.get(
                f"/api/attendance/activities/{query_aid}/windows/{s2_w2_id}/stats",
                headers=auth(president),
            )
        ).json()
        assert w_stats["total_registered"] == 3
        assert w_stats["total_scanned"] == 2
        bd_by_id = {b["activity_id"]: b for b in w_stats["role_breakdown"]}
        assert bd_by_id[host_id] == {
            "activity_id": host_id,
            "role_label": "Participant",
            "total_registered": 1,
            "total_attended": 1,
        }
        assert bd_by_id[aud_id] == {
            "activity_id": aud_id,
            "role_label": "Audience",
            "total_registered": 2,
            "total_attended": 1,
        }
        stu_map = {s["student_id"]: s for s in w_stats["students"]}
        assert stu_map[audience_full.id]["activity_id"] == aud_id
        assert stu_map[audience_full.id]["role_label"] == "Audience"

    # 3. Session stats (role_breakdown uses `_is_session_complete`: 1/1 Participant, 1/2 Audience!)
    s_stats = (
        await client.get(
            f"/api/attendance/activities/{host_id}/sessions/{s2_id}/stats",
            headers=auth(president),
        )
    ).json()
    assert s_stats["completion_stats"] == {
        "completed_all": 2,
        "completed_partial": 1,
        "completed_none": 0,
    }
    s_bd = {b["activity_id"]: b for b in s_stats["role_breakdown"]}
    assert s_bd[host_id]["total_attended"] == 1
    assert s_bd[aud_id]["total_registered"] == 2
    assert s_bd[aud_id]["total_attended"] == 1

    # 4. Volunteer scans include `matched_activity_id` & `role_label`
    r_scans = await client.get(
        f"/api/sessions/{s2_id}/volunteer/scans",
        headers=auth(president),
        params={"window_id": s2_w1_id},
    )
    assert r_scans.status_code == 200, r_scans.text
    scans = r_scans.json()["scans"]
    assert any(
        sc["matched_activity_id"] == aud_id and sc["role_label"] == "Audience" for sc in scans
    )
    assert any(
        sc["matched_activity_id"] == host_id and sc["role_label"] == "Participant" for sc in scans
    )

    # 5. Volunteer summary called with child aud_id resolves Host sessions!
    v_sum = (
        await client.get(f"/api/activities/{aud_id}/volunteers/summary", headers=auth(president))
    ).json()
    assert [s["session_id"] for s in v_sum["sessions"]] == [s2_id]
    assert v_sum["total_volunteer_scans"] >= 3

    # 6. Both participation histories include `parent_activity_id` & `role_label` + accurate completion
    my_hist = (
        await client.get("/api/me/participation-history", headers=auth(audience_full))
    ).json()
    assert len(my_hist["activities"]) == 1
    assert my_hist["activities"][0]["activity_id"] == aud_id
    assert my_hist["activities"][0]["parent_activity_id"] == host_id
    assert my_hist["activities"][0]["role_label"] == "Audience"
    assert my_hist["activities"][0]["total_sessions"] == 1
    assert my_hist["activities"][0]["attended_sessions"] == 1

    my_hist_partial = (
        await client.get("/api/me/participation-history", headers=auth(audience_partial))
    ).json()
    assert my_hist_partial["activities"][0]["attended_sessions"] == 0

    org_hist = (
        await client.get(
            f"/api/organizations/{test_organization.id}/students/{audience_full.id}/activities",
            headers=auth(president),
        )
    ).json()
    assert org_hist["activities"][0]["activity_id"] == aud_id
    assert org_hist["activities"][0]["parent_activity_id"] == host_id
    assert org_hist["activities"][0]["role_label"] == "Audience"
    assert org_hist["activities"][0]["completed_sessions"] == 1

    # 7. EligibilityService returns ONLY audience_full (completed all windows), NOT audience_partial
    csv_bytes = (
        f"Student ID,Score\n{audience_full.student_id},95\n{audience_partial.student_id},95\n"
    ).encode("utf-8")
    elig_report = await EligibilityService.check_eligibility(
        db_session,
        aud_id,
        UploadFile(filename="scores.csv", file=io.BytesIO(csv_bytes)),
        min_sessions=1,
        min_score=50.0,
    )
    elig_by_sid = {row["student_id"]: row for row in elig_report["results"]}
    assert elig_report["total_eligible"] == 1
    assert elig_by_sid[audience_full.student_id]["is_eligible"] is True
    assert elig_by_sid[audience_full.student_id]["sessions_attended"] == 1
    assert elig_by_sid[audience_partial.student_id]["is_eligible"] is False
    assert elig_by_sid[audience_partial.student_id]["sessions_attended"] == 0

    # 8. Writing reflection attendance link works for child role via `matched_activity_id`
    writing_page = await writing_list_eligible_activities(db_session, audience_full.id)
    assert [item.activity_id for item in writing_page.items] == [aud_id]
    await writing_validate_eligible_activities(db_session, audience_full.id, [aud_id])


# =============================================================================
# 5. Schedule Sync, Cascades, Visibility/Leak Prevention & All AI Callers
# =============================================================================


async def test_schedule_cascades_jobs_visibility_and_ai_callers(
    client, db_session, test_organization, fake_redis, monkeypatch
):
    from app.services import team_scheduler

    monkeypatch.setattr(settings, "TEAM_REGISTRATION_ENABLED", True)
    monkeypatch.setattr(settings, "TEAM_MEMBERSHIP_GRACE_MINUTES", 30)

    published_pushes: list[tuple[int, str]] = []
    team_scheduled: list[int] = []
    reminders_scheduled: list[tuple[int, datetime]] = []

    monkeypatch.setattr(
        activity_service,
        "notify_activity_published_background",
        lambda aid, title: published_pushes.append((aid, title)),
    )
    monkeypatch.setattr(
        activity_service,
        "schedule_attendance_reminder",
        lambda aid, dt: reminders_scheduled.append((aid, dt)),
    )

    async def fake_schedule_team(aid: int):
        team_scheduled.append(aid)

    monkeypatch.setattr(team_scheduler, "schedule_team_activity", fake_schedule_team)

    org_id = test_organization.id
    president = await create_student(db_session)
    student = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    admin_user_id = str(uuid4())
    admin_user = User(
        id=admin_user_id,
        email=f"admin-{uuid4().hex[:6]}@test.edu",
        password_hash="unused",
        name="Admin",
        user_type=UserType.ADMIN,
    )
    db_session.add(admin_user)
    await db_session.commit()

    host_id, s1_id, s2_id, s1_start, s2_start = await _seed_host_with_two_sessions(
        client, db_session, test_organization, president
    )

    # Add a TEAM child (eligible for s1 & s2) and a DRAFT child (stays unpublished)
    r_team_child = await client.post(
        f"/api/activities/{host_id}/roles",
        headers=auth(president),
        json={
            "role_label": "Team Squad",
            "host_role_label": "Solo",
            "registration_mode": "TEAM",
            "team_size_min": 2,
            "team_size_max": 4,
            "max_teams": 3,
            "has_waitlist": True,
            "max_waitlisted_teams": 2,
            "registration_open": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            "registration_close": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat(),
            "eligible_session_ids": [s2_id],
        },
    )
    assert r_team_child.status_code == 201, r_team_child.text
    team_child_id = r_team_child.json()["id"]

    # Publish Host ONLY (publish_children=False), then publish team_child separately
    # -> Host broadcasts 1 push; child defaults notify_students=False (0 extra pushes!)
    r_pub_host = await client.post(f"/api/activities/{host_id}/publish", headers=auth(president))
    assert r_pub_host.status_code == 200
    assert len(published_pushes) == 1 and published_pushes[0][0] == host_id

    r_pub_child = await client.post(
        f"/api/activities/{team_child_id}/publish", headers=auth(president)
    )
    assert r_pub_child.status_code == 200, r_pub_child.text
    assert len(published_pushes) == 1  # Child did NOT broadcast duplicate global push

    # Create an INDIVIDUAL child (to verify PATCH /activities/{child_id} preserves derived dates)
    r_ind_child = await client.post(
        f"/api/activities/{host_id}/roles",
        headers=auth(president),
        json={
            "role_label": "Demo Observer",
            "max_participants": 20,
            "registration_open": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            "registration_close": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat(),
            "eligible_session_ids": [s2_id],
        },
    )
    assert r_ind_child.status_code == 201, r_ind_child.text
    ind_child_id = r_ind_child.json()["id"]
    assert (
        await client.post(f"/api/activities/{ind_child_id}/publish", headers=auth(president))
    ).status_code == 200

    # Create a DRAFT child that MUST NOT leak to public endpoints
    r_secret_draft = await client.post(
        f"/api/activities/{host_id}/roles",
        headers=auth(president),
        json={"role_label": "Secret Draft VIP", "eligible_session_ids": [s2_id]},
    )
    assert r_secret_draft.status_code == 201
    secret_draft_id = r_secret_draft.json()["id"]

    # Public GET /api/activities: defaults include_children=False (1 Host card, public roles only)
    r_list_pub = await client.get("/api/activities", headers=auth(student))
    assert r_list_pub.status_code == 200
    list_ids = [a["id"] for a in r_list_pub.json()]
    assert host_id in list_ids
    assert team_child_id not in list_ids
    assert ind_child_id not in list_ids
    host_card = next(a for a in r_list_pub.json() if a["id"] == host_id)
    assert [r["id"] for r in host_card["related_roles"]] == [host_id, team_child_id, ind_child_id]
    assert secret_draft_id not in [r["id"] for r in host_card["related_roles"]]

    # Internal GET /api/activities?status=DRAFT: defaults include_children=True
    r_list_draft = await client.get(
        "/api/activities",
        headers=auth(president),
        params={"status": "DRAFT", "org_id": test_organization.id},
    )
    assert r_list_draft.status_code == 200
    assert secret_draft_id in [a["id"] for a in r_list_draft.json()]

    # Deep-linking to child GET /api/activities/{team_child_id} & /for-student: never leaks DRAFT role
    r_child_detail = await client.get(
        f"/api/activities/{team_child_id}", headers=auth(student)
    )
    assert r_child_detail.status_code == 200
    cd = r_child_detail.json()
    assert cd["parent_summary"]["id"] == host_id
    assert [r["id"] for r in cd["related_roles"]] == [host_id, team_child_id, ind_child_id]
    assert [s["id"] for s in cd["sessions"]] == [s2_id]

    # PATCH /api/activities/{ind_child_id} NEVER wipes child's derived start_date/end_date!
    r_ind_before = await client.get(f"/api/activities/{ind_child_id}", headers=auth(president))
    before_start = r_ind_before.json()["start_date"]
    before_end = r_ind_before.json()["end_date"]
    r_patch = await client.patch(
        f"/api/activities/{ind_child_id}",
        headers=auth(president),
        json={"description": "Updated observer description", "role_label": "VIP Observer"},
    )
    assert r_patch.status_code == 200, r_patch.text
    assert r_patch.json()["role_label"] == "VIP Observer"
    assert r_patch.json()["start_date"] == before_start
    assert r_patch.json()["end_date"] == before_end

    # Editing Host session s2 updates child start_date/end_date, reschedules TEAM child & invalidates Redis
    team_scheduled.clear()
    reminders_scheduled.clear()
    await fake_redis.set(f"activity:{host_id}:warmed", "1")
    await fake_redis.set(f"activity:{team_child_id}:warmed", "1")

    new_s2_start = s2_start + timedelta(days=2)
    r_upd_s2 = await client.patch(
        f"/api/activities/{host_id}/sessions/{s2_id}",
        headers=auth(president),
        json={
            "session_date": new_s2_start.date().isoformat(),
            "start_time": new_s2_start.isoformat(),
            "end_time": (new_s2_start + timedelta(hours=4)).isoformat(),
            "location": "Grand Ballroom",
        },
    )
    assert r_upd_s2.status_code == 200, r_upd_s2.text
    refreshed_child = await db_session.get(Activity, team_child_id)
    assert refreshed_child.start_date == new_s2_start
    assert team_child_id in team_scheduled
    assert any(aid == team_child_id for aid, _ in reminders_scheduled)
    assert await fake_redis.get(f"activity:{host_id}:warmed") is None
    assert await fake_redis.get(f"activity:{team_child_id}:warmed") is None

    # Deleting Host session s2 blocked because it is the sole eligible session of PUBLISHED team_child
    r_del_s2 = await client.delete(
        f"/api/activities/{host_id}/sessions/{s2_id}", headers=auth(president)
    )
    assert r_del_s2.status_code == 400

    # Team schedule_correction rejected on child with CHILD_SESSIONS_MANAGED_ON_HOST
    with pytest.raises(ValidationError) as exc_info:
        await TeamActivityCommandService(db_session, admin_user).command(
            team_child_id,
            "schedule_correction",
            TeamScheduleCorrection(
                reason="Should fail on child",
                operation="update",
                session_id=s2_id,
                session_date=(new_s2_start + timedelta(days=1)).date(),
                start_time=new_s2_start + timedelta(days=1),
                end_time=new_s2_start + timedelta(days=1, hours=2),
            ),
            f"idem-{uuid4().hex}",
            path=f"/api/activities/{team_child_id}/correct-team-schedule",
        )
    assert exc_info.value.details["error_code"] == "CHILD_SESSIONS_MANAGED_ON_HOST"

    # --- Verify all 4 AI callers audited in §4.2 ---
    # 1. ai_tools_service.build_public_activity
    pub_ai_child = await build_public_activity(db_session, team_child_id)
    assert pub_ai_child is not None
    assert pub_ai_child.parent_activity_id == host_id
    assert pub_ai_child.role_label == "Team Squad"
    assert [r.id for r in pub_ai_child.related_roles] == [host_id, team_child_id, ind_child_id]
    assert len(pub_ai_child.sessions) == 1
    assert pub_ai_child.sessions[0].venue == "Grand Ballroom"

    # 2. ai_tools_v2_service (list with session_date/upcoming_only, detail, attendance report)
    class _ReuseSessionCtx:
        async def __aenter__(self):
            return db_session

        async def __aexit__(self, *args):
            return False

    v2_svc = AIToolsV2Service(session_maker=lambda: _ReuseSessionCtx())
    v2_list = await v2_svc.list_org_activities(
        actor_id=admin_user_id,
        org_id=org_id,
        session_date=new_s2_start.date(),
        upcoming_only=True,
    )
    v2_ids = {item.id for item in v2_list.activities}
    assert host_id in v2_ids and team_child_id in v2_ids

    v2_detail = await v2_svc.get_organizer_activity_detail(
        actor_id=admin_user_id, activity_id=team_child_id
    )
    assert v2_detail is not None
    assert [s.id for s in v2_detail.sessions] == [s2_id]

    v2_report = await v2_svc.get_activity_attendance_report(
        actor_id=admin_user_id, activity_id=team_child_id
    )
    assert [s.session_id for s in v2_report.sessions] == [s2_id]

    # 3. ai_assistant_service.load_linked_activities resolves Host venue for linked child role
    from app.models.messaging import MessagingGroup, MessagingGroupActivity

    msg_group = MessagingGroup(
        org_id=org_id,
        name="Hackathon Chat",
        creator_user_id=admin_user_id,
        client_key=f"ck-{uuid4().hex}",
        engine_client_key=f"eck-{uuid4().hex}",
        provision_body={},
    )
    db_session.add(msg_group)
    await db_session.flush()
    db_session.add(MessagingGroupActivity(group_id=msg_group.id, activity_id=team_child_id))
    await db_session.commit()

    linked_summaries = await load_linked_activities(db_session, msg_group.id, public_only=True)
    assert len(linked_summaries) == 1
    assert linked_summaries[0].id == team_child_id
    assert linked_summaries[0].venue == "Grand Ballroom"

    # 4. personal_assistant_executor: rejects AddSessionAction on child with CHILD_SESSIONS_MANAGED_ON_HOST
    admin_user = await db_session.get(User, admin_user_id)
    assert admin_user is not None
    val_out = await validate_proposal_in_readonly_tx(
        db_session,
        actor=admin_user,
        request=ValidateProposalInput(
            org_id=org_id,
            actions=[
                AddSessionAction(
                    type="add_session",
                    activity_id=team_child_id,
                    expected_version=v2_detail.version,
                    session=SessionSpec(
                        session_date=(new_s2_start + timedelta(days=3)).date(),
                        start_time=new_s2_start + timedelta(days=3),
                        end_time=new_s2_start + timedelta(days=3, hours=1),
                        location="Forbidden",
                    ),
                )
            ],
        ),
    )
    assert val_out.valid is False
    assert any(err.code == "CHILD_SESSIONS_MANAGED_ON_HOST" for err in val_out.errors)

    # Host status cascades: ACTIVE -> CANCELLED cancels TEAM child's active teams too!
    leader = await create_student(db_session)
    teammate = await create_student(db_session)
    leader_user = await db_session.get(User, leader.user_id)
    team_resp = await TeamRegistrationService(db_session, leader_user).command(
        team_child_id,
        "create",
        TeamCreate(name="Cascade Squad", member_student_ids=[leader.id, teammate.id]),
        f"idem-{uuid4().hex}",
        path=f"/api/activities/{team_child_id}/teams",
    )
    assert team_resp.status == "CONFIRMED"

    await ActivityService.transition_activity_status(
        db_session, fake_redis, host_id, ActivityStatus.ACTIVE
    )
    assert (await db_session.get(Activity, team_child_id)).status == ActivityStatus.ACTIVE
    # DRAFT child stays DRAFT when Host moves to ACTIVE
    assert (await db_session.get(Activity, secret_draft_id)).status == ActivityStatus.DRAFT

    await ActivityService.cancel_activity(
        db_session, fake_redis, host_id, reason="Weather cancellation", actor=admin_user
    )
    assert (await db_session.get(Activity, host_id)).status == ActivityStatus.CANCELLED
    assert (await db_session.get(Activity, team_child_id)).status == ActivityStatus.CANCELLED
    assert (await db_session.get(Activity, secret_draft_id)).status == ActivityStatus.CANCELLED
    cancelled_team = await db_session.get(ActivityTeam, team_resp.team_id)
    assert cancelled_team.status == "CANCELLED"


async def test_review_hardening_guards_narrowing_cancel_redis_and_contract_fields(
    client, db_session, fake_redis, monkeypatch
):
    """Verify child-path guards, None narrowing semantics, Redis cancel cleanup, and contract fields."""
    from app.models.stamp_rule import StampRule
    from app.models.enums import StampRuleType
    from app.services.attendance_service import AttendanceService

    monkeypatch.setattr(settings, "TEAM_REGISTRATION_ENABLED", True)
    monkeypatch.setattr(settings, "TEAM_MEMBERSHIP_GRACE_MINUTES", 60)

    org = await create_organization(db_session, name="Hardening Club")
    pres = await create_student(db_session, student_id="20269901")
    await assign_president(db_session, student=pres, organization=org)
    pres_hdr = auth(pres)

    student = await create_student(db_session, student_id="20269902")
    student_hdr = auth(student)
    now = datetime.now(timezone.utc)

    # Create standalone activity first -> verify cluster_sessions is empty
    r_solo = await client.post(
        "/api/activities",
        json={
            "org_id": org.id,
            "title": "Standalone Talk",
            "type": "GENERAL",
            "entry_mode": "REGISTERED",
            "max_participants": 20,
        },
        headers=pres_hdr,
    )
    assert r_solo.status_code == 201
    solo_id = r_solo.json()["id"]
    r_solo_detail = await client.get(f"/api/activities/{solo_id}", headers=pres_hdr)
    assert r_solo_detail.status_code == 200
    assert r_solo_detail.json()["cluster_sessions"] == []

    # Attach a StampRule to standalone activity -> retroactive link MUST refuse!
    db_session.add(
        StampRule(
            activity_id=solo_id,
            name="Solo Stamp",
            rule_type=StampRuleType.ALL_SESSIONS,
            display_order=1,
        )
    )
    await db_session.commit()

    # Create Host with 2 sessions
    r_host = await client.post(
        "/api/activities",
        json={
            "org_id": org.id,
            "title": "Hardening Summit",
            "type": "GENERAL",
            "entry_mode": "REGISTERED",
            "max_participants": 30,
            "registration_open": (now - timedelta(days=1)).isoformat(),
            "registration_close": (now + timedelta(days=3)).isoformat(),
        },
        headers=pres_hdr,
    )
    assert r_host.status_code == 201
    host_id = r_host.json()["id"]

    s1_start = now + timedelta(days=5)
    s2_start = now + timedelta(days=6)
    r_s1 = await client.post(
        f"/api/activities/{host_id}/sessions",
        json={
            "session_date": s1_start.date().isoformat(),
            "start_time": s1_start.isoformat(),
            "end_time": (s1_start + timedelta(hours=2)).isoformat(),
            "location": "Room 101",
        },
        headers=pres_hdr,
    )
    r_s2 = await client.post(
        f"/api/activities/{host_id}/sessions",
        json={
            "session_date": s2_start.date().isoformat(),
            "start_time": s2_start.isoformat(),
            "end_time": (s2_start + timedelta(hours=2)).isoformat(),
            "location": "Room 102",
        },
        headers=pres_hdr,
    )
    assert r_s1.status_code == 201 and r_s2.status_code == 201
    s1_id, s2_id = r_s1.json()["id"], r_s2.json()["id"]

    # I2: link_role rejects standalone activity that already has stamp rules
    r_link_stamp = await client.post(
        f"/api/activities/{host_id}/roles/link",
        json={"child_activity_id": solo_id, "role_label": "Blocked Stamp Role"},
        headers=pres_hdr,
    )
    assert r_link_stamp.status_code == 400
    assert "stamp rules" in r_link_stamp.json()["message"].lower()

    # I3: create_role enforces V2 registration window & waitlist invariants
    r_bad_win = await client.post(
        f"/api/activities/{host_id}/roles",
        json={
            "role_label": "Bad Window",
            "entry_mode": "REGISTERED",
            "registration_mode": "INDIVIDUAL",
            "max_participants": 10,
            "registration_open": (now + timedelta(days=3)).isoformat(),
            "registration_close": (now + timedelta(days=2)).isoformat(),
        },
        headers=pres_hdr,
    )
    assert r_bad_win.status_code == 400

    r_bad_wl = await client.post(
        f"/api/activities/{host_id}/roles",
        json={
            "role_label": "Bad Waitlist",
            "entry_mode": "REGISTERED",
            "registration_mode": "INDIVIDUAL",
            "max_participants": 10,
            "has_waitlist": False,
            "waitlist_max": 5,
        },
        headers=pres_hdr,
    )
    assert r_bad_wl.status_code == 400

    # B7: Create Role A restricted to [s2] (narrows s1 -> applies_to_all_roles=False)
    r_role_a = await client.post(
        f"/api/activities/{host_id}/roles",
        json={
            "role_label": "Audience",
            "host_role_label": "Participant",
            "entry_mode": "REGISTERED",
            "registration_mode": "INDIVIDUAL",
            "max_participants": 50,
            "registration_open": (now - timedelta(days=1)).isoformat(),
            "registration_close": (now + timedelta(days=3)).isoformat(),
            "eligible_session_ids": [s2_id],
        },
        headers=pres_hdr,
    )
    assert r_role_a.status_code == 201
    role_a_id = r_role_a.json()["id"]
    assert [s["id"] for s in r_role_a.json()["sessions"]] == [s2_id]

    # Now create Role B with eligible_session_ids=None -> MUST be eligible for BOTH s1 and s2!
    r_role_b = await client.post(
        f"/api/activities/{host_id}/roles",
        json={
            "role_label": "Volunteer",
            "entry_mode": "REGISTERED",
            "registration_mode": "INDIVIDUAL",
            "max_participants": 20,
            "registration_open": (now - timedelta(days=1)).isoformat(),
            "registration_close": (now + timedelta(days=3)).isoformat(),
        },
        headers=pres_hdr,
    )
    assert r_role_b.status_code == 201
    role_b_id = r_role_b.json()["id"]
    assert [s["id"] for s in r_role_b.json()["sessions"]] == [s1_id, s2_id]

    # I1: Child ID passed as host_id path parameter MUST be rejected across create/unlink/set_session_roles
    r_child_create = await client.post(
        f"/api/activities/{role_a_id}/roles",
        json={"role_label": "Illegal Nested", "entry_mode": "WALK_IN"},
        headers=pres_hdr,
    )
    assert r_child_create.status_code == 400
    assert r_child_create.json()["details"]["error_code"] == "CHILD_SESSIONS_MANAGED_ON_HOST"

    r_child_unlink = await client.delete(
        f"/api/activities/{role_a_id}/roles/{role_b_id}/link",
        headers=pres_hdr,
    )
    assert r_child_unlink.status_code == 400
    assert r_child_unlink.json()["details"]["error_code"] == "CHILD_SESSIONS_MANAGED_ON_HOST"

    r_child_sroles = await client.put(
        f"/api/activities/{role_a_id}/sessions/{s2_id}/roles",
        json={"applies_to_all_roles": True, "activity_ids": []},
        headers=pres_hdr,
    )
    assert r_child_sroles.status_code == 400
    assert r_child_sroles.json()["details"]["error_code"] == "CHILD_SESSIONS_MANAGED_ON_HOST"

    # Restrict s2 exclusively to Role B (DRAFT), then unlink Role B -> s2 must reset to applies_to_all_roles=True!
    r_only_b = await client.put(
        f"/api/activities/{host_id}/sessions/{s2_id}/roles",
        json={"applies_to_all_roles": False, "activity_ids": [role_b_id]},
        headers=pres_hdr,
    )
    assert r_only_b.status_code == 200
    assert r_only_b.json()["applies_to_all_roles"] is False
    assert r_only_b.json()["eligible_activity_ids"] == [role_b_id]

    # Verify cluster_sessions on Host includes s2 even when Host is not eligible for s2!
    r_host_detail = await client.get(f"/api/activities/{host_id}", headers=pres_hdr)
    assert r_host_detail.status_code == 200
    assert [s["id"] for s in r_host_detail.json()["sessions"]] == [s1_id]
    assert [s["id"] for s in r_host_detail.json()["cluster_sessions"]] == [s1_id, s2_id]

    r_unlink_b = await client.delete(
        f"/api/activities/{host_id}/roles/{role_b_id}/link",
        headers=pres_hdr,
    )
    assert r_unlink_b.status_code == 200
    assert r_unlink_b.json()["host_activity_id"] == host_id
    s2_refreshed = await db_session.get(ActivitySession, s2_id)
    assert s2_refreshed is not None and s2_refreshed.applies_to_all_roles is True

    # Publish Host + Role A (Audience)
    r_pub = await client.post(
        f"/api/activities/{host_id}/publish?publish_children=true",
        headers=pres_hdr,
    )
    assert r_pub.status_code == 200

    # Blocker 1 + Minor 4: Host with >= 2 stamp rules (ALL_SESSIONS + PER_SESSION) and >= 1 student
    host_stamp_student = await create_student(db_session, student_id="20269905")
    host_obj_for_stamps = await db_session.get(Activity, host_id)
    assert host_obj_for_stamps is not None
    await create_registration(db_session, student=host_stamp_student, activity=host_obj_for_stamps)
    db_session.add(
        StampRule(
            activity_id=host_id,
            name="Full Summit Stamp",
            rule_type=StampRuleType.ALL_SESSIONS,
            display_order=1,
        )
    )
    db_session.add(
        StampRule(
            activity_id=host_id,
            name="Per Session Stamp",
            rule_type=StampRuleType.PER_SESSION,
            display_order=2,
        )
    )
    await db_session.commit()

    host_stamp_elig = await AttendanceService.get_activity_stamp_eligibility(db_session, host_id)
    assert len(host_stamp_elig.stamp_rules) == 2
    assert len(host_stamp_elig.students) == 1
    assert len(host_stamp_elig.students[0].all_rules_evaluated) == 2

    # Stamp eligibility for child returns 0 rules and uses eligible Host sessions
    stamp_elig = await AttendanceService.get_activity_stamp_eligibility(db_session, role_a_id)
    assert stamp_elig.activity_id == role_a_id
    assert stamp_elig.stamp_rules == []

    # Manual organizer cancellation on Host -> BOTH Host (same role) and sibling /for-student expose cancelled_from_event=True
    db_session.add(
        ActivityRegistration(
            activity_id=host_id,
            student_id=student.id,
            status=RegistrationStatus.CANCELLED,
            cancelled_by=pres.user_id,
            cancelled_at=now,
            cancellation_reason="Removed by organizer",
        )
    )
    await db_session.commit()

    r_for_student_host = await client.get(
        f"/api/activities/{host_id}/for-student",
        headers=student_hdr,
    )
    assert r_for_student_host.status_code == 200
    rs_host = r_for_student_host.json()["registration_status"]
    assert rs_host["cancelled_from_event"] is True
    assert rs_host["actions"]["can_register"] is False

    r_for_student = await client.get(
        f"/api/activities/{role_a_id}/for-student",
        headers=student_hdr,
    )
    assert r_for_student.status_code == 200
    rs = r_for_student.json()["registration_status"]
    assert rs["cancelled_from_event"] is True
    assert rs["actions"]["can_register"] is False

    # AttendanceMarkResponse includes session_number and window_number
    vol_student = await create_student(db_session, student_id="20269903")
    attendee = await create_student(db_session, student_id="20269904")
    await create_registration(
        db_session,
        student=attendee,
        activity=await db_session.get(Activity, role_a_id),
    )
    sv = SessionVolunteer(
        session_id=s2_id,
        student_id=vol_student.id,
        assigned_by_user_id=pres.user_id,
        secret_key=generate_secret_key(),
        shift_started_at=now,
    )
    db_session.add(sv)
    w = AttendanceWindow(
        session_id=s2_id,
        window_number=2,
        attendance_mode=AttendanceMode.VOLUNTEER,
        qr_token=f"tok-{uuid4().hex}",
        opens_at=now - timedelta(minutes=5),
        closes_at=now + timedelta(minutes=30),
        is_active=True,
    )
    db_session.add(w)
    await db_session.commit()
    await db_session.refresh(sv)
    await db_session.refresh(w)

    token = generate_current_token(sv.secret_key, sv.student_id, w.id)
    mark_res = await AttendanceService.mark_attendance_volunteer(
        db_session, w.id, sv.student_id, token, attendee.id
    )
    assert mark_res.session_number == 2
    assert mark_res.window_number == 2
    assert mark_res.matched_activity_id == role_a_id
    assert mark_res.role_label == "Audience"

    # B6: Stale Redis receipt & ticket_seq on child MUST be cleared by Host cancel_activity and never override /for-student
    await fake_redis.hset(
        f"activity:{role_a_id}:participants",
        str(attendee.id),
        json.dumps({"status": "REGISTERED", "ticket_number": 1}),
    )
    await fake_redis.set(f"activity:{role_a_id}:count", "1")
    await fake_redis.set(f"activity:{role_a_id}:ticket_seq", "1")
    pres_user = await db_session.get(User, pres.user_id)
    await ActivityService.cancel_activity(
        db_session, fake_redis, host_id, reason="Cancelled for test", actor=pres_user
    )
    assert await fake_redis.exists(f"activity:{role_a_id}:participants") == 0
    assert await fake_redis.exists(f"activity:{role_a_id}:count") == 0
    assert await fake_redis.exists(f"activity:{role_a_id}:ticket_seq") == 0

    r_after_cancel = await client.get(
        f"/api/activities/{role_a_id}/for-student",
        headers=auth(attendee),
    )
    assert r_after_cancel.status_code == 200
    assert r_after_cancel.json()["registration_status"]["user_state"] == "NOT_REGISTERED"
    assert r_after_cancel.json()["registration_status"]["activity_state"] == "NOT_AVAILABLE"
    assert r_after_cancel.json()["registration_status"]["is_pending"] is False


async def test_v3_scheduler_and_v2_executor_cluster_integration(
    db_session, fake_redis, monkeypatch
):
    """Verify V3-S1B child scheduled-action reconciliation, root-first locking, V2 child publish/guards, and team child audit."""
    from app.models.scheduled_action import ScheduledAction
    from app.models.team_registration import TeamRegistrationEvent
    from app.schemas.activity import ActivityRoleCreateRequest, ActivitySessionUpdateRequest
    from app.schemas.ai_tools_v2 import (
        PublishActivityAction,
        UpdateSessionAction,
        DeleteSessionAction,
        compute_activity_facts_version,
        compute_activity_version,
        compute_scheduled_payload_hash,
    )
    from app.services.activity_cluster_service import (
        create_role,
        get_eligible_sessions,
        lock_cluster_activities_root_first,
    )
    from app.services.personal_assistant_executor import (
        ProposalExecutionError,
        execute_single_core_db_action_in_tx,
    )
    from app.services.scheduled_action_service import run_publish_non_group_effects

    monkeypatch.setattr(settings, "TEAM_REGISTRATION_ENABLED", True)
    monkeypatch.setattr(settings, "TEAM_MEMBERSHIP_GRACE_MINUTES", 60)

    org = await create_organization(db_session, name="Scheduler Cluster Org")
    pres = await create_student(db_session, student_id="20269911")
    await assign_president(db_session, student=pres, organization=org)
    pres_user = await db_session.get(User, pres.user_id)
    assert pres_user is not None

    now = datetime.now(timezone.utc)
    # Create an older standalone activity first so we can retroactively link a child with ID < host.id!
    older_child = Activity(
        org_id=org.id,
        created_by=pres.user_id,
        title="Older Standalone",
        type=ActivityType.GENERAL,
        entry_mode=ActivityEntryMode.REGISTERED,
        registration_mode=RegistrationMode.INDIVIDUAL,
        max_participants=15,
        status=ActivityStatus.DRAFT,
    )
    db_session.add(older_child)
    await db_session.flush()

    host = Activity(
        org_id=org.id,
        created_by=pres.user_id,
        title="Cluster Scheduler Host",
        role_label="Host Team",
        type=ActivityType.GENERAL,
        entry_mode=ActivityEntryMode.REGISTERED,
        registration_mode=RegistrationMode.TEAM,
        team_size_min=2,
        team_size_max=4,
        max_teams=5,
        team_grace_seconds=3600,
        registration_open=now - timedelta(days=1),
        registration_close=now + timedelta(days=3),
        status=ActivityStatus.DRAFT,
    )
    db_session.add(host)
    await db_session.flush()
    assert older_child.id < host.id

    s1 = ActivitySession(
        activity_id=host.id,
        session_number=1,
        session_date=(now + timedelta(days=5)).date(),
        start_time=now + timedelta(days=5),
        end_time=now + timedelta(days=5, hours=2),
        location="Main Hall",
    )
    db_session.add(s1)
    await db_session.commit()
    await db_session.refresh(host)
    await db_session.refresh(s1)

    # Retroactively link older_child (ID < host.id) under host
    from app.schemas.activity import ActivityRoleLinkRequest
    from app.services.activity_cluster_service import link_role

    await link_role(
        db_session,
        fake_redis,
        host_id=host.id,
        request=ActivityRoleLinkRequest(
            child_activity_id=older_child.id,
            role_label="Audience",
            host_role_label="Host Team",
        ),
    )

    # B5: lock_cluster_activities_root_first handles child.id < host.id cleanly without deadlock
    locked = await lock_cluster_activities_root_first(
        db_session, [older_child.id, host.id], org_id=org.id
    )
    assert set(locked.keys()) == {older_child.id, host.id}

    # V2 executor: rejects PublishActivityAction on child while Host is still DRAFT
    with pytest.raises(ProposalExecutionError) as exc_pub_draft:
        await execute_single_core_db_action_in_tx(
            db_session,
            caller=pres_user,
            org_id=org.id,
            action=PublishActivityAction(
                type="publish_activity",
                activity_id=older_child.id,
                expected_version="dummy",
            ),
            locked_activities=locked,
            db_now=now,
        )
    assert "Host activity must be published" in exc_pub_draft.value.message

    # V2 executor: rejects Add/Update/DeleteSessionAction on child with CHILD_SESSIONS_MANAGED_ON_HOST
    for bad_action in (
        AddSessionAction(
            type="add_session",
            activity_id=older_child.id,
            expected_version="v",
            session=SessionSpec(
                session_date=(now + timedelta(days=7)).date(),
                start_time=now + timedelta(days=7),
                end_time=now + timedelta(days=7, hours=1),
                location="Nope",
            ),
        ),
        UpdateSessionAction(
            type="update_session",
            activity_id=older_child.id,
            session_id=s1.id,
            expected_version="v",
            session=SessionSpec(
                session_date=(now + timedelta(days=7)).date(),
                start_time=now + timedelta(days=7),
                end_time=now + timedelta(days=7, hours=1),
                location="Nope",
            ),
        ),
        DeleteSessionAction(
            type="delete_session",
            activity_id=older_child.id,
            session_id=s1.id,
            expected_version="v",
        ),
    ):
        with pytest.raises(ProposalExecutionError) as exc_child_sess:
            await execute_single_core_db_action_in_tx(
                db_session,
                caller=pres_user,
                org_id=org.id,
                action=bad_action,
                locked_activities=locked,
                db_now=now,
            )
        assert exc_child_sess.value.code == "CHILD_SESSIONS_MANAGED_ON_HOST"

    # Publish Host, then publish child via V2 executor + run_publish_non_group_effects -> Redis cluster sync!
    await ActivityService.publish_activity(db_session, fake_redis, host.id)
    locked = await lock_cluster_activities_root_first(
        db_session, [older_child.id, host.id], org_id=org.id
    )
    step_res, effects = await execute_single_core_db_action_in_tx(
        db_session,
        caller=pres_user,
        org_id=org.id,
        action=PublishActivityAction(
            type="publish_activity",
            activity_id=older_child.id,
            expected_version="v",
        ),
        locked_activities=locked,
        db_now=now,
    )
    assert step_res.activity_status == "PUBLISHED"
    await db_session.commit()

    class _ReuseCtx:
        async def __aenter__(self):
            return db_session

        async def __aexit__(self, *args):
            return False

    await run_publish_non_group_effects(
        effects[0],
        redis_client=fake_redis,
        session_maker=lambda: _ReuseCtx(),
        ai_client=None,
    )
    host_cfg = await fake_redis.hgetall(f"activity:{host.id}:config")
    assert host_cfg.get("cluster_host_id") == str(host.id)

    # B4: Scheduled action linked to child role reconciles on Host session update & Host cancel!
    child_obj = await db_session.get(Activity, older_child.id)
    assert child_obj is not None
    child_sessions = await get_eligible_sessions(db_session, older_child.id, include_cancelled=True)
    assert [s.id for s in child_sessions] == [s1.id]
    payload = {"type": "post_group_notice", "conversation_ids": [str(uuid4())], "text": "Reminder"}
    sched_row = ScheduledAction(
        org_id=org.id,
        owner_user_id=pres.user_id,
        action_type="post_group_notice",
        action_payload=payload,
        payload_sha256=compute_scheduled_payload_hash(payload),
        title="Audience Reminder",
        status="pending",
        trigger_type="at_time",
        run_at=now + timedelta(days=4),
        next_attempt_at=now + timedelta(days=4),
        linked_activity_id=older_child.id,
        linked_session_id=s1.id,
        expected_activity_version=None,
        expected_facts_version=compute_activity_facts_version(child_obj, child_sessions),
    )
    db_session.add(sched_row)
    await db_session.commit()
    await db_session.refresh(sched_row)

    # Update Host session s1 -> child-linked ScheduledAction pauses stale because facts changed!
    new_s1_start = now + timedelta(days=5, hours=3)
    await ActivityService.update_session(
        db_session,
        host.id,
        s1.id,
        ActivitySessionUpdateRequest(
            session_date=new_s1_start.date(),
            start_time=new_s1_start,
            end_time=new_s1_start + timedelta(hours=2),
            location="Auditorium B",
        ),
    )
    await db_session.refresh(sched_row)
    assert sched_row.status == "paused_stale"
    assert sched_row.pause_reason == "activity_facts_changed"

    # I6: Add a TEAM child role, create a team, run Host schedule_correction -> child team gets ADMIN_SCHEDULE_CORRECTED audit event!
    team_child_detail = await create_role(
        db_session,
        fake_redis,
        host_id=host.id,
        request=ActivityRoleCreateRequest(
            role_label="Sub-Team",
            entry_mode=ActivityEntryMode.REGISTERED,
            registration_mode=RegistrationMode.TEAM,
            team_size_min=2,
            team_size_max=4,
            max_teams=3,
            registration_open=now - timedelta(days=1),
            registration_close=now + timedelta(days=3),
        ),
        created_by_user_id=pres.user_id,
    )
    team_child_id = team_child_detail.id
    await ActivityService.publish_activity(db_session, fake_redis, team_child_id)

    s_leader = await create_student(db_session, student_id="20269912")
    s_mate = await create_student(db_session, student_id="20269913")
    leader_user = await db_session.get(User, s_leader.user_id)
    team_resp = await TeamRegistrationService(db_session, leader_user).command(
        team_child_id,
        "create",
        TeamCreate(name="Audit Squad", member_student_ids=[s_leader.id, s_mate.id]),
        f"idem-{uuid4().hex}",
        path=f"/api/activities/{team_child_id}/teams",
    )

    shifted_start = now + timedelta(days=6)
    await TeamActivityCommandService(db_session, pres_user).command(
        host.id,
        "schedule_correction",
        TeamScheduleCorrection(
            operation="update",
            session_id=s1.id,
            session_date=shifted_start.date(),
            start_time=shifted_start,
            end_time=shifted_start + timedelta(hours=2),
            location="Shifted Hall",
            reason="Room conflict",
        ),
        f"idem-sc-{uuid4().hex}",
        path=f"/api/activities/{host.id}/correct-team-schedule",
    )
    child_events = list(
        (
            await db_session.exec(
                select(TeamRegistrationEvent).where(
                    TeamRegistrationEvent.activity_id == team_child_id,
                    TeamRegistrationEvent.team_id == team_resp.team_id,
                    TeamRegistrationEvent.event_type == "ADMIN_SCHEDULE_CORRECTED",
                )
            )
        ).all()
    )
    assert len(child_events) == 1
    assert child_events[0].reason == "Room conflict"

    # Cancel Host -> child-linked ScheduledAction transitions to cancelled!
    await ActivityService.cancel_activity(
        db_session, fake_redis, host.id, reason="Final cancel", actor=pres_user
    )
    await db_session.refresh(sched_row)
    assert sched_row.status == "cancelled"


async def test_phase_a_child_window_volunteer_guards_published_unlink_sync_and_link_invariants(
    db_session, fake_redis, monkeypatch
):
    """Verify Phase A child guards, published Host unlink date/schedule resync, and link_role V2 invariants."""
    from app.models.scheduled_action import ScheduledAction
    from app.schemas.activity import (
        ActivityRoleCreateRequest,
        ActivityRoleLinkRequest,
        SessionRolesUpdateRequest,
    )
    from app.schemas.ai_tools_v2 import (
        AssignSessionVolunteersAction,
        CreateAttendanceWindowAction,
        RemoveSessionVolunteerAction,
        compute_activity_facts_version,
        compute_scheduled_payload_hash,
    )
    from app.services.activity_cluster_service import (
        create_role,
        get_eligible_sessions,
        link_role,
        set_session_roles,
        unlink_role,
    )

    org = await create_organization(db_session, name="Cluster Sync Club")
    pres = await create_student(db_session, student_id="20269921")
    await assign_president(db_session, student=pres, organization=org)
    pres_user = await db_session.get(User, pres.user_id)
    assert pres_user is not None

    now = datetime.now(timezone.utc)
    host = Activity(
        org_id=org.id,
        created_by=pres.user_id,
        title="Published Unlink Event",
        type=ActivityType.GENERAL,
        entry_mode=ActivityEntryMode.REGISTERED,
        registration_mode=RegistrationMode.INDIVIDUAL,
        max_participants=30,
        registration_open=now - timedelta(days=1),
        registration_close=now + timedelta(days=2),
        status=ActivityStatus.DRAFT,
    )
    db_session.add(host)
    await db_session.flush()
    s1 = ActivitySession(
        activity_id=host.id,
        session_number=1,
        session_date=(now + timedelta(days=4)).date(),
        start_time=now + timedelta(days=4),
        end_time=now + timedelta(days=4, hours=2),
        location="Hall 1",
    )
    s2 = ActivitySession(
        activity_id=host.id,
        session_number=2,
        session_date=(now + timedelta(days=6)).date(),
        start_time=now + timedelta(days=6),
        end_time=now + timedelta(days=6, hours=2),
        location="Hall 2",
    )
    db_session.add(s1)
    db_session.add(s2)
    await db_session.commit()
    await db_session.refresh(host)
    await db_session.refresh(s1)
    await db_session.refresh(s2)

    # Create Role A (published with Host) and Role B (DRAFT)
    role_a = await create_role(
        db_session,
        fake_redis,
        host_id=host.id,
        request=ActivityRoleCreateRequest(
            role_label="Audience",
            host_role_label="Participant",
            entry_mode=ActivityEntryMode.REGISTERED,
            registration_mode=RegistrationMode.INDIVIDUAL,
            max_participants=40,
            registration_open=now - timedelta(days=1),
            registration_close=now + timedelta(days=2),
        ),
        created_by_user_id=pres.user_id,
    )
    role_b = await create_role(
        db_session,
        fake_redis,
        host_id=host.id,
        request=ActivityRoleCreateRequest(
            role_label="Performer",
            entry_mode=ActivityEntryMode.REGISTERED,
            registration_mode=RegistrationMode.INDIVIDUAL,
            max_participants=10,
        ),
        created_by_user_id=pres.user_id,
    )

    # Restrict s2 exclusively to DRAFT Role B, then publish Host + Role A (only s1 eligible)
    await set_session_roles(
        db_session,
        fake_redis,
        host_id=host.id,
        session_id=s2.id,
        request=SessionRolesUpdateRequest(applies_to_all_roles=False, activity_ids=[role_b.id]),
    )
    await ActivityService.publish_activity(db_session, fake_redis, host.id)
    await ActivityService.publish_activity(db_session, fake_redis, role_a.id)

    # Important 5: Phase A rejects window & volunteer actions targeting a child role
    vol_cand = await create_student(db_session, student_id="20269922")
    for child_action in (
        CreateAttendanceWindowAction(
            type="create_attendance_window",
            activity_id=role_a.id,
            session_id=s1.id,
            is_live=True,
            duration_minutes=15,
            attendance_mode="VOLUNTEER",
        ),
        AssignSessionVolunteersAction(
            type="assign_session_volunteers",
            activity_id=role_a.id,
            session_id=s1.id,
            student_ids=[vol_cand.id],
        ),
        RemoveSessionVolunteerAction(
            type="remove_session_volunteer",
            activity_id=role_a.id,
            session_id=s1.id,
            student_id=vol_cand.id,
        ),
    ):
        val_out = await validate_proposal_in_readonly_tx(
            db_session,
            actor=pres_user,
            request=ValidateProposalInput(org_id=org.id, actions=[child_action]),
        )
        assert val_out.valid is False
        assert any(err.code == "CHILD_SESSIONS_MANAGED_ON_HOST" for err in val_out.errors)

    # Important 2: Add scheduled action linked to sibling Role A (only s1 eligible),
    # then unlink DRAFT Role B -> s2 resets to applies_to_all_roles=True,
    # Host & Role A end_date expand to s2.end_time, and Role A's schedule reconciles!
    role_a_obj = await db_session.get(Activity, role_a.id)
    assert role_a_obj is not None
    role_a_sessions_before = await get_eligible_sessions(db_session, role_a.id, include_cancelled=True)
    assert [s.id for s in role_a_sessions_before] == [s1.id]

    payload = {"type": "post_group_notice", "conversation_ids": [str(uuid4())], "text": "Update"}
    sib_sched = ScheduledAction(
        org_id=org.id,
        owner_user_id=pres.user_id,
        action_type="post_group_notice",
        action_payload=payload,
        payload_sha256=compute_scheduled_payload_hash(payload),
        title="Audience Update",
        status="pending",
        trigger_type="at_time",
        run_at=now + timedelta(days=3),
        next_attempt_at=now + timedelta(days=3),
        linked_activity_id=role_a.id,
        linked_session_id=s1.id,
        expected_activity_version=None,
        expected_facts_version=compute_activity_facts_version(role_a_obj, role_a_sessions_before),
    )
    db_session.add(sib_sched)
    await db_session.commit()
    await db_session.refresh(sib_sched)

    await unlink_role(db_session, fake_redis, host_id=host.id, child_id=role_b.id)

    await db_session.refresh(host)
    await db_session.refresh(role_a_obj)
    await db_session.refresh(sib_sched)
    assert host.end_date == s2.end_time
    assert role_a_obj.end_date == s2.end_time
    assert sib_sched.status == "paused_stale"
    assert sib_sched.pause_reason == "activity_facts_changed"

    # Important 3: link_role enforces validate_v2_activity_invariants (e.g. registration_close after first session)
    bad_solo = Activity(
        org_id=org.id,
        created_by=pres.user_id,
        title="Late Close Solo",
        type=ActivityType.GENERAL,
        entry_mode=ActivityEntryMode.REGISTERED,
        registration_mode=RegistrationMode.INDIVIDUAL,
        max_participants=15,
        registration_open=now - timedelta(days=1),
        registration_close=now + timedelta(days=10),  # AFTER Host's first session (day 4)!
        status=ActivityStatus.DRAFT,
    )
    db_session.add(bad_solo)
    await db_session.commit()
    await db_session.refresh(bad_solo)
    with pytest.raises(ValidationError, match="Registration must close"):
        await link_role(
            db_session,
            fake_redis,
            host_id=host.id,
            request=ActivityRoleLinkRequest(
                child_activity_id=bad_solo.id,
                role_label="Late Role",
            ),
        )
