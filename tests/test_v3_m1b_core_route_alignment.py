"""Comprehensive real-PostgreSQL tests for V3-M1b:
- Full §7 H5 REST Route Alignment onto PermissionService (checklist #9, #10, #13, #14)
- Core-Authoritative V1 Group Assistant Access & instant revocation (checklist #12)
- Mid-Flight Revocation Overlay (`missing_powers`, publish-strip) & `revert_to_pending=True` (checklist #11)
- Widened `/ai-tools/v2/users/{user_id}/context` (`role="MEMBER"`, `display_title`) & `students/search` tightening
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import httpx
from pydantic import SecretStr
import pytest
import pytest_asyncio
from sqlmodel.ext.asyncio.session import AsyncSession

from app.ai.client import AIEngineClient
from app.ai.keyring import serialize_public_key_spki_pem
from app.ai.runtime import get_optional_ai_client, init_ai_runtime, reset_ai_runtime
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.messaging.engine_client import MessagingEngineClient
from app.messaging.keyring import serialize_private_key_pkcs8_pem
from app.messaging.runtime import (
    get_engine_client,
    get_messaging_minter,
    reset_messaging_runtime,
)
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    ActivityType,
    AttendanceMode,
    Department,
    OrgRole,
    RegistrationStatus,
    SessionStatus,
    UserType,
)
from app.models.organization import Organization
from app.models.organization_power_grant import OrganizationPowerGrant
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.schemas.ai_tools_v2 import (
    compute_activity_version,
    compute_proposal_content_hash,
)
from app.services.ai_assistant_service import reset_draft_reply_rate_limit
from app.services.permission_service import (
    POWER_ACTIVITY_CREATE,
    POWER_ACTIVITY_EDIT,
    POWER_ACTIVITY_PUBLISH,
    POWER_ACTIVITY_READ_INTERNAL,
    POWER_ATTENDANCE_MANAGE,
    POWER_ATTENDANCE_READ_STATS,
    POWER_GROUP_ASSISTANT_MANAGE,
    POWER_PERSONAL_ASSISTANT_USE,
    POWER_REGISTRATION_READ,
    POWER_REGISTRATION_REVIEW,
    POWER_VOLUNTEER_MANAGE,
)
from app.services.power_catalog import POWER_PRESETS
from tests.test_ai.test_ai_tools_api import _mint_ai_jwt, ai_tools_env  # noqa: F401
from tests.test_ai.test_m4_draft_recheck_sweep import m4_env  # noqa: F401
from tests.test_ai.test_v2_personal_assistant_and_concurrency import V2FakeAIEngine
from tests.test_messaging.test_messaging_api import FakeMessagingEngine


def _auth(user: User, student: Student | None = None) -> dict[str, str]:
    payload: dict[str, object] = {"sub": user.id}
    if student is not None and student.id is not None:
        payload["student_id"] = student.id
    return {"Authorization": f"Bearer {create_access_token(payload)}"}


async def _mk_user(
    session: AsyncSession,
    *,
    name: str,
    email: str | None = None,
    user_type: UserType = UserType.STUDENT,
    university_id: str | None = None,
    department: Department = Department.CST,
    year: int = 3,
    is_active: bool = True,
) -> tuple[User, Student | None]:
    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        email=email or f"{uid[:8]}@nuist.edu.cn",
        password_hash=hash_password("Pass1234!"),
        name=name,
        user_type=user_type,
        is_active=is_active,
    )
    session.add(user)
    await session.flush()
    student = None
    if user_type == UserType.STUDENT:
        student = Student(
            user_id=uid,
            student_id=university_id or f"STU-{uid[:8]}",
            department=department,
            year=year,
        )
        session.add(student)
        await session.flush()
    return user, student


async def _grant_member(
    session: AsyncSession,
    *,
    org_id: int,
    student_id: int,
    powers: list[str] | tuple[str, ...],
    granted_by: str,
    display_title: str | None = None,
) -> None:
    session.add(
        OrganizationRole(
            student_id=student_id,
            org_id=org_id,
            role=OrgRole.MEMBER,
            is_active=True,
            display_title=display_title,
        )
    )
    for power in powers:
        session.add(
            OrganizationPowerGrant(
                org_id=org_id,
                student_id=student_id,
                power=power,
                granted_by=granted_by,
            )
        )
    await session.flush()


@pytest_asyncio.fixture
async def v3_v2_env(monkeypatch):
    """V2 Personal Assistant + AI Tools fake runtime yielding `(fake_msg, fake_ai, ai_priv)`."""
    msg_priv = Ed25519PrivateKey.generate()
    core_priv = Ed25519PrivateKey.generate()
    ai_priv = Ed25519PrivateKey.generate()

    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "MESSAGING_APP_ID", "campusly")
    monkeypatch.setattr(settings, "MESSAGING_TOKEN_ISSUER", "campusly-core-test")
    monkeypatch.setattr(settings, "MESSAGING_SERVICE_SUB", "cams-core")
    monkeypatch.setattr(settings, "MESSAGING_ENGINE_HTTP_URL", "http://engine.test")
    monkeypatch.setattr(settings, "MESSAGING_PUBLIC_HTTP_URL", "http://engine.test")
    monkeypatch.setattr(settings, "MESSAGING_PUBLIC_WS_URL", "ws://engine.test/v1/ws")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KID", "msg-v3m1b-k1")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KEY_FILE", None)
    monkeypatch.setattr(
        settings,
        "MESSAGING_SIGNING_KEY_PEM",
        SecretStr(serialize_private_key_pkcs8_pem(msg_priv).decode("utf-8")),
    )
    monkeypatch.setattr(settings, "AI_ENGINE_ENABLED", True)
    monkeypatch.setattr(settings, "AI_ENGINE_HTTP_URL", "http://ai-engine.test")
    monkeypatch.setattr(settings, "AI_CORE_JWT_ISSUER", "campusly-core")
    monkeypatch.setattr(settings, "AI_CORE_SIGNING_KID", "core-v3m1b-k1")
    monkeypatch.setattr(settings, "AI_CORE_SIGNING_KEY_FILE", None)
    monkeypatch.setattr(
        settings,
        "AI_CORE_SIGNING_KEY_PEM",
        SecretStr(serialize_private_key_pkcs8_pem(core_priv).decode("utf-8")),
    )
    monkeypatch.setattr(settings, "AI_TOOLS_JWT_ISSUER", "campusly-ai")
    monkeypatch.setattr(settings, "AI_TOOLS_PUBLIC_KEYS_DIR", None)
    monkeypatch.setattr(
        settings,
        "AI_TOOLS_PUBLIC_KEYS_JSON",
        json.dumps({"ai-test-k1": serialize_public_key_spki_pem(ai_priv).decode("utf-8")}),
    )
    reset_messaging_runtime()
    reset_ai_runtime()

    fake_msg = FakeMessagingEngine(
        public_key=msg_priv.public_key(),
        kid="msg-v3m1b-k1",
        app_id="campusly",
        issuer="campusly-core-test",
    )
    fake_ai = V2FakeAIEngine(
        public_key=core_priv.public_key(),
        kid="core-v3m1b-k1",
        issuer="campusly-core",
    )
    msg_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_msg.handle))
    ai_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_ai.handle))
    msg_client = MessagingEngineClient(
        base_url="http://engine.test",
        minter=get_messaging_minter(),
        http_client=msg_http,
    )
    ai_minter, _, _ = init_ai_runtime(settings)
    ai_client = AIEngineClient(
        base_url="http://ai-engine.test",
        minter=ai_minter,
        http_client=ai_http,
    )
    app.dependency_overrides[get_engine_client] = lambda: msg_client
    app.dependency_overrides[get_optional_ai_client] = lambda: ai_client
    try:
        yield fake_msg, fake_ai, ai_priv
    finally:
        app.dependency_overrides.pop(get_engine_client, None)
        app.dependency_overrides.pop(get_optional_ai_client, None)
        await msg_http.aclose()
        await ai_http.aclose()
        reset_ai_runtime()
        reset_messaging_runtime()


# =============================================================================
# 1. Checklist #13: Draft Leak Prevention, reviewer_emails Redaction & check-eligibility Fix
# =============================================================================


async def test_draft_leak_reviewer_redaction_and_check_eligibility_auth_fix(
    client, db_session, admin_user
):
    org_a = Organization(name="Org Alpha", created_by=admin_user.id, is_active=True)
    org_b = Organization(name="Org Beta", created_by=admin_user.id, is_active=True)
    db_session.add_all([org_a, org_b])
    await db_session.flush()
    assert org_a.id and org_b.id

    pres_a, pres_a_stu = await _mk_user(db_session, name="Pres Alpha")
    reader_a, reader_a_stu = await _mk_user(db_session, name="Internal Reader")
    reg_reader_a, reg_reader_a_stu = await _mk_user(db_session, name="Reg Reader")
    att_stats_a, att_stats_a_stu = await _mk_user(db_session, name="Stats Viewer")
    editor_a, editor_a_stu = await _mk_user(db_session, name="Activity Editor")
    reviewer_ext, reviewer_ext_stu = await _mk_user(
        db_session, name="External Reviewer", email="Trainer.Lead@nuist.edu.cn"
    )
    foreign_pres, foreign_pres_stu = await _mk_user(db_session, name="Foreign Pres")
    plain_stu_user, plain_stu = await _mk_user(
        db_session, name="Plain Student", university_id="STU-ELIG-001"
    )
    assert (
        pres_a_stu
        and reader_a_stu
        and reg_reader_a_stu
        and att_stats_a_stu
        and editor_a_stu
        and reviewer_ext_stu
        and foreign_pres_stu
        and plain_stu
    )

    db_session.add_all(
        [
            OrganizationRole(
                student_id=pres_a_stu.id,
                org_id=org_a.id,
                role=OrgRole.PRESIDENT,
                is_active=True,
            ),
            OrganizationRole(
                student_id=foreign_pres_stu.id,
                org_id=org_b.id,
                role=OrgRole.PRESIDENT,
                is_active=True,
            ),
        ]
    )
    await _grant_member(
        db_session,
        org_id=org_a.id,
        student_id=reader_a_stu.id,
        powers=[POWER_ACTIVITY_READ_INTERNAL],
        granted_by=pres_a.id,
    )
    await _grant_member(
        db_session,
        org_id=org_a.id,
        student_id=reg_reader_a_stu.id,
        powers=[POWER_REGISTRATION_READ],
        granted_by=pres_a.id,
    )
    await _grant_member(
        db_session,
        org_id=org_a.id,
        student_id=att_stats_a_stu.id,
        powers=[POWER_ATTENDANCE_READ_STATS],
        granted_by=pres_a.id,
    )
    await _grant_member(
        db_session,
        org_id=org_a.id,
        student_id=editor_a_stu.id,
        powers=[POWER_ACTIVITY_EDIT],
        granted_by=pres_a.id,
    )

    now = datetime.now(timezone.utc)
    pub_act = Activity(
        org_id=org_a.id,
        created_by=pres_a.id,
        title="Public Summit",
        type=ActivityType.WORKSHOP,
        entry_mode=ActivityEntryMode.REGISTERED,
        status=ActivityStatus.PUBLISHED,
        reviewer_emails=["trainer.lead@nuist.edu.cn"],
        start_date=now + timedelta(days=5),
        end_date=now + timedelta(days=5, hours=2),
    )
    walkin_act = Activity(
        org_id=org_a.id,
        created_by=pres_a.id,
        title="Walk-in Fair",
        type=ActivityType.SEMINAR,
        entry_mode=ActivityEntryMode.WALK_IN,
        status=ActivityStatus.PUBLISHED,
        start_date=now + timedelta(days=6),
        end_date=now + timedelta(days=6, hours=2),
    )
    draft_act = Activity(
        org_id=org_a.id,
        created_by=pres_a.id,
        title="Secret Draft",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.DRAFT,
        reviewer_emails=["trainer.lead@nuist.edu.cn"],
    )
    cancelled_act = Activity(
        org_id=org_a.id,
        created_by=pres_a.id,
        title="Cancelled Event",
        type=ActivityType.SEMINAR,
        status=ActivityStatus.CANCELLED,
    )
    archived_act = Activity(
        org_id=org_a.id,
        created_by=pres_a.id,
        title="Archived Event",
        type=ActivityType.SEMINAR,
        status=ActivityStatus.ARCHIVED,
    )
    db_session.add_all([pub_act, walkin_act, draft_act, cancelled_act, archived_act])
    await db_session.flush()
    assert pub_act.id and walkin_act.id and draft_act.id and cancelled_act.id and archived_act.id

    # --- GET /api/activities (public vs non-public + reviewer_emails redaction) ---
    r_pub = await client.get(
        f"/api/activities?org_id={org_a.id}", headers=_auth(plain_stu_user, plain_stu)
    )
    assert r_pub.status_code == 200, r_pub.text
    pub_by_id = {a["id"]: a for a in r_pub.json()}
    assert pub_act.id in pub_by_id
    assert pub_by_id[pub_act.id]["reviewer_emails"] == []  # Redacted for plain student!

    # Reviewer themselves sees reviewer_emails on public list/detail
    r_pub_rev = await client.get(
        f"/api/activities?org_id={org_a.id}", headers=_auth(reviewer_ext, reviewer_ext_stu)
    )
    assert r_pub_rev.status_code == 200
    rev_by_id = {a["id"]: a for a in r_pub_rev.json()}
    assert rev_by_id[pub_act.id]["reviewer_emails"] == ["trainer.lead@nuist.edu.cn"]

    # Non-public statuses require org_id (unless ADMIN) + activity.read_internal
    for non_pub_status in ("DRAFT", "CANCELLED", "ARCHIVED"):
        r_plain_no_org = await client.get(
            f"/api/activities?status={non_pub_status}",
            headers=_auth(plain_stu_user, plain_stu),
        )
        assert r_plain_no_org.status_code == 403

        r_plain_with_org = await client.get(
            f"/api/activities?status={non_pub_status}&org_id={org_a.id}",
            headers=_auth(plain_stu_user, plain_stu),
        )
        assert r_plain_with_org.status_code == 403

        r_foreign = await client.get(
            f"/api/activities?status={non_pub_status}&org_id={org_a.id}",
            headers=_auth(foreign_pres, foreign_pres_stu),
        )
        assert r_foreign.status_code == 403

        # Even authorized member MUST supply org_id
        r_reader_no_org = await client.get(
            f"/api/activities?status={non_pub_status}",
            headers=_auth(reader_a, reader_a_stu),
        )
        assert r_reader_no_org.status_code == 403

        # Authorized member WITH org_id succeeds
        r_reader_ok = await client.get(
            f"/api/activities?status={non_pub_status}&org_id={org_a.id}",
            headers=_auth(reader_a, reader_a_stu),
        )
        assert r_reader_ok.status_code == 200, r_reader_ok.text
        assert len(r_reader_ok.json()) == 1

        # ADMIN succeeds even without org_id
        r_admin_ok = await client.get(
            f"/api/activities?status={non_pub_status}",
            headers=_auth(admin_user),
        )
        assert r_admin_ok.status_code == 200

    # --- GET /api/activities/{id} (draft leak & reviewer_emails redaction) ---
    r_det_plain = await client.get(
        f"/api/activities/{pub_act.id}", headers=_auth(plain_stu_user, plain_stu)
    )
    assert r_det_plain.status_code == 200
    assert r_det_plain.json()["reviewer_emails"] == []

    for caller, stu in (
        (reader_a, reader_a_stu),
        (reg_reader_a, reg_reader_a_stu),
        (reviewer_ext, reviewer_ext_stu),
        (pres_a, pres_a_stu),
        (admin_user, None),
    ):
        r_det_vis = await client.get(
            f"/api/activities/{pub_act.id}", headers=_auth(caller, stu)
        )
        assert r_det_vis.status_code == 200
        assert r_det_vis.json()["reviewer_emails"] == ["trainer.lead@nuist.edu.cn"]

    # Non-public detail blocked for plain student, external reviewer, and foreign president
    for non_pub_act in (draft_act, cancelled_act, archived_act):
        for denied_u, denied_s in (
            (plain_stu_user, plain_stu),
            (reviewer_ext, reviewer_ext_stu),
            (foreign_pres, foreign_pres_stu),
        ):
            r_den = await client.get(
                f"/api/activities/{non_pub_act.id}", headers=_auth(denied_u, denied_s)
            )
            assert r_den.status_code == 403, f"Expected 403 on {non_pub_act.status} for {denied_u.name}"

        r_ok = await client.get(
            f"/api/activities/{non_pub_act.id}", headers=_auth(reader_a, reader_a_stu)
        )
        assert r_ok.status_code == 200

    # --- POST /api/activities/{id}/check-eligibility (BOTH REGISTERED & WALK_IN protected) ---
    csv_bytes = b"Student ID,Score\nSTU-ELIG-001,92\n"
    for target_act in (pub_act, walkin_act):
        # Plain student, foreign president, and activity.read_internal-only member ALL denied 403
        for denied_u, denied_s in (
            (plain_stu_user, plain_stu),
            (foreign_pres, foreign_pres_stu),
            (reader_a, reader_a_stu),
            (reg_reader_a, reg_reader_a_stu),
        ):
            r_ce_den = await client.post(
                f"/api/activities/{target_act.id}/check-eligibility",
                headers=_auth(denied_u, denied_s),
                files={"file": ("scores.csv", csv_bytes, "text/csv")},
            )
            assert r_ce_den.status_code == 403, (
                f"Expected 403 on check-eligibility ({target_act.entry_mode}) for {denied_u.name}, "
                f"got {r_ce_den.status_code}: {r_ce_den.text}"
            )

        # attendance.read_stats AND activity.edit members BOTH allowed (200)
        for allowed_u, allowed_s in (
            (att_stats_a, att_stats_a_stu),
            (editor_a, editor_a_stu),
            (pres_a, pres_a_stu),
            (admin_user, None),
        ):
            r_ce_ok = await client.post(
                f"/api/activities/{target_act.id}/check-eligibility",
                headers=_auth(allowed_u, allowed_s),
                files={"file": ("scores.csv", csv_bytes, "text/csv")},
            )
            assert r_ce_ok.status_code == 200, r_ce_ok.text


# =============================================================================
# 2. Checklist #9: Activity Drafter H5 Routes & Publish Isolation
# =============================================================================


async def test_activity_drafter_h5_routes_and_publish_isolation(
    client, db_session, admin_user, ai_tools_env
):
    _fake_engine, ai_priv, _msg_pub = ai_tools_env
    org = Organization(name="Drafter Org", created_by=admin_user.id, is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_user(db_session, name="Drafter Org Pres")
    drafter, drafter_stu = await _mk_user(db_session, name="Activity Drafter")
    publisher, publisher_stu = await _mk_user(db_session, name="Activity Publisher")
    reg_stu_user, reg_stu = await _mk_user(db_session, name="Registered Student")
    assert pres_stu and drafter_stu and publisher_stu and reg_stu

    db_session.add(
        OrganizationRole(
            student_id=pres_stu.id, org_id=org.id, role=OrgRole.PRESIDENT, is_active=True
        )
    )
    await _grant_member(
        db_session,
        org_id=org.id,
        student_id=drafter_stu.id,
        powers=POWER_PRESETS["activity_drafter"].direct_powers,
        granted_by=pres.id,
        display_title="Activity Drafter",
    )
    await _grant_member(
        db_session,
        org_id=org.id,
        student_id=publisher_stu.id,
        powers=[POWER_ACTIVITY_PUBLISH],
        granted_by=pres.id,
        display_title="Publisher",
    )

    now = datetime.now(timezone.utc)
    sess_date = (now + timedelta(days=10)).date()
    sess_start = datetime(
        sess_date.year, sess_date.month, sess_date.day, 9, 0, tzinfo=timezone.utc
    )
    sess_end = sess_start + timedelta(hours=2)

    # 1. Drafter validates create_activity_bundle via /ai-tools/v2/proposals/validate -> draft-only!
    val_tok = _mint_ai_jwt(ai_priv, scope="proposals:validate")
    r_val = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": drafter.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "create_activity_bundle",
                    "title": "AI Draft Workshop",
                    "activity_type": "WORKSHOP",
                    "sessions": [
                        {
                            "session_date": sess_date.isoformat(),
                            "start_time": sess_start.isoformat(),
                            "end_time": sess_end.isoformat(),
                            "location": "B201",
                        }
                    ],
                }
            ],
        },
    )
    assert r_val.status_code == 200, r_val.text
    val_body = r_val.json()
    assert val_body["valid"] is True
    assert val_body["allowed_variants"] == ["draft"]
    assert any("activity.publish" in b for b in val_body["publish_blockers"])

    # 2. Drafter creates DRAFT via H5 POST /api/activities
    r_create = await client.post(
        "/api/activities",
        headers=_auth(drafter, drafter_stu),
        json={
            "org_id": org.id,
            "title": "Drafted By Member",
            "description": "Initial draft",
            "type": "WORKSHOP",
            "max_participants": 40,
            "registration_open": (now + timedelta(days=1)).isoformat(),
            "registration_close": (now + timedelta(days=7)).isoformat(),
        },
    )
    assert r_create.status_code == 201, r_create.text
    act_id = r_create.json()["id"]

    # Publisher CANNOT create activities (403)
    r_pub_create = await client.post(
        "/api/activities",
        headers=_auth(publisher, publisher_stu),
        json={"org_id": org.id, "title": "Denied Create", "type": "WORKSHOP"},
    )
    assert r_pub_create.status_code == 403

    # 3. Drafter reads draft, patches activity, adds/updates/deletes sessions, updates reviewers & reg settings
    assert (
        await client.get(f"/api/activities/{act_id}", headers=_auth(drafter, drafter_stu))
    ).status_code == 200
    assert (
        await client.patch(
            f"/api/activities/{act_id}",
            headers=_auth(drafter, drafter_stu),
            json={"description": "Edited by drafter"},
        )
    ).status_code == 200

    r_s1 = await client.post(
        f"/api/activities/{act_id}/sessions",
        headers=_auth(drafter, drafter_stu),
        json={
            "session_date": sess_date.isoformat(),
            "start_time": sess_start.isoformat(),
            "end_time": sess_end.isoformat(),
            "location": "Room 101",
        },
    )
    assert r_s1.status_code == 201, r_s1.text
    s1_id = r_s1.json()["id"]

    r_s2 = await client.post(
        f"/api/activities/{act_id}/sessions",
        headers=_auth(drafter, drafter_stu),
        json={
            "session_date": (sess_date + timedelta(days=1)).isoformat(),
            "start_time": (sess_start + timedelta(days=1)).isoformat(),
            "end_time": (sess_end + timedelta(days=1)).isoformat(),
            "location": "Room 102",
        },
    )
    assert r_s2.status_code == 201, r_s2.text
    s2_id = r_s2.json()["id"]

    assert (
        await client.patch(
            f"/api/activities/{act_id}/sessions/{s1_id}",
            headers=_auth(drafter, drafter_stu),
            json={
                "session_date": sess_date.isoformat(),
                "start_time": sess_start.isoformat(),
                "end_time": (sess_end + timedelta(minutes=30)).isoformat(),
                "location": "Room 105",
            },
        )
    ).status_code == 200
    assert (
        await client.delete(
            f"/api/activities/{act_id}/sessions/{s2_id}",
            headers=_auth(drafter, drafter_stu),
        )
    ).status_code == 200

    assert (
        await client.patch(
            f"/api/activities/{act_id}/reviewers",
            headers=_auth(drafter, drafter_stu),
            json={"reviewer_emails": ["reviewer@nuist.edu.cn"]},
        )
    ).status_code == 200
    assert (
        await client.patch(
            f"/api/activities/{act_id}/registration-close",
            headers=_auth(drafter, drafter_stu),
            json={"registration_close": (now + timedelta(days=6)).isoformat()},
        )
    ).status_code == 200
    assert (
        await client.patch(
            f"/api/activities/{act_id}/registration-settings",
            headers=_auth(drafter, drafter_stu),
            json={"registration_mode": "INDIVIDUAL", "max_participants": 55},
        )
    ).status_code == 200

    # 4. Drafter CANNOT publish, view registrations, manage attendance, search students, or call out-of-scope President routes
    assert (
        await client.patch(
            f"/api/activities/{act_id}/publish", headers=_auth(drafter, drafter_stu)
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/activities/{act_id}/registrations", headers=_auth(drafter, drafter_stu)
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/attendance/sessions/{s1_id}/windows",
            headers=_auth(drafter, drafter_stu),
            json={
                "opens_at": (sess_start + timedelta(minutes=10)).isoformat(),
                "closes_at": (sess_start + timedelta(minutes=40)).isoformat(),
            },
        )
    ).status_code == 403
    assert (
        await client.get(
            "/api/students/search",
            params={"q": "Drafter"},
            headers=_auth(drafter, drafter_stu),
        )
    ).status_code == 403

    # 5. Publisher CAN publish the draft (200), but CANNOT edit sessions (403)
    assert (
        await client.patch(
            f"/api/activities/{act_id}/sessions/{s1_id}",
            headers=_auth(publisher, publisher_stu),
            json={
                "session_date": sess_date.isoformat(),
                "start_time": sess_start.isoformat(),
                "end_time": sess_end.isoformat(),
                "location": "Denied",
            },
        )
    ).status_code == 403
    r_pub = await client.patch(
        f"/api/activities/{act_id}/publish", headers=_auth(publisher, publisher_stu)
    )
    assert r_pub.status_code == 200, r_pub.text
    assert r_pub.json()["status"] == "PUBLISHED"

    # 6. Out-of-scope President-only routes remain 403 for Drafter (member-invite, cancel-registration, special-checks)
    db_session.add(
        ActivityRegistration(
            activity_id=act_id,
            student_id=reg_stu.id,
            status=RegistrationStatus.REGISTERED,
        )
    )
    await db_session.flush()
    assert (
        await client.post(
            f"/api/activities/{act_id}/member-invite",
            headers=_auth(drafter, drafter_stu),
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/activities/{act_id}/registrations/{reg_stu.id}/cancel",
            headers=_auth(drafter, drafter_stu),
            json={"reason": "Should fail"},
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/activities/{act_id}/special-checks/window/open",
            headers=_auth(drafter, drafter_stu),
        )
    ).status_code == 403


# =============================================================================
# 3. Checklist #10 & #14: Event Ops, Applications Reviewer, Granular Isolation,
#    students/search Tightening, and reviewer_emails Additive Union
# =============================================================================


async def test_event_ops_reviewer_granular_powers_students_search_and_reviewer_union(
    client, db_session, admin_user, ai_tools_env
):
    _fake_engine, ai_priv, _msg_pub = ai_tools_env
    org = Organization(name="Ops Org", created_by=admin_user.id, is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_user(db_session, name="Ops Pres")
    acting, acting_stu = await _mk_user(db_session, name="Ops Acting")
    event_ops, event_ops_stu = await _mk_user(db_session, name="Event Ops Member")
    app_rev, app_rev_stu = await _mk_user(db_session, name="Apps Reviewer Member")
    stats_only, stats_only_stu = await _mk_user(db_session, name="Stats Only Member")
    att_only, att_only_stu = await _mk_user(db_session, name="Attendance Only Member")
    vol_only, vol_only_stu = await _mk_user(db_session, name="Volunteer Only Member")
    reg_read_only, reg_read_only_stu = await _mk_user(db_session, name="Reg Read Only")
    ext_reviewer, ext_reviewer_stu = await _mk_user(
        db_session, name="External Guest Reviewer", email="ext.reviewer@nuist.edu.cn"
    )
    plain, plain_stu = await _mk_user(db_session, name="Plain Search Target", university_id="STU-TARGET-99")
    applicant1, applicant1_stu = await _mk_user(db_session, name="Applicant One")
    applicant2, applicant2_stu = await _mk_user(db_session, name="Applicant Two")
    assert (
        pres_stu
        and acting_stu
        and event_ops_stu
        and app_rev_stu
        and stats_only_stu
        and att_only_stu
        and vol_only_stu
        and reg_read_only_stu
        and ext_reviewer_stu
        and plain_stu
        and applicant1_stu
        and applicant2_stu
    )

    db_session.add_all(
        [
            OrganizationRole(
                student_id=pres_stu.id,
                org_id=org.id,
                role=OrgRole.PRESIDENT,
                is_acting=False,
                is_active=True,
            ),
            OrganizationRole(
                student_id=acting_stu.id,
                org_id=org.id,
                role=OrgRole.PRESIDENT,
                is_acting=True,
                is_active=True,
            ),
        ]
    )
    await _grant_member(
        db_session,
        org_id=org.id,
        student_id=event_ops_stu.id,
        powers=POWER_PRESETS["event_ops"].direct_powers,
        granted_by=pres.id,
        display_title="Event Ops",
    )
    await _grant_member(
        db_session,
        org_id=org.id,
        student_id=app_rev_stu.id,
        powers=POWER_PRESETS["applications_reviewer"].direct_powers,
        granted_by=pres.id,
        display_title="Applications Reviewer",
    )
    await _grant_member(
        db_session,
        org_id=org.id,
        student_id=stats_only_stu.id,
        powers=[POWER_ATTENDANCE_READ_STATS],
        granted_by=pres.id,
    )
    await _grant_member(
        db_session,
        org_id=org.id,
        student_id=att_only_stu.id,
        powers=[POWER_ATTENDANCE_MANAGE],
        granted_by=pres.id,
    )
    await _grant_member(
        db_session,
        org_id=org.id,
        student_id=vol_only_stu.id,
        powers=[POWER_VOLUNTEER_MANAGE],
        granted_by=pres.id,
    )
    await _grant_member(
        db_session,
        org_id=org.id,
        student_id=reg_read_only_stu.id,
        powers=[POWER_REGISTRATION_READ],
        granted_by=pres.id,
    )

    now = datetime.now(timezone.utc)
    sess_date = (now + timedelta(days=5)).date()
    sess_start = datetime(
        sess_date.year, sess_date.month, sess_date.day, 10, 0, tzinfo=timezone.utc
    )
    sess_end = sess_start + timedelta(hours=3)
    activity = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Ops Summit",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
        requires_approval=True,
        reviewer_emails=["ext.reviewer@nuist.edu.cn"],
        start_date=sess_start,
        end_date=sess_end,
    )
    db_session.add(activity)
    await db_session.flush()
    assert activity.id

    act_session = ActivitySession(
        activity_id=activity.id,
        session_number=1,
        session_date=sess_date,
        start_time=sess_start,
        end_time=sess_end,
        location="Hall A",
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(act_session)
    await db_session.flush()
    assert act_session.id

    reg_registered = ActivityRegistration(
        activity_id=activity.id,
        student_id=plain_stu.id,
        status=RegistrationStatus.REGISTERED,
    )
    reg_pending_1 = ActivityRegistration(
        activity_id=activity.id,
        student_id=applicant1_stu.id,
        status=RegistrationStatus.PENDING_APPROVAL,
    )
    reg_pending_2 = ActivityRegistration(
        activity_id=activity.id,
        student_id=applicant2_stu.id,
        status=RegistrationStatus.PENDING_APPROVAL,
    )
    db_session.add_all([reg_registered, reg_pending_1, reg_pending_2])
    await db_session.flush()
    assert reg_pending_1.id and reg_pending_2.id

    # --- Event Ops full H5 workflow ---
    assert (
        await client.get(
            f"/api/activities/{activity.id}/registrations",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    # Event Ops CANNOT review applications (only holds registration.read, not registration.review)
    assert (
        await client.post(
            f"/api/activities/{activity.id}/registrations/{reg_pending_1.id}/review",
            headers=_auth(event_ops, event_ops_stu),
            json={"is_approved": True},
        )
    ).status_code == 403

    r_win = await client.post(
        f"/api/attendance/sessions/{act_session.id}/windows",
        headers=_auth(event_ops, event_ops_stu),
        json={
            "opens_at": (sess_start + timedelta(minutes=15)).isoformat(),
            "closes_at": (sess_start + timedelta(minutes=45)).isoformat(),
        },
    )
    assert r_win.status_code == 201, r_win.text
    win_id = r_win.json()["id"]

    assert (
        await client.get(
            f"/api/attendance/sessions/{act_session.id}/windows",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/attendance/windows/{win_id}",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/attendance/windows/{win_id}/deactivate",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/attendance/windows/{win_id}/activate",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/attendance/windows/{win_id}/extend",
            headers=_auth(event_ops, event_ops_stu),
            json={"additional_minutes": 10},
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/attendance/activities/{activity.id}/windows/{win_id}/stats",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/attendance/activities/{activity.id}/sessions/{act_session.id}/stats",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/activities/{activity.id}/students/{plain_stu.id}/progress",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/organizations/{org.id}/students/{plain_stu.id}/activities",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/sessions/{act_session.id}/volunteers",
            headers=_auth(event_ops, event_ops_stu),
            json={"student_ids": [plain_stu.id]},
        )
    ).status_code == 201
    assert (
        await client.get(
            f"/api/sessions/{act_session.id}/volunteers",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/sessions/{act_session.id}/volunteers/stats",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/activities/{activity.id}/volunteers/summary",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200
    assert (
        await client.delete(
            f"/api/sessions/{act_session.id}/volunteers/{plain_stu.id}",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200

    # Event Ops CANNOT create/edit/publish activities
    assert (
        await client.post(
            "/api/activities",
            headers=_auth(event_ops, event_ops_stu),
            json={"org_id": org.id, "title": "Denied", "type": "WORKSHOP"},
        )
    ).status_code == 403
    assert (
        await client.patch(
            f"/api/activities/{activity.id}",
            headers=_auth(event_ops, event_ops_stu),
            json={"description": "Denied"},
        )
    ).status_code == 403

    # --- Granular isolation: stats-only, attendance-only, volunteer-only ---
    assert (
        await client.get(
            f"/api/attendance/sessions/{act_session.id}/windows",
            headers=_auth(stats_only, stats_only_stu),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/attendance/windows/{win_id}",
            headers=_auth(stats_only, stats_only_stu),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/sessions/{act_session.id}/volunteers",
            headers=_auth(stats_only, stats_only_stu),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/sessions/{act_session.id}/volunteers/stats",
            headers=_auth(stats_only, stats_only_stu),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/activities/{activity.id}/volunteers/summary",
            headers=_auth(stats_only, stats_only_stu),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/organizations/{org.id}/students/{plain_stu.id}/activities",
            headers=_auth(stats_only, stats_only_stu),
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/attendance/sessions/{act_session.id}/windows",
            headers=_auth(stats_only, stats_only_stu),
            json={
                "opens_at": (sess_start + timedelta(minutes=100)).isoformat(),
                "closes_at": (sess_start + timedelta(minutes=120)).isoformat(),
            },
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/sessions/{act_session.id}/volunteers",
            headers=_auth(att_only, att_only_stu),
            json={"student_ids": [plain_stu.id]},
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/attendance/sessions/{act_session.id}/windows",
            headers=_auth(vol_only, vol_only_stu),
            json={
                "opens_at": (sess_start + timedelta(minutes=100)).isoformat(),
                "closes_at": (sess_start + timedelta(minutes=120)).isoformat(),
            },
        )
    ).status_code == 403

    # --- Applications Reviewer ---
    assert (
        await client.get(
            f"/api/activities/{activity.id}/registrations",
            headers=_auth(app_rev, app_rev_stu),
        )
    ).status_code == 200
    r_app_rev = await client.post(
        f"/api/activities/{activity.id}/registrations/{reg_pending_1.id}/review",
        headers=_auth(app_rev, app_rev_stu),
        json={"is_approved": True},
    )
    assert r_app_rev.status_code == 200, r_app_rev.text
    assert (
        await client.get(
            f"/api/attendance/activities/{activity.id}/sessions/{act_session.id}/stats",
            headers=_auth(app_rev, app_rev_stu),
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/organizations/{org.id}/students/{plain_stu.id}/activities",
            headers=_auth(app_rev, app_rev_stu),
        )
    ).status_code == 403

    # --- GET /api/students/search & GET /ai-tools/v2/students/search tightening ---
    for allowed_u, allowed_s in (
        (pres, pres_stu),
        (acting, acting_stu),
        (admin_user, None),
        (event_ops, event_ops_stu),
        (vol_only, vol_only_stu),
        (app_rev, app_rev_stu),
    ):
        r_s = await client.get(
            "/api/students/search",
            params={"q": "STU-TARGET"},
            headers=_auth(allowed_u, allowed_s),
        )
        assert r_s.status_code == 200, f"Expected 200 on H5 students/search for {allowed_u.name}: {r_s.text}"

    for denied_u, denied_s in (
        (plain, plain_stu),
        (stats_only, stats_only_stu),
        (att_only, att_only_stu),
        (reg_read_only, reg_read_only_stu),
        (ext_reviewer, ext_reviewer_stu),
    ):
        r_s_den = await client.get(
            "/api/students/search",
            params={"q": "STU-TARGET"},
            headers=_auth(denied_u, denied_s),
        )
        assert r_s_den.status_code == 403, f"Expected 403 on H5 students/search for {denied_u.name}"

    stu_tok = _mint_ai_jwt(ai_priv, scope="students:search")
    assert (
        await client.get(
            "/ai-tools/v2/students/search",
            params={"q": "STU-TARGET"},
            headers={"Authorization": f"Bearer {stu_tok}", "X-Campusly-Actor-Id": app_rev.id},
        )
    ).status_code == 200
    r_v2_reg_read = await client.get(
        "/ai-tools/v2/students/search",
        params={"q": "STU-TARGET"},
        headers={"Authorization": f"Bearer {stu_tok}", "X-Campusly-Actor-Id": reg_read_only.id},
    )
    assert r_v2_reg_read.status_code == 403
    assert r_v2_reg_read.json()["error"] == "permission_denied"

    # --- Checklist #14: External reviewer_emails additive union (NO org-wide powers!) ---
    assert (
        await client.get(
            f"/api/activities/{activity.id}/registrations",
            headers=_auth(ext_reviewer, ext_reviewer_stu),
        )
    ).status_code == 200
    r_ext_rev = await client.post(
        f"/api/activities/{activity.id}/registrations/{reg_pending_2.id}/review",
        headers=_auth(ext_reviewer, ext_reviewer_stu),
        json={"is_approved": True},
    )
    assert r_ext_rev.status_code == 200, r_ext_rev.text

    # External reviewer can manage attendance windows and session volunteers on THIS activity
    r_ext_win = await client.post(
        f"/api/attendance/sessions/{act_session.id}/windows",
        headers=_auth(ext_reviewer, ext_reviewer_stu),
        json={
            "opens_at": (sess_start + timedelta(minutes=120)).isoformat(),
            "closes_at": (sess_start + timedelta(minutes=150)).isoformat(),
        },
    )
    assert r_ext_win.status_code == 201, r_ext_win.text
    ext_win_id = r_ext_win.json()["id"]
    assert (
        await client.delete(
            f"/api/attendance/windows/{ext_win_id}",
            headers=_auth(ext_reviewer, ext_reviewer_stu),
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/sessions/{act_session.id}/volunteers",
            headers=_auth(ext_reviewer, ext_reviewer_stu),
            json={"student_ids": [plain_stu.id]},
        )
    ).status_code == 201
    assert (
        await client.delete(
            f"/api/sessions/{act_session.id}/volunteers/{plain_stu.id}",
            headers=_auth(ext_reviewer, ext_reviewer_stu),
        )
    ).status_code == 200

    # External reviewer does NOT gain org-wide stats or Personal Assistant DM eligibility
    assert (
        await client.get(
            f"/api/attendance/activities/{activity.id}/sessions/{act_session.id}/stats",
            headers=_auth(ext_reviewer, ext_reviewer_stu),
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/attendance/activities/{activity.id}/windows/{win_id}/stats",
            headers=_auth(ext_reviewer, ext_reviewer_stu),
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/activities/{activity.id}/volunteers/summary",
            headers=_auth(ext_reviewer, ext_reviewer_stu),
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/organizations/{org.id}/students/{plain_stu.id}/activities",
            headers=_auth(ext_reviewer, ext_reviewer_stu),
        )
    ).status_code == 403

    # Clean up window created by Event Ops via DELETE
    assert (
        await client.delete(
            f"/api/attendance/windows/{win_id}",
            headers=_auth(event_ops, event_ops_stu),
        )
    ).status_code == 200


# =============================================================================
# 4. Checklist #12: Core-Authoritative Group Assistant & Instant Revocation
# =============================================================================


async def test_core_authoritative_group_assistant_and_instant_revocation(
    client, db_session, admin_user, m4_env
):
    fake_engine, fake_ai, _msg_client, _ai_client = m4_env

    org = Organization(name="CESS Active", created_by=admin_user.id, is_active=True)
    inactive_org = Organization(name="CESS Inactive", created_by=admin_user.id, is_active=False)
    db_session.add_all([org, inactive_org])
    await db_session.flush()
    assert org.id and inactive_org.id

    pres, pres_stu = await _mk_user(db_session, name="Group Pres")
    ga_mem, ga_mem_stu = await _mk_user(db_session, name="Assistant Delegate")
    plain_mem, plain_mem_stu = await _mk_user(db_session, name="Regular Group Member")
    inactive_pres, inactive_pres_stu = await _mk_user(db_session, name="Inactive Org Pres")
    assert pres_stu and ga_mem_stu and plain_mem_stu and inactive_pres_stu

    db_session.add_all(
        [
            OrganizationRole(
                student_id=pres_stu.id,
                org_id=org.id,
                role=OrgRole.PRESIDENT,
                is_acting=False,
                is_active=True,
            ),
            OrganizationRole(
                student_id=inactive_pres_stu.id,
                org_id=inactive_org.id,
                role=OrgRole.PRESIDENT,
                is_acting=False,
                is_active=True,
            ),
        ]
    )
    await _grant_member(
        db_session,
        org_id=org.id,
        student_id=ga_mem_stu.id,
        powers=[POWER_GROUP_ASSISTANT_MANAGE],
        granted_by=pres.id,
        display_title="Community Lead",
    )

    pub_act = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Code Sprint 2026",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
    )
    draft_act = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Upcoming Draft Hackathon",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.DRAFT,
    )
    second_pub = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Second Sprint",
        type=ActivityType.SEMINAR,
        status=ActivityStatus.PUBLISHED,
    )
    inactive_act = Activity(
        org_id=inactive_org.id,
        created_by=inactive_pres.id,
        title="Inactive Org Event",
        type=ActivityType.SEMINAR,
        status=ActivityStatus.PUBLISHED,
    )
    db_session.add_all([pub_act, draft_act, second_pub, inactive_act])
    await db_session.commit()
    assert pub_act.id and draft_act.id and second_pub.id and inactive_act.id

    # 1. Eligible activities: group_assistant.manage member + ADMIN see active org activities; inactive org excluded
    r_elig_mem = await client.get(
        "/api/messaging/assistant/eligible-activities",
        headers=_auth(ga_mem, ga_mem_stu),
    )
    assert r_elig_mem.status_code == 200, r_elig_mem.text
    assert {a["id"] for a in r_elig_mem.json()["activities"]} == {
        pub_act.id,
        draft_act.id,
        second_pub.id,
    }

    r_elig_admin = await client.get(
        "/api/messaging/assistant/eligible-activities",
        headers=_auth(admin_user),
    )
    assert r_elig_admin.status_code == 200
    assert pub_act.id in {a["id"] for a in r_elig_admin.json()["activities"]}
    assert inactive_act.id not in {a["id"] for a in r_elig_admin.json()["activities"]}

    # President of inactive org CANNOT create org-bound group (403)
    r_inact_grp = await client.post(
        "/api/messaging/groups",
        headers=_auth(inactive_pres, inactive_pres_stu),
        json={"name": "Inactive Group", "org_id": inactive_org.id, "enable_assistant": True},
    )
    assert r_inact_grp.status_code == 403

    # 2. President creates org-bound group with assistant enabled & pub_act + draft_act linked
    r_grp = await client.post(
        "/api/messaging/groups",
        headers=_auth(pres, pres_stu),
        json={
            "name": "Code Sprint Room",
            "description": "Official Q&A",
            "org_id": org.id,
            "activity_ids": [pub_act.id, draft_act.id],
            "enable_assistant": True,
        },
    )
    assert r_grp.status_code == 201, r_grp.text
    cid = r_grp.json()["conversation_id"]
    invite_code = r_grp.json()["active_invite"]["code"]

    # Member with group_assistant.manage AND plain member join via invite as Messaging `member` (NOT `manager`!)
    assert (
        await client.post(
            f"/api/messaging/invites/{invite_code}/redeem",
            headers=_auth(ga_mem, ga_mem_stu),
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/messaging/invites/{invite_code}/redeem",
            headers=_auth(plain_mem, plain_mem_stu),
        )
    ).status_code == 200

    # Verify Messaging engine still has ga_mem as role="member" (ZERO role mirroring!)
    assert fake_engine.conversations[cid]["members"][f"human:{ga_mem.id}"] == "member"

    # 3. GET /api/messaging/groups/{cid}: can_manage_assistant=True for ga_mem, False for plain_mem, True for pres
    r_det_ga = await client.get(
        f"/api/messaging/groups/{cid}", headers=_auth(ga_mem, ga_mem_stu)
    )
    assert r_det_ga.status_code == 200, r_det_ga.text
    det_ga = r_det_ga.json()
    assert det_ga["caller_role"] == "member"
    assert det_ga["can_manage_assistant"] is True
    assert det_ga["active_invite"] is None  # Messaging admin still manager-only!
    assert {a["id"] for a in det_ga["linked_activities"]} == {pub_act.id, draft_act.id}

    r_det_plain = await client.get(
        f"/api/messaging/groups/{cid}", headers=_auth(plain_mem, plain_mem_stu)
    )
    assert r_det_plain.status_code == 200
    det_plain = r_det_plain.json()
    assert det_plain["caller_role"] == "member"
    assert det_plain["can_manage_assistant"] is False
    assert {a["id"] for a in det_plain["linked_activities"]} == {pub_act.id}  # Draft hidden!

    # GET /api/messaging/activities/{draft_id}/groups: ga_mem (implies activity.read_internal) sees it; plain_mem gets 404
    r_act_grps_ga = await client.get(
        f"/api/messaging/activities/{draft_act.id}/groups",
        headers=_auth(ga_mem, ga_mem_stu),
    )
    assert r_act_grps_ga.status_code == 200
    assert [g["conversation_id"] for g in r_act_grps_ga.json()["groups"]] == [cid]
    assert (
        await client.get(
            f"/api/messaging/activities/{draft_act.id}/groups",
            headers=_auth(plain_mem, plain_mem_stu),
        )
    ).status_code == 404

    # 4. ga_mem (Messaging `member`!) accesses ALL 8 manager-gated Leader Panel proxy routes
    assert (
        await client.patch(
            f"/api/messaging/groups/{cid}/assistant/settings",
            headers=_auth(ga_mem, ga_mem_stu),
            json={"mode": "mention_only"},
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/messaging/groups/{cid}/assistant/knowledge",
            headers=_auth(ga_mem, ga_mem_stu),
        )
    ).status_code == 200
    r_k_post = await client.post(
        f"/api/messaging/groups/{cid}/assistant/knowledge",
        headers=_auth(ga_mem, ga_mem_stu),
        json={"topic": "venue", "statement": "Room B201", "activity_id": pub_act.id},
    )
    assert r_k_post.status_code == 201, r_k_post.text
    kid = r_k_post.json()["id"]
    assert (
        await client.patch(
            f"/api/messaging/groups/{cid}/assistant/knowledge/{kid}",
            headers=_auth(ga_mem, ga_mem_stu),
            json={"statement": "Room B202"},
        )
    ).status_code == 200
    assert (
        await client.delete(
            f"/api/messaging/groups/{cid}/assistant/knowledge/{kid}",
            headers=_auth(ga_mem, ga_mem_stu),
        )
    ).status_code == 204
    assert (
        await client.get(
            f"/api/messaging/groups/{cid}/assistant/escalations",
            headers=_auth(ga_mem, ga_mem_stu),
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/messaging/groups/{cid}/assistant/escalations/1/dismiss",
            headers=_auth(ga_mem, ga_mem_stu),
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/messaging/groups/{cid}/assistant/conflicts/1/resolve",
            headers=_auth(ga_mem, ga_mem_stu),
            json={"action": "confirm_core"},
        )
    ).status_code == 200

    # 5. ga_mem (Messaging `member`!) can link & unlink org activities on the org-bound group
    r_link = await client.post(
        f"/api/messaging/groups/{cid}/activities",
        headers=_auth(ga_mem, ga_mem_stu),
        json={"activity_id": second_pub.id},
    )
    assert r_link.status_code == 200, r_link.text
    assert second_pub.id in {a["id"] for a in r_link.json()["linked_activities"]}
    assert (
        await client.delete(
            f"/api/messaging/groups/{cid}/activities/{second_pub.id}",
            headers=_auth(ga_mem, ga_mem_stu),
        )
    ).status_code == 204

    # 6. ga_mem can enable assistant on an org-bound group (no assistant initially) as Messaging `member`
    r_org_only = await client.post(
        "/api/messaging/groups",
        headers=_auth(pres, pres_stu),
        json={"name": "Org Group No Bot", "org_id": org.id, "enable_assistant": False},
    )
    assert r_org_only.status_code == 201, r_org_only.text
    cid_no_bot = r_org_only.json()["conversation_id"]
    inv_no_bot = r_org_only.json()["active_invite"]["code"]
    assert (
        await client.post(
            f"/api/messaging/invites/{inv_no_bot}/redeem",
            headers=_auth(ga_mem, ga_mem_stu),
        )
    ).status_code == 200
    r_en = await client.post(
        f"/api/messaging/groups/{cid_no_bot}/assistant/enable",
        headers=_auth(ga_mem, ga_mem_stu),
        json={"org_id": org.id, "activity_ids": [pub_act.id]},
    )
    assert r_en.status_code == 200, r_en.text
    assert r_en.json()["assistant_enabled"] is True

    # 7. Security guard: ga_mem CANNOT hijack an unbound casual group (`org_id=None`) where they are only `member`
    r_casual = await client.post(
        "/api/messaging/groups",
        headers=_auth(plain_mem, plain_mem_stu),
        json={"name": "Casual Study Chat"},
    )
    assert r_casual.status_code == 201
    cid_casual = r_casual.json()["conversation_id"]
    inv_casual = r_casual.json()["active_invite"]["code"]
    assert (
        await client.post(
            f"/api/messaging/invites/{inv_casual}/redeem",
            headers=_auth(ga_mem, ga_mem_stu),
        )
    ).status_code == 200
    r_cas_det = await client.get(
        f"/api/messaging/groups/{cid_casual}", headers=_auth(ga_mem, ga_mem_stu)
    )
    assert r_cas_det.status_code == 200
    assert r_cas_det.json()["can_manage_assistant"] is False
    assert (
        await client.post(
            f"/api/messaging/groups/{cid_casual}/assistant/enable",
            headers=_auth(ga_mem, ga_mem_stu),
            json={"org_id": org.id},
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/messaging/groups/{cid_casual}/activities",
            headers=_auth(ga_mem, ga_mem_stu),
            json={"activity_id": pub_act.id},
        )
    ).status_code == 403

    # 8. ga_mem sees org groups in GET /led-groups and succeeds on POST /draft-reply
    r_led = await client.get(
        "/api/messaging/assistant/led-groups", headers=_auth(ga_mem, ga_mem_stu)
    )
    assert r_led.status_code == 200, r_led.text
    assert {g["conversation_id"] for g in r_led.json()["groups"]} == {cid, cid_no_bot}

    r_draft = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers=_auth(ga_mem, ga_mem_stu),
        json={"message_text": "Where is Code Sprint held?"},
    )
    assert r_draft.status_code == 200, r_draft.text
    assert cid in {t["conversation_id"] for t in r_draft.json()["save_targets"]}

    # 9. President revokes `group_assistant.manage` -> ZERO Messaging calls during revoke, immediate 403!
    msg_req_before_revoke = len(fake_engine.recorded_requests)
    r_revoke = await client.put(
        f"/api/organizations/{org.id}/members/{ga_mem_stu.id}/powers",
        headers=_auth(pres, pres_stu),
        json={"powers": []},
    )
    assert r_revoke.status_code == 200, r_revoke.text
    assert len(fake_engine.recorded_requests) == msg_req_before_revoke

    # Immediately can_manage_assistant=False, Leader Panel 403, link/unlink 403, led-groups=[], draft-reply=403
    r_det_after = await client.get(
        f"/api/messaging/groups/{cid}", headers=_auth(ga_mem, ga_mem_stu)
    )
    assert r_det_after.status_code == 200
    assert r_det_after.json()["can_manage_assistant"] is False
    assert {a["id"] for a in r_det_after.json()["linked_activities"]} == {pub_act.id}

    assert (
        await client.patch(
            f"/api/messaging/groups/{cid}/assistant/settings",
            headers=_auth(ga_mem, ga_mem_stu),
            json={"mode": "auto"},
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/messaging/groups/{cid}/assistant/knowledge",
            headers=_auth(ga_mem, ga_mem_stu),
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/messaging/groups/{cid}/assistant/escalations",
            headers=_auth(ga_mem, ga_mem_stu),
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/messaging/groups/{cid}/activities",
            headers=_auth(ga_mem, ga_mem_stu),
            json={"activity_id": second_pub.id},
        )
    ).status_code == 403
    assert (
        await client.delete(
            f"/api/messaging/groups/{cid}/activities/{pub_act.id}",
            headers=_auth(ga_mem, ga_mem_stu),
        )
    ).status_code == 403

    r_led_after = await client.get(
        "/api/messaging/assistant/led-groups", headers=_auth(ga_mem, ga_mem_stu)
    )
    assert r_led_after.status_code == 200
    assert r_led_after.json()["groups"] == []

    r_draft_after = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers=_auth(ga_mem, ga_mem_stu),
        json={"message_text": "Where is Code Sprint held?"},
    )
    assert r_draft_after.status_code == 403
    assert r_draft_after.json()["error"] == "not_a_group_leader"

    # 10. ga_mem CAN create a new group directly with group_assistant.manage restored
    assert (
        await client.put(
            f"/api/organizations/{org.id}/members/{ga_mem_stu.id}/powers",
            headers=_auth(pres, pres_stu),
            json={"powers": [{"power": POWER_GROUP_ASSISTANT_MANAGE, "expires_at": None}]},
        )
    ).status_code == 200
    r_mem_new_grp = await client.post(
        "/api/messaging/groups",
        headers=_auth(ga_mem, ga_mem_stu),
        json={
            "name": "Delegate Created Group",
            "org_id": org.id,
            "activity_ids": [pub_act.id],
            "enable_assistant": True,
        },
    )
    assert r_mem_new_grp.status_code == 201, r_mem_new_grp.text


# =============================================================================
# 5. Checklist #11 + Area 4: Mid-Flight Revocation Overlay (`missing_powers`,
#    `"publish"`-strip), `revert_to_pending=True`, and Widened Context DTO
# =============================================================================


async def test_mid_flight_revocation_overlay_revert_to_pending_and_widened_context(
    client, db_session, admin_user, v3_v2_env
):
    _fake_engine, fake_ai, ai_priv = v3_v2_env

    org = Organization(name="Revocation Org", created_by=admin_user.id, is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_user(db_session, name="Revoke Pres")
    member, member_stu = await _mk_user(db_session, name="Ops Lead Member")
    assert pres_stu and member_stu

    db_session.add(
        OrganizationRole(
            student_id=pres_stu.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_acting=False,
            is_active=True,
        )
    )
    await _grant_member(
        db_session,
        org_id=org.id,
        student_id=member_stu.id,
        powers=[
            POWER_ACTIVITY_CREATE,
            POWER_ACTIVITY_EDIT,
            POWER_ACTIVITY_PUBLISH,
            POWER_ATTENDANCE_MANAGE,
            POWER_REGISTRATION_READ,
        ],
        granted_by=pres.id,
        display_title="Ops Lead",
    )

    now = datetime.now(timezone.utc)
    sess_date = (now + timedelta(days=6)).date()
    sess_start = datetime(
        sess_date.year, sess_date.month, sess_date.day, 14, 0, tzinfo=timezone.utc
    )
    sess_end = sess_start + timedelta(hours=2)

    existing_act = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Existing Event",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
        start_date=sess_start,
        end_date=sess_end,
    )
    db_session.add(existing_act)
    await db_session.flush()
    assert existing_act.id

    existing_sess = ActivitySession(
        activity_id=existing_act.id,
        session_number=1,
        session_date=sess_date,
        start_time=sess_start,
        end_time=sess_end,
        location="Room C101",
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(existing_sess)
    await db_session.commit()
    assert existing_sess.id

    # --- 1. Widened GET /ai-tools/v2/users/{user_id}/context emits MEMBER + display_title ---
    ctx_tok = _mint_ai_jwt(ai_priv, scope="users:context")
    r_ctx = await client.get(
        f"/ai-tools/v2/users/{member.id}/context",
        headers={"Authorization": f"Bearer {ctx_tok}", "X-Campusly-Actor-Id": member.id},
    )
    assert r_ctx.status_code == 200, r_ctx.text
    ctx = r_ctx.json()
    assert ctx["eligible"] is True
    assert len(ctx["organizations"]) == 1
    org_ctx = ctx["organizations"][0]
    assert org_ctx["role"] == "MEMBER"
    assert org_ctx["display_title"] == "Ops Lead"
    assert org_ctx["is_acting"] is False
    assert POWER_ACTIVITY_PUBLISH in org_ctx["powers"]
    assert POWER_PERSONAL_ASSISTANT_USE in org_ctx["powers"]

    # Provision Personal DM for member
    r_dm = await client.post(
        "/api/messaging/assistant/personal-dm",
        headers=_auth(member, member_stu),
    )
    assert r_dm.status_code == 200, r_dm.text
    conv_id = r_dm.json()["conversation_id"]

    # --- 2. Case A: create_activity_bundle loses activity.publish (keeps activity.create) ---
    pid_bundle = str(uuid.uuid4())
    bundle_actions = [
        {
            "type": "create_activity_bundle",
            "title": "Spring Workshop",
            "activity_type": "WORKSHOP",
            "create_group": False,
            "sessions": [
                {
                    "session_date": sess_date.isoformat(),
                    "start_time": sess_start.isoformat(),
                    "end_time": sess_end.isoformat(),
                    "location": "B201",
                }
            ],
        }
    ]
    fake_ai.seed_proposal(
        proposal_id=pid_bundle,
        owner_user_id=member.id,
        conversation_id=conv_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["draft", "publish"],
        preferred_variant="publish",
        actions=bundle_actions,
    )

    # President revokes activity.publish while keeping activity.create, activity.edit, attendance.manage, registration.read
    assert (
        await client.put(
            f"/api/organizations/{org.id}/members/{member_stu.id}/powers",
            headers=_auth(pres, pres_stu),
            json={
                "powers": [
                    {"power": POWER_ACTIVITY_CREATE, "expires_at": None},
                    {"power": POWER_ACTIVITY_EDIT, "expires_at": None},
                    {"power": POWER_ATTENDANCE_MANAGE, "expires_at": None},
                    {"power": POWER_REGISTRATION_READ, "expires_at": None},
                ]
            },
        )
    ).status_code == 200

    # GET /proposals/{id} strips "publish", switches preferred_variant="draft", appends blocker, keeps missing_powers=[]
    r_get_bundle = await client.get(
        f"/api/messaging/assistant/proposals/{pid_bundle}",
        headers=_auth(member, member_stu),
    )
    assert r_get_bundle.status_code == 200, r_get_bundle.text
    p_bundle = r_get_bundle.json()
    assert p_bundle["allowed_variants"] == ["draft"]
    assert p_bundle["preferred_variant"] == "draft"
    assert p_bundle["publish_blockers"] == ["Missing activity.publish permission."]
    assert p_bundle["missing_powers"] == []

    # Stale tap on Approve with variant="publish" -> 403 permission_denied + finalize(revert_to_pending=True)!
    fake_ai.finalize_calls.clear()
    r_dec_pub = await client.post(
        f"/api/messaging/assistant/proposals/{pid_bundle}/decisions",
        headers=_auth(member, member_stu),
        json={"revision": 1, "decision": "approve", "variant": "publish"},
    )
    assert r_dec_pub.status_code == 403, r_dec_pub.text
    err_pub = r_dec_pub.json()
    assert err_pub["error"] == "permission_denied"
    assert len(fake_ai.finalize_calls) == 1
    assert fake_ai.finalize_calls[0]["body"]["revert_to_pending"] is True
    assert fake_ai.proposals[pid_bundle]["status"] == "pending_approval"
    assert err_pub["current_proposal"]["status"] == "pending_approval"
    assert err_pub["current_proposal"]["allowed_variants"] == ["draft"]
    assert err_pub["current_proposal"]["preferred_variant"] == "draft"
    assert err_pub["current_proposal"]["publish_blockers"] == [
        "Missing activity.publish permission."
    ]
    assert err_pub["current_proposal"]["missing_powers"] == []

    # User can immediately tap "Save as Draft" on the reverted pending_approval proposal -> 200 executed!
    r_dec_draft = await client.post(
        f"/api/messaging/assistant/proposals/{pid_bundle}/decisions",
        headers=_auth(member, member_stu),
        json={"revision": 1, "decision": "approve", "variant": "draft"},
    )
    assert r_dec_draft.status_code == 200, r_dec_draft.text
    assert r_dec_draft.json()["status"] == "executed"
    assert r_dec_draft.json()["execution_result"]["activity_status"] == "DRAFT"

    # --- 3. Case B: create_activity_bundle loses activity.create -> missing_powers=["activity.create"] ---
    pid_bundle2 = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=pid_bundle2,
        owner_user_id=member.id,
        conversation_id=conv_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["draft"],
        preferred_variant="draft",
        actions=bundle_actions,
    )

    # Also seed Case C: multi-action proposal [update_activity, create_attendance_window]
    pid_multi = str(uuid.uuid4())
    act_ver = compute_activity_version(existing_act, [existing_sess])
    multi_actions = [
        {
            "type": "update_activity",
            "activity_id": existing_act.id,
            "expected_version": act_ver,
            "patch": {"description": "Updated description"},
        },
        {
            "type": "create_attendance_window",
            "activity_id": existing_act.id,
            "session_id": existing_sess.id,
            "attendance_mode": AttendanceMode.STATIC_QR.value,
            "is_live": False,
            "opens_at": (sess_start + timedelta(minutes=10)).isoformat(),
            "closes_at": (sess_start + timedelta(minutes=40)).isoformat(),
        },
    ]
    fake_ai.seed_proposal(
        proposal_id=pid_multi,
        owner_user_id=member.id,
        conversation_id=conv_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=multi_actions,
        expected_versions={str(existing_act.id): act_ver},
    )

    # President revokes activity.create, activity.edit, and attendance.manage (keeping registration.read so PA stays active!)
    assert (
        await client.put(
            f"/api/organizations/{org.id}/members/{member_stu.id}/powers",
            headers=_auth(pres, pres_stu),
            json={"powers": [{"power": POWER_REGISTRATION_READ, "expires_at": None}]},
        )
    ).status_code == 200

    # Case B GET -> missing_powers=["activity.create"]
    r_b_get = await client.get(
        f"/api/messaging/assistant/proposals/{pid_bundle2}",
        headers=_auth(member, member_stu),
    )
    assert r_b_get.status_code == 200
    assert r_b_get.json()["missing_powers"] == [POWER_ACTIVITY_CREATE]

    # Case B Approve -> 403 permission_denied + revert_to_pending=True -> Cancel succeeds!
    fake_ai.finalize_calls.clear()
    r_b_dec = await client.post(
        f"/api/messaging/assistant/proposals/{pid_bundle2}/decisions",
        headers=_auth(member, member_stu),
        json={"revision": 1, "decision": "approve", "variant": "draft"},
    )
    assert r_b_dec.status_code == 403
    assert r_b_dec.json()["error"] == "permission_denied"
    assert fake_ai.finalize_calls[0]["body"]["revert_to_pending"] is True
    assert fake_ai.proposals[pid_bundle2]["status"] == "pending_approval"
    assert r_b_dec.json()["current_proposal"]["missing_powers"] == [POWER_ACTIVITY_CREATE]

    r_b_cancel = await client.post(
        f"/api/messaging/assistant/proposals/{pid_bundle2}/decisions",
        headers=_auth(member, member_stu),
        json={"revision": 1, "decision": "cancel"},
    )
    assert r_b_cancel.status_code == 200, r_b_cancel.text
    assert r_b_cancel.json()["status"] == "cancelled"

    # Case C GET -> sorted missing_powers=["activity.edit", "attendance.manage"]
    r_c_get = await client.get(
        f"/api/messaging/assistant/proposals/{pid_multi}",
        headers=_auth(member, member_stu),
    )
    assert r_c_get.status_code == 200
    assert r_c_get.json()["missing_powers"] == [
        POWER_ACTIVITY_EDIT,
        POWER_ATTENDANCE_MANAGE,
    ]

    # Case C Approve -> 403 permission_denied + revert_to_pending=True -> Cancel succeeds!
    fake_ai.finalize_calls.clear()
    r_c_dec = await client.post(
        f"/api/messaging/assistant/proposals/{pid_multi}/decisions",
        headers=_auth(member, member_stu),
        json={"revision": 1, "decision": "approve", "variant": "execute"},
    )
    assert r_c_dec.status_code == 403
    assert r_c_dec.json()["error"] == "permission_denied"
    assert fake_ai.finalize_calls[0]["body"]["revert_to_pending"] is True
    assert fake_ai.proposals[pid_multi]["status"] == "pending_approval"
    assert r_c_dec.json()["current_proposal"]["missing_powers"] == [
        POWER_ACTIVITY_EDIT,
        POWER_ATTENDANCE_MANAGE,
    ]

    r_c_cancel = await client.post(
        f"/api/messaging/assistant/proposals/{pid_multi}/decisions",
        headers=_auth(member, member_stu),
        json={"revision": 1, "decision": "cancel"},
    )
    assert r_c_cancel.status_code == 200, r_c_cancel.text
    assert r_c_cancel.json()["status"] == "cancelled"
