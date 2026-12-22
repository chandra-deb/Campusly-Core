"""Real-PostgreSQL tests for M4a Core features:
1. GET /api/messaging/assistant/led-groups (multi-page inbox pagination & filtering)
2. POST /api/messaging/assistant/draft-reply (auth, strict schema, lazy sync, 409 self-heal, rate limit, outages)
3. Non-blocking activity-edit conflict re-check hooks
4. Outage-deferred group sync sweep (batch sync, circuit breaker, conflict skip, NullPool barrier races)
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import json
import logging
from typing import Any, Callable, Optional
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import httpx
from pydantic import SecretStr
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.ai.client import AIEngineClient, AIEngineConflictError, AIEngineUnavailableError
from app.ai.keyring import serialize_public_key_spki_pem
from app.ai.runtime import get_optional_ai_client, init_ai_runtime, reset_ai_runtime
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.messaging.engine_client import (
    EngineHTTPStatusError,
    EngineMember,
    MessagingEngineClient,
)
from app.messaging.keyring import serialize_private_key_pkcs8_pem
from app.messaging.runtime import (
    get_engine_client,
    get_messaging_minter,
    reset_messaging_runtime,
)
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.enums import (
    ActivityStatus,
    ActivityType,
    Department,
    OrgRole,
    SessionStatus,
    UserType,
)
from app.models.messaging import MessagingGroup, MessagingGroupActivity
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.services.ai_assistant_service import (
    notify_activity_updated,
    reset_draft_reply_rate_limit,
    sweep_unsynced_assistant_groups,
)
from app.services.messaging_service import MessagingService
from tests.migrations import migrate
from tests.test_ai.test_assistant_and_proxy_api import FakeAIEngine
from tests.test_messaging.test_messaging_api import FakeMessagingEngine

WAIT_TIMEOUT = 5.0


class M4FakeMessagingEngine(FakeMessagingEngine):
    """Extends FakeMessagingEngine with paginated GET /v1/conversations?kind=group."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.inbox_page_size: int = 100

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/conversations":
            self.recorded_requests.append(
                {
                    "method": request.method,
                    "path": request.url.path,
                    "query": dict(request.url.params),
                    "content": bytes(request.content),
                }
            )
            if self.fault_hook is not None:
                injected = self.fault_hook(request.method, request.url.path, request)
                if isinstance(injected, Exception):
                    raise injected
                if isinstance(injected, httpx.Response):
                    return injected

            claims = self._verify_auth(request, "history")
            assert claims["kind"] == "human"
            kind_filter = request.url.params.get("kind")
            assert kind_filter == "group", f"Expected strict kind=group, got {kind_filter!r}"
            req_limit = int(request.url.params.get("limit", "50"))
            assert 1 <= req_limit <= 100
            effective_limit = min(req_limit, self.inbox_page_size)
            caller_principal = f"human:{claims['sub']}"

            matching = [
                {
                    "id": cid,
                    "kind": conv["kind"],
                    "role": conv["members"][caller_principal],
                }
                for cid, conv in sorted(self.conversations.items(), key=lambda kv: kv[0])
                if conv["kind"] == kind_filter and caller_principal in conv["members"]
            ]
            cursor = request.url.params.get("cursor")
            start = int(cursor) if cursor is not None else 0
            page = matching[start : start + effective_limit]
            out: dict[str, Any] = {"conversations": page}
            if start + effective_limit < len(matching):
                out["next_cursor"] = str(start + effective_limit)
            return httpx.Response(200, json=out)

        return super().handle(request)


class M4FakeAIEngine(FakeAIEngine):
    """Extends FakeAIEngine with POST /v1/draft-reply and POST /v1/activities/{id}/recheck-conflicts."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.draft_requests: list[dict[str, Any]] = []
        self.recheck_requests: list[dict[str, Any]] = []
        self.draft_handler: Optional[
            Callable[[dict[str, Any], dict[str, Any]], httpx.Response]
        ] = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method

        if method == "POST" and path == "/v1/draft-reply":
            raw_content = bytes(request.content)
            self.recorded.append(
                {
                    "method": method,
                    "path": path,
                    "params": dict(request.url.params),
                    "content": raw_content,
                }
            )
            if self.fault_hook is not None:
                injected = self.fault_hook(method, path, request)
                if isinstance(injected, Exception):
                    raise injected
                if isinstance(injected, httpx.Response):
                    return injected

            claims = self._verify(request, "drafts:write")
            assert claims.get("actor_id"), "draft-reply MUST carry actor_id in Core->AI JWT"
            body = json.loads(raw_content.decode("utf-8"))
            self.recorded[-1]["claims"] = claims
            self.draft_requests.append({"claims": claims, "body": body})

            if self.draft_handler is not None:
                return self.draft_handler(body, claims)

            first_gid = body["led_groups"][0]["group_id"] if body["led_groups"] else None
            first_aid = (
                body["led_groups"][0]["activity_ids"][0]
                if body["led_groups"] and body["led_groups"][0]["activity_ids"]
                else body.get("activity_id")
            )
            return httpx.Response(
                200,
                json={
                    "outcome": "answer",
                    "draft_text": "Bring your laptop to Room B201 at 14:00.",
                    "note": None,
                    "source_label": "From Code Sprint 2026",
                    "sources": [
                        {
                            "kind": "activity",
                            "label": "Code Sprint 2026",
                            "activity_id": first_aid,
                            "group_id": first_gid,
                        }
                    ],
                    "topic": "equipment and venue",
                    "activity_id": first_aid,
                    "can_save_to_knowledge": True,
                },
            )

        parts = [p for p in path.split("/") if p]
        if (
            method == "POST"
            and len(parts) == 4
            and parts[0] == "v1"
            and parts[1] == "activities"
            and parts[3] == "recheck-conflicts"
        ):
            raw_content = bytes(request.content)
            self.recorded.append(
                {
                    "method": method,
                    "path": path,
                    "params": dict(request.url.params),
                    "content": raw_content,
                }
            )
            if self.fault_hook is not None:
                injected = self.fault_hook(method, path, request)
                if isinstance(injected, Exception):
                    raise injected
                if isinstance(injected, httpx.Response):
                    return injected

            claims = self._verify(request, "activities:recheck")
            assert "actor_id" not in claims, "recheck-conflicts is a system call with actor_id=None"
            body = json.loads(raw_content.decode("utf-8"))
            self.recorded[-1]["claims"] = claims
            self.recheck_requests.append(
                {
                    "activity_id": int(parts[2]),
                    "claims": claims,
                    "body": body,
                }
            )
            return httpx.Response(202, json={"status": "accepted"})

        return super().handle(request)


@pytest_asyncio.fixture
async def m4_env(monkeypatch):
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
    reset_draft_reply_rate_limit()

    fake_engine = M4FakeMessagingEngine(
        public_key=msg_priv.public_key(),
        kid="msg-test-k1",
        app_id="campusly",
        issuer="campusly-core-test",
    )
    msg_minter = get_messaging_minter()
    msg_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_engine.handle))
    msg_client = MessagingEngineClient(
        base_url="http://engine.test", minter=msg_minter, http_client=msg_http
    )

    core_minter, _, _ = init_ai_runtime(settings)
    fake_ai = M4FakeAIEngine(
        public_key=core_priv.public_key(),
        kid="core-test-k1",
        issuer="campusly-core",
    )
    ai_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_ai.handle))
    ai_client = AIEngineClient(
        base_url="http://ai-engine.test", minter=core_minter, http_client=ai_http
    )

    app.dependency_overrides[get_engine_client] = lambda: msg_client
    app.dependency_overrides[get_optional_ai_client] = lambda: ai_client
    try:
        yield fake_engine, fake_ai, msg_client, ai_client
    finally:
        app.dependency_overrides.pop(get_engine_client, None)
        app.dependency_overrides.pop(get_optional_ai_client, None)
        await msg_http.aclose()
        await ai_http.aclose()
        reset_draft_reply_rate_limit()
        reset_ai_runtime()
        reset_messaging_runtime()


async def _make_student(db_session: AsyncSession, *, name: str) -> tuple[User, Student, str]:
    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        email=f"{uid[:8]}@nuist.edu.cn",
        password_hash=hash_password("Password123!"),
        name=name,
        user_type=UserType.STUDENT,
        is_active=True,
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
    token = create_access_token(
        data={"sub": user.id, "user_type": UserType.STUDENT.value, "student_id": student.id}
    )
    return user, student, token


def _seed_group_in_engine(
    fake_engine: M4FakeMessagingEngine,
    *,
    conv_id: uuid.UUID,
    members: dict[str, str],
    kind: str = "group",
) -> None:
    fake_engine.conversations[str(conv_id)] = {
        "kind": kind,
        "members": dict(members),
    }


# ------------------------------------------------------------------
# 1. GET /api/messaging/assistant/led-groups + inbox pagination
# ------------------------------------------------------------------


async def test_led_groups_multipage_pagination_and_filtering(client, db_session, m4_env):
    fake_engine, _, msg_client, _ = m4_env
    fake_engine.inbox_page_size = 2  # Force multi-page pagination across 5+ groups

    org1 = Organization(name="CESS Org", is_active=True)
    org2 = Organization(name="Robotics Club", is_active=True)
    db_session.add_all([org1, org2])
    await db_session.flush()
    assert org1.id is not None and org2.id is not None

    leader, _, leader_tok = await _make_student(db_session, name="Leader One")
    other_u, _, other_tok = await _make_student(db_session, name="Student Two")

    pub_act1 = Activity(
        org_id=org1.id,
        created_by=leader.id,
        title="Code Sprint 2026",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.PUBLISHED,
    )
    draft_act1 = Activity(
        org_id=org1.id,
        created_by=leader.id,
        title="Secret Draft Event",
        type=ActivityType.GENERAL,
        status=ActivityStatus.DRAFT,
    )
    cancelled_act1 = Activity(
        org_id=org1.id,
        created_by=leader.id,
        title="Cancelled Event",
        type=ActivityType.GENERAL,
        status=ActivityStatus.CANCELLED,
    )
    pub_act2 = Activity(
        org_id=org2.id,
        created_by=leader.id,
        title="Robotics Expo",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
    )
    db_session.add_all([pub_act1, draft_act1, cancelled_act1, pub_act2])
    await db_session.flush()
    assert pub_act1.id is not None and draft_act1.id is not None
    assert cancelled_act1.id is not None and pub_act2.id is not None

    t0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    c_led_old, c_led_new, c_member_only, c_casual, c_deleted, c_dm = [
        uuid.uuid4() for _ in range(6)
    ]
    g_led_old = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=c_led_old,
        creator_user_id=leader.id,
        client_key="led-old",
        engine_client_key="eng-led-old",
        name="CESS Group",
        description="",
        provision_body={},
        status="active",
        org_id=org1.id,
        assistant_enabled=True,
        agent_sub=f"org-{org1.id}-assistant",
        assistant_synced_at=t0,
        created_at=t0,
        updated_at=t0,
    )
    g_led_new = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=c_led_new,
        creator_user_id=leader.id,
        client_key="led-new",
        engine_client_key="eng-led-new",
        name="Robotics Group",
        description="",
        provision_body={},
        status="active",
        org_id=org2.id,
        assistant_enabled=True,
        agent_sub=f"org-{org2.id}-assistant",
        assistant_synced_at=t0,
        created_at=t0 + timedelta(hours=2),
        updated_at=t0 + timedelta(hours=2),
    )
    g_member_only = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=c_member_only,
        creator_user_id=other_u.id,
        client_key="member-only",
        engine_client_key="eng-member-only",
        name="Member Only Assistant Group",
        description="",
        provision_body={},
        status="active",
        org_id=org1.id,
        assistant_enabled=True,
        agent_sub=f"org-{org1.id}-assistant",
        assistant_synced_at=t0,
        created_at=t0 + timedelta(hours=3),
        updated_at=t0 + timedelta(hours=3),
    )
    g_casual = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=c_casual,
        creator_user_id=leader.id,
        client_key="casual",
        engine_client_key="eng-casual",
        name="Casual Non-Assistant Group",
        description="",
        provision_body={},
        status="active",
        org_id=None,
        assistant_enabled=False,
        created_at=t0 + timedelta(hours=4),
        updated_at=t0 + timedelta(hours=4),
    )
    g_deleted = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=c_deleted,
        creator_user_id=leader.id,
        client_key="deleted-grp",
        engine_client_key="eng-deleted-grp",
        name="Deleted Assistant Group",
        description="",
        provision_body={},
        status="deleted",
        deleted_at=t0 + timedelta(hours=5),
        org_id=org1.id,
        assistant_enabled=True,
        agent_sub=f"org-{org1.id}-assistant",
        created_at=t0 + timedelta(hours=5),
        updated_at=t0 + timedelta(hours=5),
    )
    db_session.add_all([g_led_old, g_led_new, g_member_only, g_casual, g_deleted])
    await db_session.flush()
    db_session.add_all(
        [
            MessagingGroupActivity(group_id=g_led_old.id, activity_id=pub_act1.id),
            MessagingGroupActivity(group_id=g_led_old.id, activity_id=draft_act1.id),
            MessagingGroupActivity(group_id=g_led_old.id, activity_id=cancelled_act1.id),
            MessagingGroupActivity(group_id=g_led_new.id, activity_id=pub_act2.id),
        ]
    )
    await db_session.commit()

    # Seed Messaging Engine memberships including a direct room (must never be fetched).
    _seed_group_in_engine(fake_engine, conv_id=c_led_old, members={f"human:{leader.id}": "manager"})
    _seed_group_in_engine(fake_engine, conv_id=c_led_new, members={f"human:{leader.id}": "manager"})
    _seed_group_in_engine(
        fake_engine,
        conv_id=c_member_only,
        members={f"human:{other_u.id}": "manager", f"human:{leader.id}": "member"},
    )
    _seed_group_in_engine(fake_engine, conv_id=c_casual, members={f"human:{leader.id}": "manager"})
    _seed_group_in_engine(fake_engine, conv_id=c_deleted, members={f"human:{leader.id}": "manager"})
    _seed_group_in_engine(
        fake_engine,
        conv_id=c_dm,
        members={f"human:{leader.id}": "member", f"human:{other_u.id}": "member"},
        kind="direct",
    )

    resp = await client.get(
        "/api/messaging/assistant/led-groups",
        headers={"Authorization": f"Bearer {leader_tok}"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("cache-control") == "no-store"
    groups = resp.json()["groups"]

    # Deterministic order: created_at DESC -> g_led_new first, g_led_old second.
    assert [g["group_id"] for g in groups] == [str(g_led_new.id), str(g_led_old.id)]
    assert groups[0] == {
        "group_id": str(g_led_new.id),
        "conversation_id": str(c_led_new),
        "name": "Robotics Group",
        "org_id": org2.id,
        "org_name": "Robotics Club",
        "activity_ids": [pub_act2.id],
    }
    # Only PUBLIC_ACTIVITY_STATUSES (draft & cancelled excluded).
    assert groups[1]["activity_ids"] == [pub_act1.id]

    # Verify multi-page GET /v1/conversations?kind=group&limit=100 was paginated (5 group convs / page_size 2 -> 3 pages).
    inbox_calls = [
        r for r in fake_engine.recorded_requests if r["method"] == "GET" and r["path"] == "/v1/conversations"
    ]
    assert len(inbox_calls) == 3
    assert all(r["query"]["kind"] == "group" for r in inbox_calls)
    assert all(r["query"]["limit"] == "100" for r in inbox_calls)

    # Non-manager of any assistant group gets empty list
    resp_other = await client.get(
        "/api/messaging/assistant/led-groups",
        headers={"Authorization": f"Bearer {other_tok}"},
    )
    assert resp_other.status_code == 200
    assert [g["group_id"] for g in resp_other.json()["groups"]] == [str(g_member_only.id)]

    # Cursor loop guard raises EngineHTTPStatusError(502, "invalid_engine_response")
    fake_engine.fault_hook = lambda m, p, req: (
        httpx.Response(
            200,
            json={
                "conversations": [{"id": str(c_led_old), "kind": "group", "role": "manager"}],
                "next_cursor": "stuck-cursor",
            },
        )
        if m == "GET" and p == "/v1/conversations"
        else None
    )
    with pytest.raises(EngineHTTPStatusError) as exc_info:
        await msg_client.list_user_group_conversations(leader.id)
    assert exc_info.value.status_code == 502
    assert exc_info.value.error_code == "invalid_engine_response"

    # Missing or non-group `kind` MUST be rejected strictly with 502 invalid_engine_response
    for bad_item in (
        {"id": str(c_led_old), "role": "manager"},
        {"id": str(c_led_old), "kind": "direct", "role": "manager"},
    ):
        fake_engine.fault_hook = lambda m, p, req, item=bad_item: (
            httpx.Response(200, json={"conversations": [item]})
            if m == "GET" and p == "/v1/conversations"
            else None
        )
        with pytest.raises(EngineHTTPStatusError) as bad_kind_exc:
            await msg_client.list_user_group_conversations(leader.id)
        assert bad_kind_exc.value.status_code == 502
        assert bad_kind_exc.value.error_code == "invalid_engine_response"

    # Hard cap of _MAX_CONVERSATION_PAGES (10 pages) stops cleanly without infinite loop
    page_counter = 0

    def _always_more(m: str, p: str, req: httpx.Request):
        nonlocal page_counter
        if m == "GET" and p == "/v1/conversations":
            page_counter += 1
            return httpx.Response(
                200,
                json={
                    "conversations": [
                        {"id": str(uuid.uuid4()), "kind": "group", "role": "manager"}
                    ],
                    "next_cursor": f"cursor-{page_counter}",
                },
            )
        return None

    fake_engine.fault_hook = _always_more
    capped = await msg_client.list_user_group_conversations(leader.id)
    assert page_counter == 10
    assert len(capped) == 10


# ------------------------------------------------------------------
# 2. POST /api/messaging/assistant/draft-reply
# ------------------------------------------------------------------


async def test_draft_reply_auth_validation_lazy_sync_self_heal_rate_limit_and_outage(
    client, db_session, m4_env, monkeypatch, caplog
):
    fake_engine, fake_ai, _, _ = m4_env
    caplog.set_level(logging.DEBUG)

    org = Organization(name="CESS", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    leader, _, leader_tok = await _make_student(db_session, name="Leader Alice")
    leader2, _, leader2_tok = await _make_student(db_session, name="Leader Bob")
    student, _, student_tok = await _make_student(db_session, name="Plain Student")
    casual_mgr, _, casual_mgr_tok = await _make_student(db_session, name="Casual Manager")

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
        title="Unpublished Draft",
        type=ActivityType.GENERAL,
        status=ActivityStatus.DRAFT,
    )
    db_session.add_all([pub_act, draft_act])
    await db_session.flush()
    assert pub_act.id is not None and draft_act.id is not None

    c_unsynced = uuid.uuid4()
    c_casual = uuid.uuid4()
    c_l2 = uuid.uuid4()
    now = datetime.now(timezone.utc)

    # Leader 1 manages an UNSYNCED assistant-enabled group (assistant_synced_at=None)
    g_unsynced = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=c_unsynced,
        creator_user_id=leader.id,
        client_key="unsynced-grp",
        engine_client_key="eng-unsynced-grp",
        name="Code Sprint Room",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=f"org-{org.id}-assistant",
        assistant_initial_mode="auto",
        assistant_last_mode="mention_only",
        assistant_joined_seq=12,
        assistant_synced_at=None,
        created_at=now,
        updated_at=now,
    )
    g_casual = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=c_casual,
        creator_user_id=casual_mgr.id,
        client_key="casual-mgr-grp",
        engine_client_key="eng-casual-mgr-grp",
        name="Casual Hangout",
        description="",
        provision_body={},
        status="active",
        assistant_enabled=False,
        created_at=now,
        updated_at=now,
    )
    g_l2 = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=c_l2,
        creator_user_id=leader2.id,
        client_key="l2-grp",
        engine_client_key="eng-l2-grp",
        name="Bob Room",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=f"org-{org.id}-assistant",
        assistant_synced_at=now,
        created_at=now,
        updated_at=now,
    )
    db_session.add_all([g_unsynced, g_casual, g_l2])
    await db_session.flush()
    db_session.add_all(
        [
            MessagingGroupActivity(group_id=g_unsynced.id, activity_id=pub_act.id),
            MessagingGroupActivity(group_id=g_unsynced.id, activity_id=draft_act.id),
        ]
    )
    await db_session.commit()

    _seed_group_in_engine(
        fake_engine,
        conv_id=c_unsynced,
        members={f"human:{leader.id}": "manager", f"human:{student.id}": "member"},
    )
    _seed_group_in_engine(
        fake_engine, conv_id=c_casual, members={f"human:{casual_mgr.id}": "manager"}
    )
    _seed_group_in_engine(
        fake_engine, conv_id=c_l2, members={f"human:{leader2.id}": "manager"}
    )
    # Pre-register g_l2 in FakeAIEngine
    fake_ai.groups[str(g_l2.id)] = {"org_id": f"org-{org.id}", "mode": "auto"}

    # (a) Student & casual-group-only manager denied 403 not_a_group_leader with ZERO AI calls
    for tok in (student_tok, casual_mgr_tok):
        r_denied = await client.post(
            "/api/messaging/assistant/draft-reply",
            headers={"Authorization": f"Bearer {tok}"},
            json={"message_text": "Do I need a laptop?"},
        )
        assert r_denied.status_code == 403
        assert r_denied.json()["error"] == "not_a_group_leader"
    assert len(fake_ai.recorded) == 0

    # (b) Spoofing unknown fields or blank text rejected with 422 (extra="forbid")
    r_spoof = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={
            "message_text": "What room?",
            "led_groups": [{"group_id": "fake", "org_id": "org-999"}],
        },
    )
    assert r_spoof.status_code == 422

    r_blank = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={"message_text": "   \t\n  "},
    )
    assert r_blank.status_code == 422

    # (c) Leader 1 succeeds: lazy-syncs g_unsynced first (with effective_mode="mention_only", joined_seq=12),
    #     sends authoritative led_groups, returns save_targets & Cache-Control: no-store, NEVER logs DM text.
    secret_dm_marker = "CONFIDENTIAL_STUDENT_DM_PAYLOAD_9911"
    r_ok = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={
            "message_text": f"  {secret_dm_marker} where is the venue?  ",
            "recent_messages": [
                {"sender_role": "student", "text": "  Hi leader  "},
                {"sender_role": "leader", "text": "Hello!"},
            ],
            "activity_id": pub_act.id,
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.headers.get("cache-control") == "no-store"
    data = r_ok.json()
    assert data["outcome"] == "answer"
    assert data["draft_text"] == "Bring your laptop to Room B201 at 14:00."
    assert data["can_save_to_knowledge"] is True
    assert len(data["save_targets"]) == 1
    assert data["save_targets"][0]["group_id"] == str(g_unsynced.id)
    assert data["save_targets"][0]["activity_ids"] == [pub_act.id]

    # Verify lazy-sync PUT happened before POST /v1/draft-reply and persisted assistant_synced_at
    assert str(g_unsynced.id) in fake_ai.groups
    assert fake_ai.groups[str(g_unsynced.id)]["mode"] == "mention_only"
    assert fake_ai.groups[str(g_unsynced.id)]["agent_joined_seq"] == 12
    await db_session.refresh(g_unsynced)
    assert g_unsynced.assistant_synced_at is not None

    assert len(fake_ai.draft_requests) == 1
    sent_body = fake_ai.draft_requests[0]["body"]
    assert sent_body["message_text"] == f"{secret_dm_marker} where is the venue?"
    assert sent_body["recent_messages"] == [
        {"sender_role": "student", "text": "Hi leader"},
        {"sender_role": "leader", "text": "Hello!"},
    ]
    assert sent_body["led_groups"] == [
        {
            "group_id": str(g_unsynced.id),
            "org_id": f"org-{org.id}",
            "name": "Code Sprint Room",
            "activity_ids": [pub_act.id],
        }
    ]
    assert sent_body["activity_id"] == pub_act.id
    assert secret_dm_marker not in caplog.text

    # (d) Self-heal ONCE on AI Engine 409 group_not_synced
    heal_attempts = 0

    def _require_resync_once(body: dict[str, Any], claims: dict[str, Any]) -> httpx.Response:
        nonlocal heal_attempts
        heal_attempts += 1
        if heal_attempts == 1:
            return httpx.Response(409, json={"error": "group_not_synced"})
        return httpx.Response(
            200,
            json={
                "outcome": "undecided",
                "draft_text": "We haven't confirmed that yet.",
                "note": "Pending organizer decision",
                "source_label": "Code Sprint Room",
                "sources": [],
                "topic": "snacks",
                "activity_id": None,
                "can_save_to_knowledge": False,
            },
        )

    fake_ai.groups.pop(str(g_unsynced.id), None)
    fake_ai.draft_handler = _require_resync_once
    r_healed = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={"message_text": "Are snacks provided?"},
    )
    assert r_healed.status_code == 200, r_healed.text
    assert r_healed.json()["outcome"] == "undecided"
    assert heal_attempts == 2
    assert str(g_unsynced.id) in fake_ai.groups
    fake_ai.draft_handler = None

    # (e) Per-user rate limit returns 429 rate_limited without affecting leader2
    reset_draft_reply_rate_limit()
    monkeypatch.setattr(settings, "AI_DRAFT_REPLY_RATE_LIMIT_PER_MINUTE", 2)
    draft_calls_before = len(fake_ai.draft_requests)
    for _ in range(2):
        r_rl = await client.post(
            "/api/messaging/assistant/draft-reply",
            headers={"Authorization": f"Bearer {leader_tok}"},
            json={"message_text": "Quick question?"},
        )
        assert r_rl.status_code == 200
    r_limited = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={"message_text": "Third question?"},
    )
    assert r_limited.status_code == 429
    assert r_limited.json()["error"] == "rate_limited"
    assert len(fake_ai.draft_requests) == draft_calls_before + 2

    # Leader 2 still succeeds under their own bucket
    r_l2 = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader2_tok}"},
        json={"message_text": "Leader 2 question?"},
    )
    assert r_l2.status_code == 200

    # (f) AI Engine outage / timeout returns 503 draft_unavailable
    reset_draft_reply_rate_limit()
    fake_ai.fault_hook = lambda m, p, req: (
        httpx.ReadTimeout("timed out") if p == "/v1/draft-reply" else None
    )
    r_timeout = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={"message_text": "Will this timeout cleanly?"},
    )
    assert r_timeout.status_code == 503
    assert r_timeout.json()["error"] == "draft_unavailable"

    fake_ai.fault_hook = lambda m, p, req: (
        httpx.Response(503, json={"error": "assistant_busy"})
        if p == "/v1/draft-reply"
        else None
    )
    r_busy = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={"message_text": "Busy engine?"},
    )
    assert r_busy.status_code == 503
    assert r_busy.json()["error"] == "draft_unavailable"
    fake_ai.fault_hook = None

    # (g) AI_ENGINE_ENABLED=False (ai_client=None) returns 503 assistant_unavailable
    app.dependency_overrides[get_optional_ai_client] = lambda: None
    r_disabled = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={"message_text": "Disabled AI?"},
    )
    assert r_disabled.status_code == 503
    assert r_disabled.json()["error"] == "assistant_unavailable"


# ------------------------------------------------------------------
# 3. Non-blocking Activity-Edit Conflict Re-check Hooks
# ------------------------------------------------------------------


async def test_activity_edit_conflict_recheck_hooks_and_nonblocking_outage(
    client, db_session, m4_env
):
    _, fake_ai, _, ai_client = m4_env

    org_with_ai = Organization(name="AI Org", is_active=True)
    org_no_ai = Organization(name="No AI Org", is_active=True)
    db_session.add_all([org_with_ai, org_no_ai])
    await db_session.flush()
    assert org_with_ai.id is not None and org_no_ai.id is not None

    pres, pres_s, pres_tok = await _make_student(db_session, name="Activity President")
    assert pres_s.id is not None
    db_session.add_all(
        [
            OrganizationRole(
                student_id=pres_s.id,
                org_id=org_with_ai.id,
                role=OrgRole.PRESIDENT,
                is_active=True,
            ),
            OrganizationRole(
                student_id=pres_s.id,
                org_id=org_no_ai.id,
                role=OrgRole.PRESIDENT,
                is_active=True,
            ),
        ]
    )

    now = datetime.now(timezone.utc)
    draft_act = Activity(
        org_id=org_with_ai.id,
        created_by=pres.id,
        title="Spring Hackathon",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.DRAFT,
        registration_open=now - timedelta(days=1),
        registration_close=now + timedelta(days=5),
    )
    no_ai_pub_act = Activity(
        org_id=org_no_ai.id,
        created_by=pres.id,
        title="No AI Club Talk",
        type=ActivityType.GENERAL,
        status=ActivityStatus.PUBLISHED,
        registration_open=now - timedelta(days=1),
        registration_close=now + timedelta(days=5),
    )
    db_session.add_all([draft_act, no_ai_pub_act])
    await db_session.flush()
    assert draft_act.id is not None and no_ai_pub_act.id is not None

    # Link an active assistant-enabled group to draft_act in org_with_ai
    grp = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        creator_user_id=pres.id,
        client_key="hack-grp",
        engine_client_key="eng-hack-grp",
        name="Hackathon Chat",
        description="",
        provision_body={},
        status="active",
        org_id=org_with_ai.id,
        assistant_enabled=True,
        agent_sub=f"org-{org_with_ai.id}-assistant",
        assistant_synced_at=now,
        created_at=now,
        updated_at=now,
    )
    db_session.add(grp)
    await db_session.flush()
    db_session.add(MessagingGroupActivity(group_id=grp.id, activity_id=draft_act.id))
    await db_session.commit()

    auth_hdr = {"Authorization": f"Bearer {pres_tok}"}
    d1 = (now + timedelta(days=10)).date()
    d2 = (now + timedelta(days=11)).date()
    d3 = (now + timedelta(days=12)).date()

    # (a) Editing a DRAFT activity does NOT fire recheck
    r_add_draft = await client.post(
        f"/api/activities/{draft_act.id}/sessions",
        headers=auth_hdr,
        json={
            "session_date": d1.isoformat(),
            "location": "Room A101",
            "start_time": datetime(d1.year, d1.month, d1.day, 10, 0, tzinfo=timezone.utc).isoformat(),
            "end_time": datetime(d1.year, d1.month, d1.day, 12, 0, tzinfo=timezone.utc).isoformat(),
        },
    )
    assert r_add_draft.status_code == 201, r_add_draft.text
    s1_id = r_add_draft.json()["id"]

    r_stamp_draft = await client.post(
        f"/api/activities/{draft_act.id}/stamp-rules",
        headers=auth_hdr,
        json={
            "rule_type": "ALL_SESSIONS",
            "name": "Attend All",
            "description": "Attend every session",
        },
    )
    assert r_stamp_draft.status_code == 201, r_stamp_draft.text
    assert len(fake_ai.recheck_requests) == 0

    # (b) Publishing the DRAFT activity DOES fire recheck (`activity_published`)
    r_pub = await client.patch(
        f"/api/activities/{draft_act.id}/publish",
        headers=auth_hdr,
    )
    assert r_pub.status_code == 200, r_pub.text
    assert len(fake_ai.recheck_requests) == 1
    assert fake_ai.recheck_requests[-1]["activity_id"] == draft_act.id
    assert fake_ai.recheck_requests[-1]["body"]["org_id"] == f"org-{org_with_ai.id}"
    assert fake_ai.recheck_requests[-1]["body"]["group_ids"] == [str(grp.id)]
    assert fake_ai.recheck_requests[-1]["body"]["reason"] == "activity_published"
    assert fake_ai.recheck_requests[-1]["body"]["activity_version"] is not None

    # (c) add_session on PUBLISHED activity fires `session_added`
    r_add_pub = await client.post(
        f"/api/activities/{draft_act.id}/sessions",
        headers=auth_hdr,
        json={
            "session_date": d2.isoformat(),
            "location": "Room B202",
            "start_time": datetime(d2.year, d2.month, d2.day, 10, 0, tzinfo=timezone.utc).isoformat(),
            "end_time": datetime(d2.year, d2.month, d2.day, 12, 0, tzinfo=timezone.utc).isoformat(),
        },
    )
    assert r_add_pub.status_code == 201, r_add_pub.text
    s2_id = r_add_pub.json()["id"]
    assert fake_ai.recheck_requests[-1]["body"]["reason"] == "session_added"

    # (d) update_session on PUBLISHED activity fires `session_updated`
    r_upd_pub = await client.patch(
        f"/api/activities/{draft_act.id}/sessions/{s2_id}",
        headers=auth_hdr,
        json={
            "session_date": d2.isoformat(),
            "location": "Room C303",
            "start_time": datetime(d2.year, d2.month, d2.day, 14, 0, tzinfo=timezone.utc).isoformat(),
            "end_time": datetime(d2.year, d2.month, d2.day, 16, 0, tzinfo=timezone.utc).isoformat(),
        },
    )
    assert r_upd_pub.status_code == 200, r_upd_pub.text
    assert fake_ai.recheck_requests[-1]["body"]["reason"] == "session_updated"

    # (e) delete_session on PUBLISHED activity fires `session_deleted`
    r_del_pub = await client.delete(
        f"/api/activities/{draft_act.id}/sessions/{s2_id}",
        headers=auth_hdr,
    )
    assert r_del_pub.status_code == 200, r_del_pub.text
    assert fake_ai.recheck_requests[-1]["body"]["reason"] == "session_deleted"

    # (f) update_registration_close on PUBLISHED activity fires `registration_close_updated`
    r_close = await client.patch(
        f"/api/activities/{draft_act.id}/registration-close",
        headers=auth_hdr,
        json={"registration_close": (now + timedelta(days=6)).isoformat()},
    )
    assert r_close.status_code == 200, r_close.text
    assert fake_ai.recheck_requests[-1]["body"]["reason"] == "registration_close_updated"

    # (g) Direct verification of `stamp_rule_added` helper on published activity + skip when org has zero AI groups
    fired = await notify_activity_updated(
        activity_id=draft_act.id,
        reason="stamp_rule_added",
        ai_client=ai_client,
    )
    assert fired is True
    assert fake_ai.recheck_requests[-1]["body"]["reason"] == "stamp_rule_added"

    count_before_no_ai = len(fake_ai.recheck_requests)
    skipped = await notify_activity_updated(
        activity_id=no_ai_pub_act.id,
        reason="session_added",
        ai_client=ai_client,
    )
    assert skipped is False
    assert len(fake_ai.recheck_requests) == count_before_no_ai

    # (h) AI Engine timeout / 500 during activity edit NEVER fails the activity endpoint!
    fake_ai.fault_hook = lambda m, p, req: (
        httpx.ReadTimeout("ai down") if p.endswith("/recheck-conflicts") else None
    )
    r_outage_add = await client.post(
        f"/api/activities/{draft_act.id}/sessions",
        headers=auth_hdr,
        json={
            "session_date": d3.isoformat(),
            "location": "Room D404",
            "start_time": datetime(d3.year, d3.month, d3.day, 10, 0, tzinfo=timezone.utc).isoformat(),
            "end_time": datetime(d3.year, d3.month, d3.day, 12, 0, tzinfo=timezone.utc).isoformat(),
        },
    )
    assert r_outage_add.status_code == 201, r_outage_add.text

    fake_ai.fault_hook = lambda m, p, req: (
        httpx.Response(500, json={"error": "internal"})
        if p.endswith("/recheck-conflicts")
        else None
    )
    r_outage_upd = await client.patch(
        f"/api/activities/{draft_act.id}/sessions/{s1_id}",
        headers=auth_hdr,
        json={
            "session_date": d1.isoformat(),
            "location": "Room A102",
            "start_time": datetime(d1.year, d1.month, d1.day, 11, 0, tzinfo=timezone.utc).isoformat(),
            "end_time": datetime(d1.year, d1.month, d1.day, 13, 0, tzinfo=timezone.utc).isoformat(),
        },
    )
    assert r_outage_upd.status_code == 200, r_outage_upd.text
    fake_ai.fault_hook = None


# ------------------------------------------------------------------
# 4. Outage-Deferred Group Sync Sweep (Batch, Circuit Breaker, Conflict, Barrier Races)
# ------------------------------------------------------------------


async def test_sweep_unsynced_groups_effective_mode_conflict_skip_and_circuit_breaker(
    db_session, m4_env
):
    _, fake_ai, _, ai_client = m4_env

    org = Organization(name="Sweep Org", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    creator, _, _ = await _make_student(db_session, name="Sweep Creator")
    base_ts = datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)

    g1 = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        creator_user_id=creator.id,
        client_key="sw-1",
        engine_client_key="eng-sw-1",
        name="Unsynced First",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=f"org-{org.id}-assistant",
        assistant_initial_mode="auto",
        assistant_last_mode="mention_only",
        assistant_joined_seq=21,
        assistant_synced_at=None,
        created_at=base_ts,
        updated_at=base_ts,
    )
    g2_conflict = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        creator_user_id=creator.id,
        client_key="sw-2",
        engine_client_key="eng-sw-2",
        name="Unsynced Conflict",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=f"org-{org.id}-assistant",
        assistant_initial_mode="off",
        assistant_last_mode=None,
        assistant_joined_seq=3,
        assistant_synced_at=None,
        created_at=base_ts + timedelta(minutes=1),
        updated_at=base_ts + timedelta(minutes=1),
    )
    g3_after_conflict = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        creator_user_id=creator.id,
        client_key="sw-3",
        engine_client_key="eng-sw-3",
        name="Unsynced Third",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=f"org-{org.id}-assistant",
        assistant_initial_mode="off",
        assistant_last_mode=None,
        assistant_joined_seq=5,
        assistant_synced_at=None,
        created_at=base_ts + timedelta(minutes=2),
        updated_at=base_ts + timedelta(minutes=2),
    )
    g_already_synced = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        creator_user_id=creator.id,
        client_key="sw-already",
        engine_client_key="eng-sw-already",
        name="Already Synced",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=f"org-{org.id}-assistant",
        assistant_synced_at=base_ts,
        created_at=base_ts,
        updated_at=base_ts,
    )
    db_session.add_all([g1, g2_conflict, g3_after_conflict, g_already_synced])
    await db_session.commit()

    # Inject 409 conflict on g2_conflict; g1 and g3 must still sync cleanly
    fake_ai.fault_hook = lambda m, p, req: (
        httpx.Response(409, json={"error": "group_conflict"})
        if m == "PUT" and p == f"/v1/groups/{g2_conflict.id}"
        else None
    )

    counts = await sweep_unsynced_assistant_groups(ai_client=ai_client, batch_size=20)
    assert counts == {
        "synced": 2,
        "skipped_conflict": 1,
        "compensated_deleted": 0,
        "aborted_unavailable": 0,
    }
    assert fake_ai.groups[str(g1.id)]["mode"] == "mention_only"
    assert fake_ai.groups[str(g1.id)]["agent_joined_seq"] == 21
    assert fake_ai.groups[str(g3_after_conflict.id)]["mode"] == "off"
    assert fake_ai.groups[str(g3_after_conflict.id)]["agent_joined_seq"] == 5
    assert str(g_already_synced.id) not in fake_ai.groups

    await db_session.refresh(g1)
    await db_session.refresh(g2_conflict)
    await db_session.refresh(g3_after_conflict)
    assert g1.assistant_synced_at is not None
    assert g2_conflict.assistant_synced_at is None
    assert g3_after_conflict.assistant_synced_at is not None

    # Circuit breaker: add two more unsynced groups and fail first PUT with 503
    g4 = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        creator_user_id=creator.id,
        client_key="sw-4",
        engine_client_key="eng-sw-4",
        name="Outage A",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=f"org-{org.id}-assistant",
        assistant_synced_at=None,
        created_at=base_ts + timedelta(minutes=3),
        updated_at=base_ts + timedelta(minutes=3),
    )
    g5 = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        creator_user_id=creator.id,
        client_key="sw-5",
        engine_client_key="eng-sw-5",
        name="Outage B",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=f"org-{org.id}-assistant",
        assistant_synced_at=None,
        created_at=base_ts + timedelta(minutes=4),
        updated_at=base_ts + timedelta(minutes=4),
    )
    db_session.add_all([g4, g5])
    await db_session.commit()

    put_paths: list[str] = []

    def _outage_on_all(m: str, p: str, req: httpx.Request):
        if m == "PUT":
            put_paths.append(p)
            return httpx.Response(503, json={"error": "down"})
        return None

    fake_ai.fault_hook = _outage_on_all
    counts2 = await sweep_unsynced_assistant_groups(ai_client=ai_client, batch_size=20)
    assert counts2 == {
        "synced": 0,
        "skipped_conflict": 0,
        "compensated_deleted": 0,
        "aborted_unavailable": 1,
    }
    # Must break immediately on first 503 (only 1 PUT attempted, NOT 3!)
    assert len(put_paths) == 1
    fake_ai.fault_hook = None


class _BarrierSweepAIClient:
    """Deterministic barrier-synchronized AI double pausing inside PUT /v1/groups/{id}."""

    def __init__(self, *, put_entered: asyncio.Event, release_put: asyncio.Event) -> None:
        self._put_entered = put_entered
        self._release_put = release_put
        self.groups: dict[str, dict[str, Any]] = {}
        self.delete_calls: list[str] = []
        self.patch_calls: list[tuple[str, str]] = []

    async def register_group(
        self,
        *,
        group_id: str,
        org_id: str,
        conversation_id: str,
        agent_sub: str,
        agent_joined_seq: int = 0,
        mode: str = "auto",
        actor_id: Optional[str] = None,
    ) -> None:
        existing = self.groups.get(group_id)
        if existing is None:
            self.groups[group_id] = {
                "org_id": org_id,
                "conversation_id": conversation_id,
                "agent_sub": agent_sub,
                "agent_joined_seq": agent_joined_seq,
                "mode": mode,
            }
        elif (
            existing["org_id"] != org_id
            or existing["conversation_id"] != conversation_id
            or existing["agent_sub"] != agent_sub
        ):
            raise AIEngineConflictError("AI Engine reported group registration conflict")
        self._put_entered.set()
        await asyncio.wait_for(self._release_put.wait(), timeout=WAIT_TIMEOUT)

    async def delete_group(
        self,
        *,
        group_id: str,
        actor_id: Optional[str] = None,
    ) -> None:
        self.delete_calls.append(group_id)
        self.groups.pop(group_id, None)

    async def update_group_settings(
        self,
        *,
        group_id: str,
        mode: Optional[str] = None,
        paused_until: Optional[str] = None,
        include_paused_until: bool = False,
        actor_id: Optional[str] = None,
    ) -> None:
        assert mode is not None
        self.patch_calls.append((group_id, mode))
        if group_id in self.groups:
            self.groups[group_id]["mode"] = mode


class _SimpleDeleteMessagingDouble:
    """Minimal Messaging double for concurrent MessagingService.delete_group in NullPool race test."""

    def __init__(self, *, members: list[EngineMember]) -> None:
        self._members = list(members)

    async def list_all_members_as_service(self, conversation_id: str) -> list[EngineMember]:
        return list(self._members)

    async def delete_group(self, conversation_id: str) -> int:
        return 204


async def test_sweep_real_postgres_barrier_races_delete_compensation_and_mode_patch(postgres_url):
    """Real-PostgreSQL (NullPool + isolated schema + asyncio.Barrier/Event) concurrency tests:
    Case 1: Concurrent delete_group while sweep PUT is in flight -> compensating DELETE, zero orphans.
    Case 2: Concurrent assistant_last_mode change while sweep PUT is in flight -> best-effort PATCH /settings.
    """
    schema = f"ai_sweep_race_{uuid.uuid4().hex}"
    admin_engine = create_async_engine(postgres_url, poolclass=NullPool)
    engine = create_async_engine(
        postgres_url,
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        async with engine.connect() as conn:
            await conn.run_sync(migrate)

        now = datetime.now(timezone.utc)
        uid = str(uuid.uuid4())
        gid_del = uuid.uuid4()
        cid_del = uuid.uuid4()
        gid_mode = uuid.uuid4()
        cid_mode = uuid.uuid4()

        async with maker() as s:
            user = User(
                id=uid,
                email=f"{uid[:8]}@nuist.edu.cn",
                password_hash="x",
                name="Race Leader",
                user_type=UserType.STUDENT,
                is_active=True,
            )
            org = Organization(name="Race Org", is_active=True)
            s.add_all([user, org])
            await s.flush()
            assert org.id is not None

            s.add(
                MessagingGroup(
                    id=gid_del,
                    conversation_id=cid_del,
                    creator_user_id=uid,
                    client_key="race-del",
                    engine_client_key=f"eng-{gid_del.hex}",
                    name="Delete During Sweep",
                    description="",
                    provision_body={},
                    status="active",
                    org_id=org.id,
                    assistant_enabled=True,
                    agent_sub=f"org-{org.id}-assistant",
                    assistant_initial_mode="auto",
                    assistant_synced_at=None,
                    created_at=now,
                    updated_at=now,
                )
            )
            await s.commit()

        # --- Case 1: Concurrent delete_group during sweep PUT -> compensating DELETE ---
        put_entered_1 = asyncio.Event()
        release_put_1 = asyncio.Event()
        barrier_1 = asyncio.Barrier(2)

        class _BarrierDeleteAIClient(_BarrierSweepAIClient):
            async def register_group(self, **kwargs: Any) -> None:
                gid_key = kwargs["group_id"]
                if gid_key not in self.groups:
                    self.groups[gid_key] = dict(kwargs)
                await asyncio.wait_for(barrier_1.wait(), timeout=WAIT_TIMEOUT)
                await asyncio.wait_for(self._release_put.wait(), timeout=WAIT_TIMEOUT)

        ai_race_1 = _BarrierDeleteAIClient(
            put_entered=put_entered_1, release_put=release_put_1
        )
        msg_double = _SimpleDeleteMessagingDouble(
            members=[EngineMember(f"human:{uid}", "human", uid, "manager", now.isoformat())]
        )
        msg_svc = MessagingService(
            engine_client=msg_double,  # type: ignore[arg-type]
            ai_client=ai_race_1,  # type: ignore[arg-type]
            session_maker=maker,
        )

        sweep_task_1 = asyncio.create_task(
            sweep_unsynced_assistant_groups(
                ai_client=ai_race_1,  # type: ignore[arg-type]
                session_maker=maker,
            )
        )
        # Synchronize via asyncio.Barrier so sweep is guaranteed paused inside PUT /v1/groups/{gid_del}
        await asyncio.wait_for(barrier_1.wait(), timeout=WAIT_TIMEOUT)
        assert str(gid_del) in ai_race_1.groups

        # Delete the group while sweep's PUT is in flight!
        await msg_svc.delete_group(caller=user, conversation_id=str(cid_del))

        # Release sweep into Phase 3 FOR UPDATE -> must detect deleted status and issue compensating DELETE!
        release_put_1.set()
        counts_1 = await asyncio.wait_for(sweep_task_1, timeout=WAIT_TIMEOUT)
        assert counts_1 == {
            "synced": 0,
            "skipped_conflict": 0,
            "compensated_deleted": 1,
            "aborted_unavailable": 0,
        }
        assert str(gid_del) not in ai_race_1.groups
        assert ai_race_1.delete_calls.count(str(gid_del)) >= 1

        # --- Case 2: Concurrent assistant_last_mode update during sweep PUT -> PATCH /settings ---
        async with maker() as s:
            s.add(
                MessagingGroup(
                    id=gid_mode,
                    conversation_id=cid_mode,
                    creator_user_id=uid,
                    client_key="race-mode",
                    engine_client_key=f"eng-{gid_mode.hex}",
                    name="Mode Change During Sweep",
                    description="",
                    provision_body={},
                    status="active",
                    org_id=org.id,
                    assistant_enabled=True,
                    agent_sub=f"org-{org.id}-assistant",
                    assistant_initial_mode="auto",
                    assistant_last_mode=None,
                    assistant_synced_at=None,
                    created_at=now,
                    updated_at=now,
                )
            )
            await s.commit()

        put_entered_2 = asyncio.Event()
        release_put_2 = asyncio.Event()
        barrier_2 = asyncio.Barrier(2)

        class _BarrierModeAIClient(_BarrierSweepAIClient):
            async def register_group(self, **kwargs: Any) -> None:
                gid_key = kwargs["group_id"]
                if gid_key not in self.groups:
                    self.groups[gid_key] = dict(kwargs)
                await asyncio.wait_for(barrier_2.wait(), timeout=WAIT_TIMEOUT)
                await asyncio.wait_for(self._release_put.wait(), timeout=WAIT_TIMEOUT)

        ai_race_2 = _BarrierModeAIClient(
            put_entered=put_entered_2, release_put=release_put_2
        )
        sweep_task_2 = asyncio.create_task(
            sweep_unsynced_assistant_groups(
                ai_client=ai_race_2,  # type: ignore[arg-type]
                session_maker=maker,
            )
        )
        # Wait until sweep is inside PUT (having sent mode="auto")
        await asyncio.wait_for(barrier_2.wait(), timeout=WAIT_TIMEOUT)
        assert ai_race_2.groups[str(gid_mode)]["mode"] == "auto"

        # Commit a concurrent mode change in PostgreSQL while PUT is in flight
        async with maker() as s:
            row = (
                await s.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == gid_mode)
                    .with_for_update()
                )
            ).one()
            row.assistant_last_mode = "mention_only"
            s.add(row)
            await s.commit()

        # Release sweep into Phase 3 -> commits assistant_synced_at and patches AI Engine mode!
        release_put_2.set()
        counts_2 = await asyncio.wait_for(sweep_task_2, timeout=WAIT_TIMEOUT)
        assert counts_2 == {
            "synced": 1,
            "skipped_conflict": 0,
            "compensated_deleted": 0,
            "aborted_unavailable": 0,
        }
        assert ai_race_2.patch_calls == [(str(gid_mode), "mention_only")]
        assert ai_race_2.groups[str(gid_mode)]["mode"] == "mention_only"

        async with maker() as s:
            final_row = (
                await s.exec(select(MessagingGroup).where(MessagingGroup.id == gid_mode))
            ).one()
            assert final_row.assistant_synced_at is not None
    finally:
        await engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()


# ------------------------------------------------------------------
# 5. Cross-Family Review Regression Tests
# ------------------------------------------------------------------


async def test_pure_non_manager_member_gets_empty_led_groups(client, db_session, m4_env):
    fake_engine, _, _, _ = m4_env

    org = Organization(name="Member Only Org", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    leader, _, _ = await _make_student(db_session, name="Real Leader")
    pure_member, _, pure_member_tok = await _make_student(db_session, name="Pure Member")

    conv_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    grp = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=conv_id,
        creator_user_id=leader.id,
        client_key="pure-member-grp",
        engine_client_key="eng-pure-member-grp",
        name="Assistant Room",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=f"org-{org.id}-assistant",
        assistant_synced_at=now,
        created_at=now,
        updated_at=now,
    )
    db_session.add(grp)
    await db_session.commit()

    _seed_group_in_engine(
        fake_engine,
        conv_id=conv_id,
        members={f"human:{leader.id}": "manager", f"human:{pure_member.id}": "member"},
    )

    resp = await client.get(
        "/api/messaging/assistant/led-groups",
        headers={"Authorization": f"Bearer {pure_member_tok}"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.json() == {"groups": []}


async def test_draft_reply_cache_control_no_store_on_error_responses(
    client, db_session, m4_env
):
    fake_engine, fake_ai, _, _ = m4_env

    org = Organization(name="Header Org", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    leader, _, leader_tok = await _make_student(db_session, name="Header Leader")
    student, _, student_tok = await _make_student(db_session, name="Header Student")

    conv_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    grp = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=conv_id,
        creator_user_id=leader.id,
        client_key="hdr-grp",
        engine_client_key="eng-hdr-grp",
        name="Header Room",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=f"org-{org.id}-assistant",
        assistant_synced_at=now,
        created_at=now,
        updated_at=now,
    )
    db_session.add(grp)
    await db_session.commit()

    _seed_group_in_engine(
        fake_engine,
        conv_id=conv_id,
        members={f"human:{leader.id}": "manager", f"human:{student.id}": "member"},
    )
    fake_ai.groups[str(grp.id)] = {"org_id": f"org-{org.id}", "mode": "auto"}

    # 403 not_a_group_leader
    r_403 = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {student_tok}"},
        json={"message_text": "When does it start?"},
    )
    assert r_403.status_code == 403
    assert r_403.headers.get("cache-control") == "no-store"

    # 422 FastAPI validation error (extra field / blank text)
    r_422 = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={"message_text": "   "},
    )
    assert r_422.status_code == 422
    assert r_422.headers.get("cache-control") == "no-store"

    # 503 draft_unavailable on upstream AI outage
    fake_ai.fault_hook = lambda m, p, req: (
        httpx.Response(503, json={"error": "upstream_down"})
        if p == "/v1/draft-reply"
        else None
    )
    r_503 = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={"message_text": "Where is Room B201?"},
    )
    assert r_503.status_code == 503
    assert r_503.json()["error"] == "draft_unavailable"
    assert r_503.headers.get("cache-control") == "no-store"
    fake_ai.fault_hook = None


async def test_draft_reply_persistent_409_auth_errors_sanitization_and_50_group_cap(
    client, db_session, m4_env
):
    fake_engine, fake_ai, _, _ = m4_env

    org = Organization(name="Cap Org", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    leader, _, leader_tok = await _make_student(db_session, name="Many Groups Leader")
    base_ts = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)

    # Create 55 active assistant-enabled groups managed by leader (newest-first ordering).
    groups: list[MessagingGroup] = []
    for i in range(55):
        cid = uuid.uuid4()
        ts = base_ts + timedelta(minutes=i)
        grp = MessagingGroup(
            id=uuid.uuid4(),
            conversation_id=cid,
            creator_user_id=leader.id,
            client_key=f"cap-grp-{i}",
            engine_client_key=f"eng-cap-grp-{i}",
            name=f"Group {i:02d}",
            description="",
            provision_body={},
            status="active",
            org_id=org.id,
            assistant_enabled=True,
            agent_sub=f"org-{org.id}-assistant",
            assistant_synced_at=ts,
            created_at=ts,
            updated_at=ts,
        )
        groups.append(grp)
        _seed_group_in_engine(fake_engine, conv_id=cid, members={f"human:{leader.id}": "manager"})
        fake_ai.groups[str(grp.id)] = {"org_id": f"org-{org.id}", "mode": "auto"}

    db_session.add_all(groups)
    await db_session.commit()

    # (a) >50 led groups caps payload cleanly at 50 newest-first without 422
    r_cap = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={"message_text": "Any updates?"},
    )
    assert r_cap.status_code == 200, r_cap.text
    sent_groups = fake_ai.draft_requests[-1]["body"]["led_groups"]
    assert len(sent_groups) == 50
    expected_newest_50 = [str(g.id) for g in reversed(groups)][0:50]
    assert [g["group_id"] for g in sent_groups] == expected_newest_50
    assert len(r_cap.json()["save_targets"]) == 50

    # (b) Persistent 409 group_not_synced after 1 self-heal retry maps to 503 draft_unavailable
    attempts = 0

    def _always_not_synced(body: dict[str, Any], claims: dict[str, Any]) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            409,
            json={"error": "group_not_synced", "message": "INTERNAL_RAW_DETAIL_LEAK"},
        )

    fake_ai.draft_handler = _always_not_synced
    r_persist_409 = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={"message_text": "Still not synced?"},
    )
    assert attempts == 2
    assert r_persist_409.status_code == 503
    assert r_persist_409.headers.get("cache-control") == "no-store"
    assert r_persist_409.json()["error"] == "draft_unavailable"
    assert "INTERNAL_RAW_DETAIL_LEAK" not in r_persist_409.text

    # (c) Non-synced 409/422 never leak arbitrary upstream message strings verbatim
    fake_ai.draft_handler = lambda body, claims: httpx.Response(
        422,
        json={"error": "bad_payload", "message": "SECRET_UPSTREAM_STACKTRACE"},
    )
    r_sanitized_422 = await client.post(
        "/api/messaging/assistant/draft-reply",
        headers={"Authorization": f"Bearer {leader_tok}"},
        json={"message_text": "Sanitize me?"},
    )
    assert r_sanitized_422.status_code == 422
    assert r_sanitized_422.json()["error"] == "bad_payload"
    assert "SECRET_UPSTREAM_STACKTRACE" not in r_sanitized_422.text
    fake_ai.draft_handler = None

    # (d) 401 and 403 from AI Engine map to 503 draft_unavailable
    for bad_status in (401, 403):
        fake_ai.fault_hook = lambda m, p, req, st=bad_status: (
            httpx.Response(st, json={"error": "unauthorized", "message": "bad jwt"})
            if p == "/v1/draft-reply"
            else None
        )
        r_auth_err = await client.post(
            "/api/messaging/assistant/draft-reply",
            headers={"Authorization": f"Bearer {leader_tok}"},
            json={"message_text": "Auth check?"},
        )
        assert r_auth_err.status_code == 503
        assert r_auth_err.headers.get("cache-control") == "no-store"
        assert r_auth_err.json()["error"] == "draft_unavailable"
    fake_ai.fault_hook = None


async def test_activity_version_content_addressed_team_schedule_hook_and_no_open_tx(
    client, db_session, m4_env
):
    _, fake_ai, _, _ = m4_env

    org = Organization(name="Version Org", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    pres, pres_s, pres_tok = await _make_student(db_session, name="Version President")
    assert pres_s.id is not None
    db_session.add(
        OrganizationRole(
            student_id=pres_s.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )

    now = datetime.now(timezone.utc)
    d1 = (now + timedelta(days=10)).date()
    d2 = (now + timedelta(days=11)).date()
    d3 = (now + timedelta(days=12)).date()

    pub_act = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Content Hash Event",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.PUBLISHED,
        registration_open=now - timedelta(days=1),
        registration_close=now + timedelta(days=4),
        start_date=datetime(d1.year, d1.month, d1.day, 10, 0, tzinfo=timezone.utc),
        end_date=datetime(d1.year, d1.month, d1.day, 12, 0, tzinfo=timezone.utc),
    )
    team_act = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Team Hack Challenge",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.PUBLISHED,
        registration_mode="TEAM",
        team_size_min=2,
        team_size_max=4,
        max_teams=10,
        team_grace_seconds=3600,
        registration_open=now - timedelta(days=1),
        registration_close=now + timedelta(days=5),
        start_date=datetime(d2.year, d2.month, d2.day, 10, 0, tzinfo=timezone.utc),
        end_date=datetime(d2.year, d2.month, d2.day, 12, 0, tzinfo=timezone.utc),
    )
    db_session.add_all([pub_act, team_act])
    await db_session.flush()
    assert pub_act.id is not None and team_act.id is not None

    team_sess = ActivitySession(
        activity_id=team_act.id,
        session_number=1,
        session_date=d2,
        location="Hall A",
        start_time=datetime(d2.year, d2.month, d2.day, 10, 0, tzinfo=timezone.utc),
        end_time=datetime(d2.year, d2.month, d2.day, 12, 0, tzinfo=timezone.utc),
        status=SessionStatus.SCHEDULED,
    )
    grp = MessagingGroup(
        id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        creator_user_id=pres.id,
        client_key="ver-grp",
        engine_client_key="eng-ver-grp",
        name="Version Room",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=f"org-{org.id}-assistant",
        assistant_synced_at=now,
        created_at=now,
        updated_at=now,
    )
    db_session.add_all([team_sess, grp])
    await db_session.flush()
    assert team_sess.id is not None
    db_session.add_all(
        [
            MessagingGroupActivity(group_id=grp.id, activity_id=pub_act.id),
            MessagingGroupActivity(group_id=grp.id, activity_id=team_act.id),
        ]
    )
    await db_session.commit()

    # Observe request AsyncSession.in_transaction() AT THE EXACT MOMENT recheck-conflicts fires!
    observed_in_tx: list[bool] = []

    def _observe_tx(m: str, p: str, req: httpx.Request):
        if m == "POST" and p.endswith("/recheck-conflicts"):
            observed_in_tx.append(db_session.in_transaction())
        return None

    fake_ai.fault_hook = _observe_tx
    auth_hdr = {"Authorization": f"Bearer {pres_tok}"}

    # 1. add_session
    r_add = await client.post(
        f"/api/activities/{pub_act.id}/sessions",
        headers=auth_hdr,
        json={
            "session_date": d1.isoformat(),
            "location": "Room 101",
            "start_time": datetime(d1.year, d1.month, d1.day, 10, 0, tzinfo=timezone.utc).isoformat(),
            "end_time": datetime(d1.year, d1.month, d1.day, 12, 0, tzinfo=timezone.utc).isoformat(),
        },
    )
    assert r_add.status_code == 201, r_add.text
    s_id = r_add.json()["id"]
    v_add = fake_ai.recheck_requests[-1]["body"]["activity_version"]
    assert v_add.startswith("pub-")

    # 2. update_session (changes venue/time -> MUST change activity_version)
    r_upd = await client.patch(
        f"/api/activities/{pub_act.id}/sessions/{s_id}",
        headers=auth_hdr,
        json={
            "session_date": d1.isoformat(),
            "location": "Room 999",
            "start_time": datetime(d1.year, d1.month, d1.day, 14, 0, tzinfo=timezone.utc).isoformat(),
            "end_time": datetime(d1.year, d1.month, d1.day, 16, 0, tzinfo=timezone.utc).isoformat(),
        },
    )
    assert r_upd.status_code == 200, r_upd.text
    v_upd = fake_ai.recheck_requests[-1]["body"]["activity_version"]
    assert v_upd.startswith("pub-")
    assert v_upd != v_add

    # 3. update_registration_close (changes deadline -> MUST change activity_version)
    r_close = await client.patch(
        f"/api/activities/{pub_act.id}/registration-close",
        headers=auth_hdr,
        json={"registration_close": (now + timedelta(days=5)).isoformat()},
    )
    assert r_close.status_code == 200, r_close.text
    v_close = fake_ai.recheck_requests[-1]["body"]["activity_version"]
    assert v_close.startswith("pub-")
    assert v_close != v_upd

    # 4. correct-team-schedule -> MUST trigger notify_activity_updated with team_schedule_corrected
    r_team_corr = await client.post(
        f"/api/activities/{team_act.id}/correct-team-schedule",
        headers={**auth_hdr, "Idempotency-Key": f"corr-{uuid.uuid4().hex}"},
        json={
            "reason": "Venue moved to Auditorium B",
            "operation": "update",
            "session_id": team_sess.id,
            "session_date": d3.isoformat(),
            "location": "Auditorium B",
            "start_time": datetime(d3.year, d3.month, d3.day, 13, 0, tzinfo=timezone.utc).isoformat(),
            "end_time": datetime(d3.year, d3.month, d3.day, 15, 0, tzinfo=timezone.utc).isoformat(),
        },
    )
    assert r_team_corr.status_code == 200, r_team_corr.text
    last_recheck = fake_ai.recheck_requests[-1]
    assert last_recheck["activity_id"] == team_act.id
    assert last_recheck["body"]["reason"] == "team_schedule_corrected"
    assert last_recheck["body"]["group_ids"] == [str(grp.id)]
    assert last_recheck["body"]["activity_version"].startswith("pub-")

    # Every single recheck MUST have run with request AsyncSession.in_transaction() == False!
    assert observed_in_tx == [False, False, False, False]
    fake_ai.fault_hook = None


async def test_sweep_mode_patch_503_leaves_assistant_synced_at_null(postgres_url):
    """When concurrent mode-change triggers PATCH /settings and AI returns 503,
    sweep MUST leave assistant_synced_at IS NULL and break so next tick retries with updated mode."""
    schema = f"ai_sweep_patch503_{uuid.uuid4().hex}"
    admin_engine = create_async_engine(postgres_url, poolclass=NullPool)
    engine = create_async_engine(
        postgres_url,
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        async with engine.connect() as conn:
            await conn.run_sync(migrate)

        now = datetime.now(timezone.utc)
        uid = str(uuid.uuid4())
        gid = uuid.uuid4()
        cid = uuid.uuid4()

        async with maker() as s:
            user = User(
                id=uid,
                email=f"{uid[:8]}@nuist.edu.cn",
                password_hash="x",
                name="Patch 503 Leader",
                user_type=UserType.STUDENT,
                is_active=True,
            )
            org = Organization(name="Patch 503 Org", is_active=True)
            s.add_all([user, org])
            await s.flush()
            assert org.id is not None

            s.add(
                MessagingGroup(
                    id=gid,
                    conversation_id=cid,
                    creator_user_id=uid,
                    client_key="patch-503-grp",
                    engine_client_key=f"eng-{gid.hex}",
                    name="Patch 503 Room",
                    description="",
                    provision_body={},
                    status="active",
                    org_id=org.id,
                    assistant_enabled=True,
                    agent_sub=f"org-{org.id}-assistant",
                    assistant_initial_mode="auto",
                    assistant_last_mode=None,
                    assistant_synced_at=None,
                    created_at=now,
                    updated_at=now,
                )
            )
            await s.commit()

        barrier = asyncio.Barrier(2)
        release_put = asyncio.Event()
        fail_patch = True

        class _PatchFail503AIClient:
            """Faithful AI Engine double: PUT is idempotent and does NOT update mode on replay."""

            def __init__(self) -> None:
                self.groups: dict[str, dict[str, Any]] = {}
                self.put_calls: list[tuple[str, str]] = []
                self.patch_attempts: list[tuple[str, str]] = []

            async def register_group(self, **kwargs: Any) -> None:
                gid_key = kwargs["group_id"]
                self.put_calls.append((gid_key, kwargs["mode"]))
                existing = self.groups.get(gid_key)
                if existing is None:
                    self.groups[gid_key] = dict(kwargs)
                elif (
                    existing["org_id"] != kwargs["org_id"]
                    or existing["conversation_id"] != kwargs["conversation_id"]
                    or existing["agent_sub"] != kwargs["agent_sub"]
                ):
                    raise AIEngineConflictError("AI Engine reported group registration conflict")
                # Matches real Engine PUT /v1/groups/{id}: 204 without mutating existing mode!
                if fail_patch:
                    await asyncio.wait_for(barrier.wait(), timeout=WAIT_TIMEOUT)
                    await asyncio.wait_for(release_put.wait(), timeout=WAIT_TIMEOUT)

            async def delete_group(self, **kwargs: Any) -> None:
                self.groups.pop(kwargs["group_id"], None)

            async def update_group_settings(
                self,
                *,
                group_id: str,
                mode: Optional[str] = None,
                paused_until: Optional[str] = None,
                include_paused_until: bool = False,
                actor_id: Optional[str] = None,
            ) -> None:
                assert mode is not None
                self.patch_attempts.append((group_id, mode))
                if fail_patch:
                    raise AIEngineUnavailableError("AI Engine returned HTTP 503")
                if group_id in self.groups:
                    self.groups[group_id]["mode"] = mode

        ai_double = _PatchFail503AIClient()
        sweep_task = asyncio.create_task(
            sweep_unsynced_assistant_groups(
                ai_client=ai_double,  # type: ignore[arg-type]
                session_maker=maker,
            )
        )
        await asyncio.wait_for(barrier.wait(), timeout=WAIT_TIMEOUT)
        assert ai_double.groups[str(gid)]["mode"] == "auto"

        # Commit concurrent mode change while PUT is in flight
        async with maker() as s:
            row = (
                await s.exec(
                    select(MessagingGroup).where(MessagingGroup.id == gid).with_for_update()
                )
            ).one()
            row.assistant_last_mode = "off"
            s.add(row)
            await s.commit()

        release_put.set()
        counts = await asyncio.wait_for(sweep_task, timeout=WAIT_TIMEOUT)
        assert counts == {
            "synced": 0,
            "skipped_conflict": 0,
            "compensated_deleted": 0,
            "aborted_unavailable": 1,
        }
        assert ai_double.patch_attempts == [(str(gid), "off")]
        assert ai_double.groups[str(gid)]["mode"] == "auto"

        # Crucially: assistant_synced_at MUST remain NULL so the group is NOT stranded on "auto"!
        async with maker() as s:
            row = (
                await s.exec(select(MessagingGroup).where(MessagingGroup.id == gid))
            ).one()
            assert row.assistant_synced_at is None

        # Next sweep tick once AI recovers: PUT returns 204 leaving mode="auto", so sweep MUST
        # reconcile via PATCH /settings {"mode": "off"} before marking assistant_synced_at!
        fail_patch = False
        counts_retry = await sweep_unsynced_assistant_groups(
            ai_client=ai_double,  # type: ignore[arg-type]
            session_maker=maker,
        )
        assert counts_retry == {
            "synced": 1,
            "skipped_conflict": 0,
            "compensated_deleted": 0,
            "aborted_unavailable": 0,
        }
        assert ai_double.put_calls == [(str(gid), "auto"), (str(gid), "off")]
        assert ai_double.patch_attempts == [(str(gid), "off"), (str(gid), "off")]
        assert ai_double.groups[str(gid)]["mode"] == "off"
        async with maker() as s:
            row = (
                await s.exec(select(MessagingGroup).where(MessagingGroup.id == gid))
            ).one()
            assert row.assistant_synced_at is not None
    finally:
        await engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()


async def test_proxy_lazy_sync_reconciles_stale_ai_mode_via_patch_settings(
    client, db_session, m4_env
):
    """When AI Engine already holds a stale mode while Core row is unsynced (assistant_synced_at IS NULL),
    a Leader Panel lazy sync MUST reconcile mode via PATCH /settings before marking synced."""
    fake_engine, fake_ai, _, _ = m4_env
    leader, leader_student, leader_tok = await _make_student(db_session, name="Lazy Sync Leader")
    org = Organization(name="Lazy Sync Org", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None
    assert leader_student.id is not None
    db_session.add(
        OrganizationRole(
            org_id=org.id,
            student_id=leader_student.id,
            role=OrgRole.PRESIDENT,
            assigned_by=leader.id,
        )
    )

    now = datetime.now(timezone.utc)
    gid = uuid.uuid4()
    cid = uuid.uuid4()
    agent_sub = f"org-{org.id}-assistant"

    # Seed Messaging room with leader as manager
    _seed_group_in_engine(
        fake_engine,
        conv_id=cid,
        members={
            f"human:{leader.id}": "manager",
            f"agent:{agent_sub}": "member",
        },
    )

    # Pre-seed AI Engine with stale mode="auto" (as left behind after a prior sweep PATCH 503)
    fake_ai.groups[str(gid)] = {
        "org_id": f"org-{org.id}",
        "conversation_id": str(cid),
        "agent_sub": agent_sub,
        "agent_joined_seq": 3,
        "mode": "auto",
        "paused_until": None,
        "knowledge": [],
        "next_kid": 1,
    }

    # Core row has assistant_last_mode="off" and assistant_synced_at=None
    grp = MessagingGroup(
        id=gid,
        conversation_id=cid,
        creator_user_id=leader.id,
        client_key="lazy-stale-mode",
        engine_client_key=f"eng-{gid.hex}",
        name="Lazy Stale Mode Room",
        description="",
        provision_body={},
        status="active",
        org_id=org.id,
        assistant_enabled=True,
        agent_sub=agent_sub,
        assistant_initial_mode="auto",
        assistant_last_mode="off",
        assistant_joined_seq=3,
        assistant_synced_at=None,
        created_at=now,
        updated_at=now,
    )
    db_session.add(grp)
    await db_session.commit()

    resp = await client.get(
        f"/api/messaging/groups/{cid}/assistant/settings",
        headers={"Authorization": f"Bearer {leader_tok}"},
    )
    assert resp.status_code == 200
    assert resp.json()["mode"] == "off"
    assert fake_ai.groups[str(gid)]["mode"] == "off"

    await db_session.refresh(grp)
    assert grp.assistant_synced_at is not None
