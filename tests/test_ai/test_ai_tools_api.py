"""End-to-end tests for root-mounted `/ai-tools/v1/*` endpoints against real PostgreSQL."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
from typing import Any
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import httpx
from pydantic import SecretStr
import pytest
import pytest_asyncio
from sqlmodel import select

from app.ai.keyring import serialize_public_key_spki_pem
from app.ai.runtime import reset_ai_runtime
from app.ai.tokens import AI_TO_CORE_AUDIENCE
from app.core.config import settings
from app.core.security import hash_password
from app.main import app
from app.messaging.engine_client import MessagingEngineClient
from app.messaging.keyring import serialize_private_key_pkcs8_pem
from app.messaging.runtime import (
    get_engine_client,
    get_messaging_minter,
    reset_messaging_runtime,
)
from app.messaging.tokens import AGENT_SCOPES, MESSAGING_AUDIENCE
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    ActivityType,
    Department,
    OrgRole,
    RegistrationStatus,
    SessionStatus,
    StampRuleType,
    UserType,
    WaitlistStatus,
)
from app.models.messaging import (
    AILeaderNotification,
    MessagingGroup,
    MessagingGroupActivity,
)
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.stamp_rule import StampRule
from app.models.student import Student
from app.models.team_registration import ActivityTeam
from app.models.user import User
from app.services import webpushr_service
from tests.test_messaging.test_messaging_api import FakeMessagingEngine


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(seg: str) -> bytes:
    pad = "=" * (-len(seg) % 4)
    return base64.urlsafe_b64decode(seg + pad)


def _mint_ai_jwt(
    ai_priv: Ed25519PrivateKey,
    *,
    scope: str,
    kid: str = "ai-test-k1",
    iss: str = "campusly-ai",
    aud: str = AI_TO_CORE_AUDIENCE,
    ttl_seconds: int = 120,
) -> str:
    now_ts = int(datetime.now(timezone.utc).timestamp())
    header = {"alg": "EdDSA", "typ": "JWT", "kid": kid}
    payload = {
        "iss": iss,
        "aud": aud,
        "iat": now_ts,
        "exp": now_ts + ttl_seconds,
        "jti": uuid.uuid4().hex,
        "scope": scope,
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = ai_priv.sign(f"{h_b64}.{p_b64}".encode("ascii"))
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


@pytest_asyncio.fixture
async def ai_tools_env(monkeypatch):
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
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KID", "msg-test-k1")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KEY_FILE", None)
    monkeypatch.setattr(
        settings,
        "MESSAGING_SIGNING_KEY_PEM",
        SecretStr(serialize_private_key_pkcs8_pem(msg_priv).decode("utf-8")),
    )

    monkeypatch.setattr(settings, "AI_ENGINE_ENABLED", True)
    monkeypatch.setattr(settings, "AI_ENGINE_HTTP_URL", "http://ai-engine.test")
    monkeypatch.setattr(settings, "AI_CORE_JWT_ISSUER", "campusly-core")
    monkeypatch.setattr(settings, "AI_CORE_SIGNING_KID", "core-test-k1")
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

    fake_engine = FakeMessagingEngine(
        public_key=msg_priv.public_key(),
        kid="msg-test-k1",
        app_id="campusly",
        issuer="campusly-core-test",
    )
    minter = get_messaging_minter()
    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_engine.handle))
    client_wrapper = MessagingEngineClient(
        base_url="http://engine.test",
        minter=minter,
        http_client=mock_http,
    )
    app.dependency_overrides[get_engine_client] = lambda: client_wrapper
    try:
        yield fake_engine, ai_priv, msg_priv.public_key()
    finally:
        app.dependency_overrides.pop(get_engine_client, None)
        await mock_http.aclose()
        reset_ai_runtime()
        reset_messaging_runtime()


async def _make_student_user(db_session, *, name: str, is_active: bool = True) -> tuple[User, Student]:
    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        email=f"{uid[:8]}@nuist.edu.cn",
        password_hash=hash_password("Password123!"),
        name=name,
        user_type=UserType.STUDENT,
        is_active=is_active,
    )
    db_session.add(user)
    await db_session.flush()
    student = Student(
        user_id=uid,
        student_id=f"S{uid[:8]}",
        department=Department.CST,
        year=2,
    )
    db_session.add(student)
    await db_session.flush()
    return user, student


async def test_ai_tools_auth_scope_matrix_and_agent_credential(client, db_session, ai_tools_env):
    _, ai_priv, msg_pub = ai_tools_env
    active_org = Organization(name="CESS Active Org", is_active=True)
    inactive_org = Organization(name="Archived Org", is_active=False)
    db_session.add(active_org)
    db_session.add(inactive_org)
    await db_session.flush()
    assert active_org.id is not None and inactive_org.id is not None

    # 1. Missing token -> 401
    r_no_auth = await client.post(f"/ai-tools/v1/agents/org-{active_org.id}-assistant/credential")
    assert r_no_auth.status_code == 401
    assert r_no_auth.json()["error"] == "unauthorized"
    assert "message" in r_no_auth.json()

    # 2. Wrong scope -> 403 (also verify case-insensitive 'bearer ' scheme)
    wrong_scope_tok = _mint_ai_jwt(ai_priv, scope="groups:read")
    r_wrong_scope = await client.post(
        f"/ai-tools/v1/agents/org-{active_org.id}-assistant/credential",
        headers={"Authorization": f"bearer {wrong_scope_tok}"},
    )
    assert r_wrong_scope.status_code == 403
    assert r_wrong_scope.json()["error"] == "forbidden"
    assert "message" in r_wrong_scope.json()

    # 3. Valid agent credential minting for active org
    cred_tok = _mint_ai_jwt(ai_priv, scope="agents:credential")
    r_ok = await client.post(
        f"/ai-tools/v1/agents/org-{active_org.id}-assistant/credential",
        headers={"Authorization": f"Bearer {cred_tok}"},
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.headers.get("cache-control") == "no-store"
    body = r_ok.json()
    assert set(body.keys()) == {"token", "expires_at"}

    # Wire-verify minted agent messaging+jwt
    h_b64, p_b64, s_b64 = body["token"].split(".")
    header = json.loads(_b64url_decode(h_b64))
    payload = json.loads(_b64url_decode(p_b64))
    assert header == {"alg": "EdDSA", "typ": "messaging+jwt", "kid": "msg-test-k1"}
    msg_pub.verify(_b64url_decode(s_b64), f"{h_b64}.{p_b64}".encode("ascii"))
    assert payload["kind"] == "agent"
    assert payload["sub"] == f"org-{active_org.id}-assistant"
    assert payload["aud"] == [MESSAGING_AUDIENCE]
    assert payload["scope"] == " ".join(AGENT_SCOPES)
    assert 0 < payload["exp"] - payload["iat"] <= 600

    # 4. Inactive org, missing org, or malformed agent_sub -> 404
    for bad_sub in (f"org-{inactive_org.id}-assistant", "org-999999-assistant", "agent:org-1", "random-bot"):
        r_bad = await client.post(
            f"/ai-tools/v1/agents/{bad_sub}/credential",
            headers={"Authorization": f"Bearer {cred_tok}"},
        )
        assert r_bad.status_code == 404


async def test_ai_tools_group_context_and_notify_leaders_idempotency(
    client, db_session, ai_tools_env, monkeypatch
):
    fake_engine, ai_priv, _ = ai_tools_env
    # Guarantee webpushr_service is NEVER called
    def _boom(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("webpushr_service must not be invoked when push is deferred")

    monkeypatch.setattr(webpushr_service, "send_push_to_user", _boom, raising=False)

    org = Organization(name="Tech Society", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    leader, _ = await _make_student_user(db_session, name="Chandra Leader")
    inactive_leader, _ = await _make_student_user(db_session, name="Inactive Leader", is_active=False)
    member, _ = await _make_student_user(db_session, name="Regular Student")

    pub_act = Activity(
        org_id=org.id,
        created_by=leader.id,
        title="Code Sprint 2026",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.PUBLISHED,
    )
    draft_act = Activity(
        org_id=org.id,
        created_by=leader.id,
        title="Secret Draft Event",
        type=ActivityType.GENERAL,
        status=ActivityStatus.DRAFT,
    )
    db_session.add(pub_act)
    db_session.add(draft_act)
    await db_session.flush()
    assert pub_act.id is not None and draft_act.id is not None

    conv_id = uuid.uuid4()
    group_id = uuid.uuid4()
    agent_sub = f"org-{org.id}-assistant"
    db_session.add(
        MessagingGroup(
            id=group_id,
            conversation_id=conv_id,
            creator_user_id=leader.id,
            client_key="ck-grp-1",
            engine_client_key=f"grp-{group_id.hex}",
            name="Code Sprint Chat",
            description="Official Q&A",
            provision_body={},
            status="active",
            org_id=org.id,
            assistant_enabled=True,
            agent_sub=agent_sub,
        )
    )
    await db_session.flush()
    db_session.add(MessagingGroupActivity(group_id=group_id, activity_id=pub_act.id))
    db_session.add(MessagingGroupActivity(group_id=group_id, activity_id=draft_act.id))
    await db_session.flush()

    fake_engine.conversations[str(conv_id)] = {
        "kind": "group",
        "members": {
            f"human:{leader.id}": "manager",
            f"human:{inactive_leader.id}": "manager",
            f"human:{member.id}": "member",
            f"agent:{agent_sub}": "member",
        },
    }

    # GET /ai-tools/v1/groups/{group_id}
    grp_tok = _mint_ai_jwt(ai_priv, scope="groups:read")
    r_ctx = await client.get(
        f"/ai-tools/v1/groups/{group_id}",
        headers={"Authorization": f"Bearer {grp_tok}"},
    )
    assert r_ctx.status_code == 200, r_ctx.text
    ctx = r_ctx.json()
    assert ctx == {
        "group_id": str(group_id),
        "org_id": f"org-{org.id}",
        "conversation_id": str(conv_id),
        "leaders": [{"sub": leader.id, "name": "Chandra Leader"}],
        "activity_ids": [pub_act.id],  # draft_act excluded!
    }

    # Non-assistant casual group returns 404
    casual_id = uuid.uuid4()
    db_session.add(
        MessagingGroup(
            id=casual_id,
            conversation_id=uuid.uuid4(),
            creator_user_id=member.id,
            client_key="ck-casual",
            engine_client_key=f"grp-{casual_id.hex}",
            name="Casual Chat",
            description="",
            provision_body={},
            status="active",
            assistant_enabled=False,
        )
    )
    await db_session.flush()
    r_casual = await client.get(
        f"/ai-tools/v1/groups/{casual_id}",
        headers={"Authorization": f"Bearer {grp_tok}"},
    )
    assert r_casual.status_code == 404

    # POST /ai-tools/v1/groups/{group_id}/notify-leaders (idempotent, no webpushr)
    notify_tok = _mint_ai_jwt(ai_priv, scope="leaders:notify")
    payload = {
        "kind": "escalation",
        "message_id": str(uuid.uuid4()),
        "summary": "Can teams use Java?",
        "idempotency_key": "esc-42",
    }
    r_n1 = await client.post(
        f"/ai-tools/v1/groups/{group_id}/notify-leaders",
        json=payload,
        headers={"Authorization": f"Bearer {notify_tok}"},
    )
    assert r_n1.status_code == 204
    r_n2 = await client.post(
        f"/ai-tools/v1/groups/{group_id}/notify-leaders",
        json=payload,
        headers={"Authorization": f"Bearer {notify_tok}"},
    )
    assert r_n2.status_code == 204

    rows = (
        await db_session.exec(
            select(AILeaderNotification).where(AILeaderNotification.group_id == group_id)
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].idempotency_key == "esc-42"

    # Per-group idempotency: a second assistant group reusing 'esc-42' succeeds independently!
    group2_id = uuid.uuid4()
    db_session.add(
        MessagingGroup(
            id=group2_id,
            conversation_id=uuid.uuid4(),
            creator_user_id=leader.id,
            client_key="ck-grp-2",
            engine_client_key=f"grp-{group2_id.hex}",
            name="Sibling Chat",
            description="",
            provision_body={},
            status="active",
            org_id=org.id,
            assistant_enabled=True,
            agent_sub=agent_sub,
        )
    )
    await db_session.flush()
    r_n_grp2 = await client.post(
        f"/ai-tools/v1/groups/{group2_id}/notify-leaders",
        json=payload,
        headers={"Authorization": f"Bearer {notify_tok}"},
    )
    assert r_n_grp2.status_code == 204
    rows_grp2 = (
        await db_session.exec(
            select(AILeaderNotification).where(AILeaderNotification.group_id == group2_id)
        )
    ).all()
    assert len(rows_grp2) == 1

    # Missing/non-assistant group returns 404 on notify-leaders
    r_n_404 = await client.post(
        f"/ai-tools/v1/groups/{casual_id}/notify-leaders",
        json={**payload, "idempotency_key": "esc-99"},
        headers={"Authorization": f"Bearer {notify_tok}"},
    )
    assert r_n_404.status_code == 404


async def test_ai_tools_public_activity_c5_allowlist_modes_search_and_user_names(
    client, db_session, ai_tools_env
):
    _, ai_priv, _ = ai_tools_env
    org = Organization(name="Robotics Club", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    creator, s1 = await _make_student_user(db_session, name="Creator Alice")
    student2, s2 = await _make_student_user(db_session, name="Student Bob")
    inactive_user, _ = await _make_student_user(db_session, name="Ghost User", is_active=False)
    assert s1.id is not None and s2.id is not None

    now = datetime.now(timezone.utc)

    # 1. Individual PUBLISHED activity with sensitive internal fields that MUST NEVER leak
    indiv = Activity(
        org_id=org.id,
        created_by=creator.id,
        title="Code Sprint 2026",
        description="Bring a laptop with Python 3.12+.",
        category="Competition",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.PUBLISHED,
        entry_mode=ActivityEntryMode.REGISTERED,
        registration_mode="INDIVIDUAL",
        max_participants=50,
        has_waitlist=True,
        reviewer_emails=["secret-reviewer@nuist.edu.cn"],
        questionnaire_schema={"questions": [{"id": "q1", "text": "Internal rubric"}]},
        registration_open=now - timedelta(days=1),
        registration_close=now + timedelta(days=3),
    )
    db_session.add(indiv)
    await db_session.flush()
    assert indiv.id is not None

    db_session.add(
        ActivitySession(
            activity_id=indiv.id,
            session_number=1,
            session_date=now.date(),
            location="Engineering Hall B201",
            start_time=now + timedelta(days=4),
            end_time=now + timedelta(days=4, hours=6),
            status=SessionStatus.SCHEDULED,
        )
    )
    db_session.add(
        ActivitySession(
            activity_id=indiv.id,
            session_number=2,
            session_date=now.date(),
            location="Cancelled Room",
            start_time=now + timedelta(days=5),
            end_time=now + timedelta(days=5, hours=2),
            status=SessionStatus.CANCELLED,
        )
    )
    db_session.add(
        StampRule(
            activity_id=indiv.id,
            rule_type=StampRuleType.ALL_SESSIONS,
            name="Innovation Stamps",
            description="2 innovation stamps upon check-in and submission",
            display_order=1,
        )
    )
    db_session.add(
        ActivityRegistration(
            activity_id=indiv.id,
            student_id=s1.id,
            status=RegistrationStatus.REGISTERED,
        )
    )
    db_session.add(
        RegistrationWaitlist(
            activity_id=indiv.id,
            student_id=s2.id,
            status=WaitlistStatus.WAITING,
        )
    )

    # 2. TEAM ACTIVE activity
    team_act = Activity(
        org_id=org.id,
        created_by=creator.id,
        title="Hackathon Team Cup",
        description="Build in teams of 2 to 4.",
        category="Competition",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.ACTIVE,
        entry_mode=ActivityEntryMode.REGISTERED,
        registration_mode="TEAM",
        team_size_min=2,
        team_size_max=4,
        max_teams=10,
        has_waitlist=True,
        max_waitlisted_teams=5,
        team_grace_seconds=1800,
    )
    db_session.add(team_act)
    await db_session.flush()
    assert team_act.id is not None

    db_session.add(
        ActivityTeam(
            activity_id=team_act.id,
            name="Alpha",
            leader_student_id=s1.id,
            status="CONFIRMED",
        )
    )
    db_session.add(
        ActivityTeam(
            activity_id=team_act.id,
            name="Beta",
            leader_student_id=s2.id,
            status="WAITLISTED",
            waitlist_sequence=1,
            waitlisted_at=now,
        )
    )

    # 3. WALK_IN COMPLETED activity (still visible for post-event Q&A)
    walkin = Activity(
        org_id=org.id,
        created_by=creator.id,
        title="Open Robotics Showcase",
        type=ActivityType.SEMINAR,
        status=ActivityStatus.COMPLETED,
        entry_mode=ActivityEntryMode.WALK_IN,
    )
    # 4. DRAFT & CANCELLED activities (MUST return 404 and never appear in search)
    draft = Activity(
        org_id=org.id,
        created_by=creator.id,
        title="Code Sprint Draft Secret",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.DRAFT,
    )
    cancelled = Activity(
        org_id=org.id,
        created_by=creator.id,
        title="Code Sprint Cancelled",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.CANCELLED,
    )
    db_session.add_all([walkin, draft, cancelled])
    await db_session.flush()
    assert walkin.id is not None and draft.id is not None and cancelled.id is not None

    act_tok = _mint_ai_jwt(ai_priv, scope="activities:read")

    # Individual activity strict allowlist check
    r_ind = await client.get(
        f"/ai-tools/v1/activities/{indiv.id}/public",
        headers={"Authorization": f"Bearer {act_tok}"},
    )
    assert r_ind.status_code == 200, r_ind.text
    ind_data = r_ind.json()
    expected_keys = {
        "id",
        "org_id",
        "title",
        "description",
        "category",
        "status",
        "parent_activity_id",
        "role_label",
        "related_roles",
        "sessions",
        "registration_open",
        "registration_close",
        "max_participants",
        "remaining_spots",
        "has_waitlist",
        "waitlist_length",
        "registration_mode",
        "team_size_min",
        "team_size_max",
        "stamp_rules",
    }
    assert set(ind_data.keys()) == expected_keys
    assert ind_data["org_id"] == f"org-{org.id}"
    assert ind_data["max_participants"] == 50
    assert ind_data["remaining_spots"] == 49
    assert ind_data["waitlist_length"] == 1
    assert ind_data["registration_mode"] == "individual"
    assert len(ind_data["sessions"]) == 1  # cancelled session excluded
    assert ind_data["sessions"][0]["venue"] == "Engineering Hall B201"
    assert ind_data["stamp_rules"] == [
        "Innovation Stamps: 2 innovation stamps upon check-in and submission"
    ]
    assert "reviewer_emails" not in ind_data
    assert "questionnaire_schema" not in ind_data

    # Team activity capacity mapping (zero engine schema churn)
    r_team = await client.get(
        f"/ai-tools/v1/activities/{team_act.id}/public",
        headers={"Authorization": f"Bearer {act_tok}"},
    )
    assert r_team.status_code == 200, r_team.text
    team_data = r_team.json()
    assert set(team_data.keys()) == expected_keys
    assert team_data["registration_mode"] == "team"
    assert team_data["team_size_min"] == 2
    assert team_data["team_size_max"] == 4
    assert team_data["max_participants"] == 10
    assert team_data["remaining_spots"] == 9
    assert team_data["waitlist_length"] == 1

    # Walk-in COMPLETED activity
    r_walk = await client.get(
        f"/ai-tools/v1/activities/{walkin.id}/public",
        headers={"Authorization": f"Bearer {act_tok}"},
    )
    assert r_walk.status_code == 200
    assert r_walk.json()["registration_mode"] == "walk_in"
    assert r_walk.json()["max_participants"] is None

    # DRAFT & CANCELLED return 404
    for hidden_id in (draft.id, cancelled.id, 9999999):
        r_hide = await client.get(
            f"/ai-tools/v1/activities/{hidden_id}/public",
            headers={"Authorization": f"Bearer {act_tok}"},
        )
        assert r_hide.status_code == 404

    # Search excludes DRAFT & CANCELLED
    r_search = await client.get(
        "/ai-tools/v1/activities/search",
        params={"q": "Code Sprint", "limit": 10},
        headers={"Authorization": f"Bearer {act_tok}"},
    )
    assert r_search.status_code == 200
    found_ids = [item["id"] for item in r_search.json()["activities"]]
    assert found_ids == [indiv.id]

    # User names resolves active users only (never email/role/inactive)
    names_tok = _mint_ai_jwt(ai_priv, scope="users:names")
    r_names = await client.post(
        "/ai-tools/v1/users/names",
        json={"subs": [creator.id, student2.id, inactive_user.id, "nonexistent-sub"]},
        headers={"Authorization": f"Bearer {names_tok}"},
    )
    assert r_names.status_code == 200
    assert r_names.json() == {
        "names": {
            creator.id: "Creator Alice",
            student2.id: "Student Bob",
        }
    }
