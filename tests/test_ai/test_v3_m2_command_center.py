"""Real-PostgreSQL tests for V3-M2b Personal Assistant Command Center (all 4 pillars)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from typing import Any, Optional
import uuid

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import httpx
from pydantic import SecretStr
import pytest
import pytest_asyncio
from sqlmodel import select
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
from app.models.activity_session import ActivitySession
from app.models.enums import (
    ActivityStatus,
    ActivityType,
    Department,
    OrgRole,
    SessionStatus,
    UserType,
)
from app.models.messaging import (
    AIApprovalReceipt,
    AIPersonalDm,
    MessagingGroup,
    MessagingGroupActivity,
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
from app.services.permission_service import (
    POWER_ACTIVITY_CREATE,
    POWER_ACTIVITY_EDIT,
    POWER_ATTENDANCE_MANAGE,
    POWER_GROUP_ASSISTANT_MANAGE,
    POWER_GROUP_NOTICE_SEND,
)
from app.services.personal_assistant_service import sweep_unsynced_proposal_receipts
from app.services.power_catalog import POWER_CATALOG, POWER_PRESETS
from tests.test_ai.test_ai_tools_api import _mint_ai_jwt
from tests.test_ai.test_v2_personal_assistant_and_concurrency import V2FakeAIEngine
from tests.test_messaging.test_messaging_api import FakeMessagingEngine


def _user_headers(user: User, student: Optional[Student] = None) -> dict[str, str]:
    payload: dict[str, Any] = {
        "sub": user.id,
        "user_type": user.user_type.value,
    }
    if student is not None and student.id is not None:
        payload["student_id"] = student.id
    token = create_access_token(data=payload)
    return {"Authorization": f"Bearer {token}"}


class V3M2FakeMessagingEngine(FakeMessagingEngine):
    """Extends FakeMessagingEngine with human POST /messages + per-conversation fault hooks."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.sent_messages: list[dict[str, Any]] = []
        self._msg_by_client_key: dict[tuple[str, str], dict[str, Any]] = {}
        self.fail_member_lookup_status: dict[str, int] = {}
        self.fail_send_status: dict[str, int] = {}
        self.fail_set_role_status: dict[str, int] = {}
        self._seq_counter = 100

    def seed_conversation(
        self,
        cid: str,
        *,
        members: list[dict[str, str]],
    ) -> None:
        self.conversations[cid] = {
            "id": cid,
            "kind": "group",
            "members": {
                f"{m['kind']}:{m['sub']}": m.get("role", "member")
                for m in members
            },
        }

    def set_member_role_direct(self, cid: str, user_id: str, role: str) -> None:
        self.conversations[cid]["members"][f"human:{user_id}"] = role

    def remove_member_direct(self, cid: str, user_id: str) -> None:
        self.conversations[cid]["members"].pop(f"human:{user_id}", None)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        parts = [p for p in path.split("/") if p]

        # Override GET /v1/conversations/{cid}/members for fault injection
        if (
            method == "GET"
            and len(parts) == 4
            and parts[0] == "v1"
            and parts[1] == "conversations"
            and parts[3] == "members"
        ):
            cid = parts[2]
            if cid in self.fail_member_lookup_status:
                sc = self.fail_member_lookup_status[cid]
                return httpx.Response(sc, json={"error": "unavailable"})

        # Override POST /v1/conversations/{cid}/members/role for partial-mutation fault injection
        if (
            method == "POST"
            and len(parts) == 5
            and parts[0] == "v1"
            and parts[1] == "conversations"
            and parts[3] == "members"
            and parts[4] == "role"
        ):
            cid = parts[2]
            if cid in self.fail_set_role_status:
                sc = self.fail_set_role_status[cid]
                return httpx.Response(sc, json={"error": "role_update_failed"})

        # POST /v1/conversations/{cid}/messages (human `send`)
        if (
            method == "POST"
            and len(parts) == 4
            and parts[0] == "v1"
            and parts[1] == "conversations"
            and parts[3] == "messages"
        ):
            cid = parts[2]
            claims = self._verify_auth(request, "send")
            if cid in self.fail_send_status:
                sc = self.fail_send_status[cid]
                return httpx.Response(sc, json={"error": "send_failed"})
            conv = self.conversations.get(cid)
            if conv is None:
                return httpx.Response(404, json={"error": "unavailable"})
            sender_sub = str(claims.get("sub") or "")
            is_member = f"human:{sender_sub}" in conv.get("members", {})
            if not is_member:
                return httpx.Response(404, json={"error": "unavailable"})
            body = json.loads(request.content.decode("utf-8"))
            ck = str(body["client_key"])
            if (cid, ck) in self._msg_by_client_key:
                return httpx.Response(200, json=self._msg_by_client_key[(cid, ck)])
            self._seq_counter += 1
            rec = {
                "id": str(uuid.uuid4()),
                "conversation_id": cid,
                "seq": self._seq_counter,
                "sender_kind": "human",
                "sender_sub": sender_sub,
                "client_key": ck,
                "text": body["text"],
                "reply_to_seq": body.get("reply_to_seq"),
                "metadata": body.get("metadata"),
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            self._msg_by_client_key[(cid, ck)] = rec
            self.sent_messages.append(rec)
            return httpx.Response(201, json=rec)

        return super().handle(request)


class V3M2FakeAIEngine(V2FakeAIEngine):
    """Extends V2FakeAIEngine with V3-M2 escalations, knowledge, conflicts, and member requests."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.escalations: dict[tuple[str, int], dict[str, Any]] = {}
        self.knowledge_items: dict[str, list[dict[str, Any]]] = {}
        self.knowledge_by_client_key: dict[tuple[str, str], dict[str, Any]] = {}
        self.knowledge_patch_calls: list[dict[str, Any]] = []
        self.member_request_open_counts: dict[tuple[int, str], int] = {}
        self.member_requests_created: list[dict[str, Any]] = []
        self.fail_knowledge_create_groups: set[str] = set()
        self.fail_answer_status: Optional[tuple[int, str]] = None
        self._next_kb_id = 500

    def seed_proposal(
        self,
        *,
        origin: str = "self",
        requested_by_user_id: Optional[str] = None,
        requested_by_name: Optional[str] = None,
        request_reason: Optional[str] = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        rec = super().seed_proposal(**kwargs)
        rec["origin"] = origin
        rec["requested_by_user_id"] = requested_by_user_id
        rec["requested_by_name"] = requested_by_name
        rec["request_reason"] = request_reason
        return rec

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        parts = [p for p in path.split("/") if p]

        # Override begin-decision to include origin / requested_by_*
        if (
            method == "POST"
            and len(parts) == 4
            and parts[0] == "v1"
            and parts[1] == "proposals"
            and parts[3] == "begin-decision"
        ):
            resp = super().handle(request)
            if resp.status_code == 200:
                data = json.loads(resp.content.decode("utf-8"))
                rec = self.proposals[parts[2]]
                data["origin"] = rec.get("origin", "self")
                data["requested_by_user_id"] = rec.get("requested_by_user_id")
                data["requested_by_name"] = rec.get("requested_by_name")
                data["request_reason"] = rec.get("request_reason")
                return httpx.Response(200, json=data)
            return resp

        # GET /v1/proposals/member-requests/open-count
        if (
            method == "GET"
            and path == "/v1/proposals/member-requests/open-count"
        ):
            self._verify(request, "proposals:read")
            org_id = int(request.url.params["org_id"])
            req_uid = str(request.url.params["requested_by_user_id"])
            cnt = self.member_request_open_counts.get((org_id, req_uid), 0)
            return httpx.Response(
                200,
                json={
                    "org_id": org_id,
                    "requested_by_user_id": req_uid,
                    "open_count": cnt,
                    "limit": 5,
                },
            )

        # POST /v1/proposals/member-request
        if method == "POST" and path == "/v1/proposals/member-request":
            claims = self._verify(request, "proposals:write")
            body = json.loads(request.content.decode("utf-8"))
            assert claims.get("actor_id") == body["requested_by_user_id"]
            src_id = body["source_proposal_id"]
            for prev in self.member_requests_created:
                if prev["source_proposal_id"] == src_id:
                    return httpx.Response(200, json=self._public_proposal(self.proposals[prev["proposal_id"]]))
            key = (int(body["org_id"]), str(body["requested_by_user_id"]))
            if self.member_request_open_counts.get(key, 0) >= 5:
                return httpx.Response(
                    409,
                    json={"error": "request_limit_reached", "message": "Max 5 open requests"},
                )
            p2_id = str(uuid.uuid4())
            rec = self.seed_proposal(
                proposal_id=p2_id,
                owner_user_id=body["owner_user_id"],
                conversation_id=body["conversation_id"],
                org_id=body["org_id"],
                revision=1,
                actions=body["actions"],
                allowed_variants=body["allowed_variants"],
                preferred_variant=body["preferred_variant"],
                expected_versions=body.get("expected_versions"),
                hydrated_entities=body.get("hydrated_entities"),
                origin="member_request",
                requested_by_user_id=body["requested_by_user_id"],
                requested_by_name=body["requested_by_name"],
                request_reason=body["request_reason"],
            )
            rec["title"] = body["title"]
            rec["summary"] = body["summary"]
            self.member_request_open_counts[key] = self.member_request_open_counts.get(key, 0) + 1
            self.member_requests_created.append({"proposal_id": p2_id, **body})
            return httpx.Response(201, json=self._public_proposal(rec))

        # GET /v1/groups/{gid}/escalations/{eid}
        if (
            method == "GET"
            and len(parts) == 5
            and parts[0] == "v1"
            and parts[1] == "groups"
            and parts[3] == "escalations"
        ):
            self._verify(request, "escalations:read")
            esc = self.escalations.get((parts[2], int(parts[4])))
            if esc is None:
                return httpx.Response(404, json={"error": "escalation_not_found"})
            return httpx.Response(200, json=esc)

        # POST /v1/groups/{gid}/escalations/{eid}/answer
        if (
            method == "POST"
            and len(parts) == 6
            and parts[0] == "v1"
            and parts[1] == "groups"
            and parts[3] == "escalations"
            and parts[5] == "answer"
        ):
            self._verify(request, "escalations:write")
            if self.fail_answer_status is not None:
                sc, code = self.fail_answer_status
                return httpx.Response(sc, json={"error": code, "message": code})
            gid, eid = parts[2], int(parts[4])
            esc = self.escalations.get((gid, eid))
            if esc is None:
                return httpx.Response(404, json={"error": "escalation_not_found"})
            if esc["status"] != "open":
                return httpx.Response(409, json={"error": "escalation_not_open"})
            body = json.loads(request.content.decode("utf-8"))
            esc["status"] = "closed"
            kid: Optional[int] = None
            if body.get("save_to_knowledge", True):
                self._next_kb_id += 1
                kid = self._next_kb_id
            return httpx.Response(
                200,
                json={
                    "escalation_id": eid,
                    "group_id": gid,
                    "message_seq": esc["message_seq"],
                    "status": "closed",
                    "closed_reason": "answered",
                    "closed_at": datetime.now(timezone.utc).isoformat(),
                    "closed_by": body.get("author_sub"),
                    "knowledge_item_id": kid,
                },
            )

        # POST /v1/groups/{gid}/escalations/{eid}/dismiss
        if (
            method == "POST"
            and len(parts) == 6
            and parts[0] == "v1"
            and parts[1] == "groups"
            and parts[3] == "escalations"
            and parts[5] == "dismiss"
        ):
            self._verify(request, "escalations:write")
            gid, eid = parts[2], int(parts[4])
            esc = self.escalations.get((gid, eid))
            if esc is None:
                return httpx.Response(404, json={"error": "escalation_not_found"})
            esc["status"] = "closed"
            return httpx.Response(200, json={"escalation_id": eid, "status": "closed"})

        # POST /v1/groups/{gid}/conflicts/{cid}/resolve
        if (
            method == "POST"
            and len(parts) == 6
            and parts[0] == "v1"
            and parts[1] == "groups"
            and parts[3] == "conflicts"
            and parts[5] == "resolve"
        ):
            self._verify(request, "escalations:write")
            gid, cid = parts[2], int(parts[4])
            esc = self.escalations.get((gid, cid))
            if esc is None:
                return httpx.Response(404, json={"error": "conflict_not_found"})
            esc["status"] = "closed"
            return httpx.Response(
                200,
                json={
                    "conflict_id": cid,
                    "group_id": gid,
                    "status": "closed",
                    "closed_reason": "resolved",
                    "closed_at": datetime.now(timezone.utc).isoformat(),
                    "closed_by": "u",
                    "resolution": {},
                    "clarification_suggestion": "Resolved",
                    "closed_related_conflict_ids": [],
                },
            )

        # GET /v1/groups/{gid}/knowledge
        if (
            method == "GET"
            and len(parts) == 4
            and parts[0] == "v1"
            and parts[1] == "groups"
            and parts[3] == "knowledge"
        ):
            self._verify(request, "knowledge:read")
            return httpx.Response(
                200,
                json={"items": list(self.knowledge_items.get(parts[2], [])), "next_cursor": None},
            )

        # POST /v1/groups/{gid}/knowledge
        if (
            method == "POST"
            and len(parts) == 4
            and parts[0] == "v1"
            and parts[1] == "groups"
            and parts[3] == "knowledge"
        ):
            self._verify(request, "knowledge:write")
            gid = parts[2]
            if gid in self.fail_knowledge_create_groups:
                return httpx.Response(503, json={"error": "assistant_unavailable"})
            body = json.loads(request.content.decode("utf-8"))
            ck = body.get("client_key")
            if ck and (gid, ck) in self.knowledge_by_client_key:
                return httpx.Response(200, json=self.knowledge_by_client_key[(gid, ck)])
            self._next_kb_id += 1
            item = {
                "id": self._next_kb_id,
                "group_id": gid,
                "topic": body["topic"],
                "statement": body["statement"],
                "status": body.get("status", "answer"),
                "activity_id": body.get("activity_id"),
            }
            self.knowledge_items.setdefault(gid, []).append(item)
            if ck:
                self.knowledge_by_client_key[(gid, ck)] = item
            return httpx.Response(201, json=item)

        # PATCH /v1/groups/{gid}/knowledge/{item_id}
        if (
            method == "PATCH"
            and len(parts) == 5
            and parts[0] == "v1"
            and parts[1] == "groups"
            and parts[3] == "knowledge"
        ):
            self._verify(request, "knowledge:write")
            gid, item_id = parts[2], int(parts[4])
            body = json.loads(request.content.decode("utf-8"))
            self.knowledge_patch_calls.append({"group_id": gid, "item_id": item_id, "body": body})
            self._next_kb_id += 1
            new_item = {
                "id": self._next_kb_id,
                "group_id": gid,
                "topic": body.get("topic", "Updated"),
                "statement": body.get("statement", "Updated"),
                "status": body.get("status", "answer"),
                "activity_id": body.get("activity_id"),
            }
            return httpx.Response(
                200,
                json={"item": new_item, "superseded_item_id": item_id, "closed_conflict_ids": []},
            )

        # DELETE /v1/groups/{gid}/knowledge/{item_id} (matches real AI Engine 204 No Content!)
        if (
            method == "DELETE"
            and len(parts) == 5
            and parts[0] == "v1"
            and parts[1] == "groups"
            and parts[3] == "knowledge"
        ):
            self._verify(request, "knowledge:write")
            return httpx.Response(204)

        return super().handle(request)


@pytest_asyncio.fixture
async def v3m2_env(monkeypatch):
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
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KID", "msg-v3m2-k1")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KEY_FILE", None)
    monkeypatch.setattr(
        settings,
        "MESSAGING_SIGNING_KEY_PEM",
        SecretStr(serialize_private_key_pkcs8_pem(msg_priv).decode("utf-8")),
    )
    monkeypatch.setattr(settings, "AI_ENGINE_ENABLED", True)
    monkeypatch.setattr(settings, "AI_ENGINE_HTTP_URL", "http://ai-engine.test")
    monkeypatch.setattr(settings, "AI_CORE_JWT_ISSUER", "campusly-core")
    monkeypatch.setattr(settings, "AI_CORE_SIGNING_KID", "core-v3m2-k1")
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

    fake_msg = V3M2FakeMessagingEngine(
        public_key=msg_priv.public_key(),
        kid="msg-v3m2-k1",
        app_id="campusly",
        issuer="campusly-core-test",
    )
    fake_ai = V3M2FakeAIEngine(
        public_key=core_priv.public_key(),
        kid="core-v3m2-k1",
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
        yield {
            "fake_msg": fake_msg,
            "fake_ai": fake_ai,
            "msg_client": msg_client,
            "ai_client": ai_client,
            "ai_priv": ai_priv,
        }
    finally:
        app.dependency_overrides.pop(get_engine_client, None)
        app.dependency_overrides.pop(get_optional_ai_client, None)
        await msg_http.aclose()
        await ai_http.aclose()
        reset_messaging_runtime()
        reset_ai_runtime()


async def _seed_user_student(
    session: AsyncSession,
    *,
    prefix: str,
    name: str,
    user_type: UserType = UserType.STUDENT,
) -> tuple[User, Optional[Student]]:
    uid = f"{prefix}-{uuid.uuid4().hex[:8]}"
    user = User(
        id=uid,
        name=name,
        email=f"{uid}@example.com",
        password_hash=hash_password("Pass1234!"),
        user_type=user_type,
        is_active=True,
    )
    session.add(user)
    await session.flush()
    stu: Optional[Student] = None
    if user_type == UserType.STUDENT:
        stu = Student(
            user_id=user.id,
            student_id=f"STU-{uuid.uuid4().hex[:8].upper()}",
            department=Department.CST,
            year=2,
        )
        session.add(stu)
        await session.flush()
    return user, stu


async def _seed_org_group(
    session: AsyncSession,
    *,
    org_id: int,
    creator_id: str,
    name: str,
    assistant_enabled: bool = True,
    activity_id: Optional[int] = None,
) -> MessagingGroup:
    cid = uuid.uuid4()
    gid = uuid.uuid4()
    grp = MessagingGroup(
        id=gid,
        conversation_id=cid,
        creator_user_id=creator_id,
        client_key=f"ck-{uuid.uuid4().hex[:12]}",
        engine_client_key=f"eck-{uuid.uuid4().hex[:12]}",
        name=name,
        description="Org group",
        provision_body={"kind": "group"},
        status="active",
        org_id=org_id,
        assistant_enabled=assistant_enabled,
        agent_sub=f"org-{org_id}-assistant" if assistant_enabled else None,
    )
    session.add(grp)
    await session.flush()
    if activity_id is not None:
        session.add(
            MessagingGroupActivity(
                group_id=grp.id,
                activity_id=activity_id,
                linked_by_user_id=creator_id,
            )
        )
        await session.flush()
    return grp


# =============================================================================
# 1. Zero-Migration Guard, Catalog & send_message_as_human Validation
# =============================================================================


@pytest.mark.asyncio
async def test_zero_cams_migration_power_catalog_and_send_message_validation(v3m2_env):
    # 1. Single Alembic head: related-activities head descends cleanly from V3-S1b -> V2 head
    alembic_cfg = AlembicConfig("alembic.ini")
    script = ScriptDirectory.from_config(alembic_cfg)
    assert script.get_heads() == ["b7e2c9d4a108"]
    head_rev = script.get_revision("b7e2c9d4a108")
    assert head_rev is not None and head_rev.down_revision == "b4c8e1f3a920"
    sched_rev = script.get_revision("b4c8e1f3a920")
    assert sched_rev is not None and sched_rev.down_revision == "a9d4e7c2f510"

    # 2. group_notice.send registered & in event_manager preset
    assert POWER_GROUP_NOTICE_SEND in POWER_CATALOG
    assert POWER_CATALOG[POWER_GROUP_NOTICE_SEND].implies == ("activity.read_internal",)
    assert POWER_GROUP_NOTICE_SEND in POWER_PRESETS["event_manager"].direct_powers
    assert "Personal DM" in POWER_CATALOG[POWER_GROUP_ASSISTANT_MANAGE].description

    # 3. send_message_as_human rejects colon client_key & >8192 UTF-8 CJK text
    msg_client: MessagingEngineClient = v3m2_env["msg_client"]
    with pytest.raises(ValueError, match="client_key"):
        await msg_client.send_message_as_human(
            str(uuid.uuid4()), "u1", client_key="bad:colon", text="Hello"
        )
    with pytest.raises(ValueError, match="8192"):
        await msg_client.send_message_as_human(
            str(uuid.uuid4()), "u1", client_key="valid-key-1", text="汉" * 2800
        )


# =============================================================================
# 2. New `/ai-tools/v2/*` Read Routes & Two-Phase Dry-Run Validation
# =============================================================================


@pytest.mark.asyncio
async def test_ai_tools_v2_read_routes_groups_degradation_and_two_phase_validate(
    client, db_session: AsyncSession, v3m2_env
):
    fake_msg: V3M2FakeMessagingEngine = v3m2_env["fake_msg"]
    fake_ai: V3M2FakeAIEngine = v3m2_env["fake_ai"]
    ai_priv: Ed25519PrivateKey = v3m2_env["ai_priv"]

    admin, _ = await _seed_user_student(db_session, prefix="adm", name="Org Admin", user_type=UserType.ADMIN)
    pres, pres_stu = await _seed_user_student(db_session, prefix="pres", name="Real Pres")
    acting, acting_stu = await _seed_user_student(db_session, prefix="act", name="Acting Pres")
    mem, mem_stu = await _seed_user_student(db_session, prefix="mem", name="Media Member")
    assert pres_stu and acting_stu and mem_stu

    org = Organization(name="CESS V3M2", description="Tech org", created_by=admin.id, is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    db_session.add_all(
        [
            OrganizationRole(student_id=pres_stu.id, org_id=org.id, role=OrgRole.PRESIDENT, is_acting=False, is_active=True),
            OrganizationRole(student_id=acting_stu.id, org_id=org.id, role=OrgRole.MEMBER, is_acting=False, is_active=True, display_title="Ops"),
            OrganizationRole(student_id=acting_stu.id, org_id=org.id, role=OrgRole.PRESIDENT, is_acting=True, is_active=True, assigned_by=pres.id),
            OrganizationRole(student_id=mem_stu.id, org_id=org.id, role=OrgRole.MEMBER, is_acting=False, is_active=True, display_title="Comms"),
            OrganizationPowerGrant(org_id=org.id, student_id=mem_stu.id, power=POWER_GROUP_NOTICE_SEND, granted_by=pres.id),
            OrganizationPowerGrant(org_id=org.id, student_id=mem_stu.id, power=POWER_GROUP_ASSISTANT_MANAGE, granted_by=pres.id),
        ]
    )

    g1 = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="Group Alpha", assistant_enabled=True)
    g2 = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="Group Beta", assistant_enabled=True)
    g_404 = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="Ghost Group", assistant_enabled=False)
    await db_session.commit()

    # g1: pres is manager, mem is plain member (+ 1 agent that MUST be excluded from human count!)
    fake_msg.seed_conversation(
        str(g1.conversation_id),
        members=[
            {"kind": "human", "sub": pres.id, "role": "manager"},
            {"kind": "human", "sub": mem.id, "role": "member"},
            {"kind": "agent", "sub": f"org-{org.id}-assistant", "role": "member"},
        ],
    )
    # g2: pres is manager, mem is NOT a member!
    fake_msg.seed_conversation(
        str(g2.conversation_id),
        members=[{"kind": "human", "sub": pres.id, "role": "manager"}],
    )
    # g_404 is absent from Messaging -> 404 -> omitted cleanly!

    grp_tok = _mint_ai_jwt(ai_priv, scope="groups:manage_read")
    orgm_tok = _mint_ai_jwt(ai_priv, scope="org_members:read")
    val_tok = _mint_ai_jwt(ai_priv, scope="proposals:validate")

    # 1. GET /ai-tools/v2/orgs/{id}/groups as member:
    #    - g_404 omitted; g1 shows human count 2 (excluding agent), can_post_notice=False (not manager), can_manage_assistant=True
    #    - g2 shows member_count=None (privacy rule for non-member!), can_post_notice=False, can_manage_assistant=False
    r_g_mem = await client.get(
        f"/ai-tools/v2/orgs/{org.id}/groups",
        headers={"Authorization": f"Bearer {grp_tok}", "X-Campusly-Actor-Id": mem.id},
    )
    assert r_g_mem.status_code == 200, r_g_mem.text
    assert r_g_mem.headers.get("cache-control") == "no-store"
    by_gid = {g["group_id"]: g for g in r_g_mem.json()["groups"]}
    assert set(by_gid.keys()) == {str(g1.id), str(g2.id)}
    assert by_gid[str(g1.id)]["conversation_id"] == str(g1.conversation_id)
    assert by_gid[str(g1.id)]["member_count"] == 2
    assert by_gid[str(g1.id)]["caller_is_member"] is True
    assert by_gid[str(g1.id)]["caller_role"] == "member"
    assert by_gid[str(g1.id)]["can_post_notice"] is False
    assert by_gid[str(g1.id)]["can_manage_assistant"] is True
    assert by_gid[str(g2.id)]["member_count"] is None
    assert by_gid[str(g2.id)]["caller_is_member"] is False
    assert by_gid[str(g2.id)]["can_manage_assistant"] is False

    # 2. Per-group 5xx degradation vs all-failed 503 messaging_unavailable
    fake_msg.fail_member_lookup_status[str(g2.conversation_id)] = 502
    r_partial = await client.get(
        f"/ai-tools/v2/orgs/{org.id}/groups",
        headers={"Authorization": f"Bearer {grp_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_partial.status_code == 200
    p_by_gid = {g["group_id"]: g for g in r_partial.json()["groups"]}
    assert p_by_gid[str(g1.id)]["can_post_notice"] is True
    assert p_by_gid[str(g2.id)]["membership_lookup_failed"] is True
    assert p_by_gid[str(g2.id)]["can_post_notice"] is False

    # Mixed 404 (g_404) + 502 (g1, g2) -> 200 degraded (NOT 503!)
    fake_msg.fail_member_lookup_status[str(g1.conversation_id)] = 502
    r_mixed_404_502 = await client.get(
        f"/ai-tools/v2/orgs/{org.id}/groups",
        headers={"Authorization": f"Bearer {grp_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_mixed_404_502.status_code == 200
    assert len(r_mixed_404_502.json()["groups"]) == 2
    assert all(g["membership_lookup_failed"] is True for g in r_mixed_404_502.json()["groups"])

    # Every lookup failing with 502 (including g_404) -> 503 messaging_unavailable
    fake_msg.fail_member_lookup_status[str(g_404.conversation_id)] = 502
    r_all_fail = await client.get(
        f"/ai-tools/v2/orgs/{org.id}/groups",
        headers={"Authorization": f"Bearer {grp_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_all_fail.status_code == 503
    assert r_all_fail.json()["error"] == "messaging_unavailable"
    fake_msg.fail_member_lookup_status.clear()

    # 2b. Idempotent dry-run: revoke_acting_president on non-acting member returns valid=True + warning
    r_rev_noop = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
        json={
            "org_id": org.id,
            "actions": [{"type": "revoke_acting_president", "student_id": mem_stu.id}],
        },
    )
    assert r_rev_noop.status_code == 200, r_rev_noop.text
    assert r_rev_noop.json()["valid"] is True
    assert any("not currently an active Acting President" in w for w in r_rev_noop.json()["warnings"])

    # 3. GET /members, /power-audit, /power-catalog governance checks
    r_mem_denied = await client.get(
        f"/ai-tools/v2/orgs/{org.id}/members",
        headers={"Authorization": f"Bearer {orgm_tok}", "X-Campusly-Actor-Id": mem.id},
    )
    assert r_mem_denied.status_code == 403
    r_mem_ok = await client.get(
        f"/ai-tools/v2/orgs/{org.id}/members",
        headers={"Authorization": f"Bearer {orgm_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_mem_ok.status_code == 200
    assert r_mem_ok.json()["can_manage_members"] is True
    r_aud_ok = await client.get(
        f"/ai-tools/v2/orgs/{org.id}/power-audit",
        headers={"Authorization": f"Bearer {orgm_tok}", "X-Campusly-Actor-Id": acting.id},
    )
    assert r_aud_ok.status_code == 200
    r_cat_ok = await client.get(
        "/ai-tools/v2/power-catalog",
        headers={"Authorization": f"Bearer {orgm_tok}", "X-Campusly-Actor-Id": mem.id},
    )
    assert r_cat_ok.status_code == 200
    assert any(p["id"] == POWER_GROUP_NOTICE_SEND for p in r_cat_ok.json()["powers"])

    # 4. Two-phase validate: member has group_notice.send but is NOT manager -> not_group_leader
    r_val_nl = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": mem.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "post_group_notice",
                    "conversation_ids": [str(g1.conversation_id)],
                    "title": "Heads Up",
                    "text": "Room moved to B201",
                }
            ],
        },
    )
    assert r_val_nl.status_code == 200, r_val_nl.text
    assert r_val_nl.json()["valid"] is False
    assert r_val_nl.json()["errors"][0]["code"] == "not_group_leader"
    assert "Group Alpha" in r_val_nl.json()["errors"][0]["message"]

    # 5. Disabled toggle companion fields rejected with 422; multibyte CJK > 7600 B rejected 422
    r_bad_toggle = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "post_group_notice",
                    "conversation_ids": [str(g1.conversation_id)],
                    "text": "Notice",
                    "save_as_knowledge": False,
                    "knowledge_topic": "Should fail",
                }
            ],
        },
    )
    assert r_bad_toggle.status_code == 422

    r_bad_cjk = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "post_group_notice",
                    "conversation_ids": [str(g1.conversation_id)],
                    "text": "🔥" * 1950,  # 7800 UTF-8 bytes > 7600 limit!
                }
            ],
        },
    )
    assert r_bad_cjk.status_code == 422

    # 6. Delegation governance: org-owning admin gets 403 on revoke_acting_president;
    #    Real President validates atomic [revoke_acting_president, remove_org_member] with org_members hydrated!
    r_adm_ap = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": admin.id},
        json={
            "org_id": org.id,
            "actions": [{"type": "revoke_acting_president", "student_id": acting_stu.id}],
        },
    )
    assert r_adm_ap.status_code == 403

    r_pres_bundle = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
        json={
            "org_id": org.id,
            "actions": [
                {"type": "revoke_acting_president", "student_id": acting_stu.id},
                {"type": "remove_org_member", "student_id": acting_stu.id},
            ],
        },
    )
    assert r_pres_bundle.status_code == 200, r_pres_bundle.text
    vb = r_pres_bundle.json()
    assert vb["valid"] is True
    assert vb["allowed_variants"] == ["execute"]
    hydrated_acting = next(
        m for m in vb["hydrated_entities"]["org_members"] if m["student_id"] == acting_stu.id
    )
    assert hydrated_acting["is_acting_president"] is True
    assert "personal_assistant.use" not in hydrated_acting["effective_powers"]

    # Verify delegated member hydration expands operational implied powers without derived personal_assistant.use
    r_mem_diff = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "update_org_member_powers",
                    "student_id": mem_stu.id,
                    "mode": "replace",
                    "powers": ["group_notice.send"],
                }
            ],
        },
    )
    assert r_mem_diff.status_code == 200, r_mem_diff.text
    vmd = r_mem_diff.json()
    assert vmd["valid"] is True
    hydrated_mem = next(
        m for m in vmd["hydrated_entities"]["org_members"] if m["student_id"] == mem_stu.id
    )
    assert "activity.read_internal" in hydrated_mem["effective_powers"]
    assert "personal_assistant.use" not in hydrated_mem["effective_powers"]

    # 7. submit_president_request dry-run eligibility & anti-spam cap
    fake_ai.member_request_open_counts[(org.id, mem.id)] = 5
    r_cap = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": mem.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "submit_president_request",
                    "reason": "Need manager role",
                    "requested_action": {
                        "type": "add_org_group_leader",
                        "conversation_ids": [str(g2.conversation_id)],
                    },
                }
            ],
        },
    )
    assert r_cap.status_code == 200
    assert r_cap.json()["valid"] is False
    assert any(e["code"] == "request_limit_reached" for e in r_cap.json()["errors"])
    fake_ai.member_request_open_counts[(org.id, mem.id)] = 0

    # Acting President blocked on publish_activity, ALLOWED on add_org_group_leader!
    r_ap_gl = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": acting.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "submit_president_request",
                    "reason": "Need group leader access",
                    "requested_action": {
                        "type": "add_org_group_leader",
                        "conversation_ids": [str(g2.conversation_id)],
                    },
                }
            ],
        },
    )
    assert r_ap_gl.status_code == 200, r_ap_gl.text
    assert r_ap_gl.json()["valid"] is True
    assert r_ap_gl.json()["expected_versions"] == {}


# =============================================================================
# 3. Pillar 1 & Pillar 2 Execution: TOCTOU Revert, Partial Delivery, Close-First & Explicit Null
# =============================================================================


@pytest.mark.asyncio
async def test_pillar1_notice_toctou_partial_delivery_and_pillar2_group_ops_execution(
    client, db_session: AsyncSession, v3m2_env
):
    fake_msg: V3M2FakeMessagingEngine = v3m2_env["fake_msg"]
    fake_ai: V3M2FakeAIEngine = v3m2_env["fake_ai"]

    pres, pres_stu = await _seed_user_student(db_session, prefix="p1pres", name="Notice Pres")
    assert pres_stu
    org = Organization(name="Robotics Club", description="Robots", created_by=pres.id, is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None
    db_session.add(
        OrganizationRole(student_id=pres_stu.id, org_id=org.id, role=OrgRole.PRESIDENT, is_acting=False, is_active=True)
    )
    g_a = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="Group A", assistant_enabled=True)
    g_b = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="Group B", assistant_enabled=False)
    g_c = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="Group C", assistant_enabled=True)
    await db_session.commit()

    for grp in (g_a, g_b, g_c):
        fake_msg.seed_conversation(
            str(grp.conversation_id),
            members=[{"kind": "human", "sub": pres.id, "role": "manager"}],
        )

    headers = _user_headers(pres, pres_stu)
    dm_id = (await client.post("/api/messaging/assistant/personal-dm", headers=headers)).json()["conversation_id"]

    # --- 1. Step 2b TOCTOU demotion: demote pres in g_a -> 403 not_group_leader, revert_to_pending=True, ZERO writes, ZERO receipt! ---
    fake_msg.set_member_role_direct(str(g_a.conversation_id), pres.id, "member")
    p_notice = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_notice,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "post_group_notice",
                "conversation_ids": [
                    str(g_a.conversation_id),
                    str(g_b.conversation_id),
                    str(g_c.conversation_id),
                ],
                "title": "Venue Update",
                "text": "Moved to Lab 302.",
                "save_as_knowledge": True,
            }
        ],
    )
    r_demoted = await client.post(
        f"/api/messaging/assistant/proposals/{p_notice}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_demoted.status_code == 403
    assert r_demoted.json()["error"] == "not_group_leader"
    assert fake_msg.sent_messages == []
    assert fake_ai.finalize_calls[-1]["body"]["revert_to_pending"] is True
    assert fake_ai.proposals[p_notice]["status"] == "pending_approval"
    receipts_after_toctou = (
        await db_session.exec(
            select(AIApprovalReceipt).where(AIApprovalReceipt.proposal_id == uuid.UUID(p_notice))
        )
    ).all()
    assert receipts_after_toctou == []

    # --- 2. Restore manager role, simulate Group C Messaging 500 -> honest partial delivery & 3-state knowledge_saved! ---
    fake_msg.set_member_role_direct(str(g_a.conversation_id), pres.id, "manager")
    fake_msg.fail_send_status[str(g_c.conversation_id)] = 500
    r_ok = await client.post(
        f"/api/messaging/assistant/proposals/{p_notice}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_ok.status_code == 200, r_ok.text
    res_body = r_ok.json()["execution_result"]
    assert len(res_body["delivered_groups"]) == 2
    assert len(res_body["failed_groups"]) == 1
    assert res_body["failed_groups"][0]["group_id"] == str(g_c.id)
    deliv_by_gid = {d["group_id"]: d for d in res_body["delivered_groups"]}
    # Group A (assistant_enabled=True) -> knowledge_saved=True
    assert deliv_by_gid[str(g_a.id)]["knowledge_saved"] is True
    assert deliv_by_gid[str(g_a.id)]["knowledge_item_id"] is not None
    # Group B (assistant_enabled=False) -> knowledge_saved=None (3-state!)
    assert deliv_by_gid[str(g_b.id)]["knowledge_saved"] is None
    # Verify org_notice metadata + Schema-v6 client_key (zero colons!)
    assert len(fake_msg.sent_messages) == 2
    for sent in fake_msg.sent_messages:
        assert ":" not in sent["client_key"]
        assert sent["metadata"]["kind"] == "org_notice"
        assert sent["metadata"]["skipKnowledgeExtraction"] is True
    fake_msg.fail_send_status.clear()

    # --- 3. Knowledge sync failure after notice delivered -> stays in delivered_groups with knowledge_saved=False! ---
    fake_ai.fail_knowledge_create_groups.add(str(g_a.id))
    p_kb_fail = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_kb_fail,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "post_group_notice",
                "conversation_ids": [str(g_a.conversation_id)],
                "text": "Important reminder",
                "save_as_knowledge": True,
            }
        ],
    )
    r_kbf = await client.post(
        f"/api/messaging/assistant/proposals/{p_kb_fail}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_kbf.status_code == 200
    kbf_res = r_kbf.json()["execution_result"]
    assert len(kbf_res["delivered_groups"]) == 1
    assert kbf_res["failed_groups"] == []
    assert kbf_res["delivered_groups"][0]["knowledge_saved"] is False
    assert kbf_res["delivered_groups"][0]["knowledge_error"] is not None
    fake_ai.fail_knowledge_create_groups.clear()

    # --- 4. Pillar 2: Close-first escalation answer (zero orphan on 409) + explicit activity_id=None knowledge update ---
    fake_ai.escalations[(str(g_a.id), 19)] = {
        "id": 19,
        "group_id": str(g_a.id),
        "kind": "question",
        "status": "open",
        "message_seq": 42,
        "topic": "Laptops",
    }
    sent_before = len(fake_msg.sent_messages)
    fake_ai.fail_answer_status = (409, "escalation_not_open")
    p_ans_fail = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_ans_fail,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "answer_group_escalation",
                "group_id": str(g_a.id),
                "escalation_id": 19,
                "reply_text": "Yes, bring laptops.",
                "post_reply_to_group": True,
                "save_to_knowledge": True,
            }
        ],
    )
    r_af = await client.post(
        f"/api/messaging/assistant/proposals/{p_ans_fail}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_af.status_code == 409
    assert len(fake_msg.sent_messages) == sent_before  # ZERO orphan message sent!
    fake_ai.fail_answer_status = None

    # Now succeed with bundled answer + update_group_knowledge(activity_id=None)
    p_ops = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_ops,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "answer_group_escalation",
                "group_id": str(g_a.id),
                "escalation_id": 19,
                "reply_text": "Yes, bring laptops.",
                "post_reply_to_group": True,
                "save_to_knowledge": True,
            },
            {
                "type": "update_group_knowledge",
                "group_id": str(g_a.id),
                "item_id": 77,
                "activity_id": None,
            },
            {
                "type": "remove_group_knowledge",
                "group_id": str(g_a.id),
                "item_id": 78,
            },
        ],
    )
    r_ops = await client.post(
        f"/api/messaging/assistant/proposals/{p_ops}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_ops.status_code == 200, r_ops.text
    ops_res = r_ops.json()["execution_result"]
    assert 19 in ops_res["closed_escalation_ids"]
    assert 78 in ops_res["knowledge_item_ids"]
    last_sent = fake_msg.sent_messages[-1]
    assert last_sent["reply_to_seq"] == 42
    assert last_sent["metadata"]["kind"] == "escalation_reply"
    assert last_sent["metadata"]["skipKnowledgeExtraction"] is True
    # Explicit activity_id=None forwarded verbatim to PATCH!
    assert fake_ai.knowledge_patch_calls[-1]["body"]["activity_id"] is None
    assert "activity_id" in fake_ai.knowledge_patch_calls[-1]["body"]
    assert "topic" not in fake_ai.knowledge_patch_calls[-1]["body"]


# =============================================================================
# 4. Pillar 3 Atomic Rollback, Revocation Overlay, follow_up_suggestions & Pillar 4 Handoffs
# =============================================================================


@pytest.mark.asyncio
async def test_pillar3_atomic_bundle_rollback_overlay_suggestions_and_pillar4_handoffs(
    client, db_session: AsyncSession, v3m2_env
):
    fake_msg: V3M2FakeMessagingEngine = v3m2_env["fake_msg"]
    fake_ai: V3M2FakeAIEngine = v3m2_env["fake_ai"]

    pres, pres_stu = await _seed_user_student(db_session, prefix="p3pres", name="Club President")
    acting, acting_stu = await _seed_user_student(db_session, prefix="p3act", name="Acting Lead")
    drafter, drafter_stu = await _seed_user_student(db_session, prefix="p3dr", name="Alice Drafter")
    assert pres_stu and acting_stu and drafter_stu

    org = Organization(name="AI Society", description="AI Club", created_by=pres.id, is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    db_session.add_all(
        [
            OrganizationRole(student_id=pres_stu.id, org_id=org.id, role=OrgRole.PRESIDENT, is_acting=False, is_active=True),
            OrganizationRole(student_id=acting_stu.id, org_id=org.id, role=OrgRole.MEMBER, is_acting=False, is_active=True),
            OrganizationRole(student_id=acting_stu.id, org_id=org.id, role=OrgRole.PRESIDENT, is_acting=True, is_active=True, assigned_by=pres.id),
            OrganizationRole(student_id=drafter_stu.id, org_id=org.id, role=OrgRole.MEMBER, is_acting=False, is_active=True, display_title="Drafter"),
            OrganizationPowerGrant(org_id=org.id, student_id=drafter_stu.id, power=POWER_ACTIVITY_CREATE, granted_by=pres.id),
            OrganizationPowerGrant(org_id=org.id, student_id=drafter_stu.id, power=POWER_ACTIVITY_EDIT, granted_by=pres.id),
            OrganizationPowerGrant(org_id=org.id, student_id=drafter_stu.id, power=POWER_ATTENDANCE_MANAGE, granted_by=pres.id),
        ]
    )

    grp = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="AI Main Group", assistant_enabled=True)
    now = datetime.now(timezone.utc)
    draft_act = Activity(
        org_id=org.id,
        created_by=drafter.id,
        title="LLM Workshop",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.DRAFT,
        start_date=now + timedelta(days=3),
        end_date=now + timedelta(days=3, hours=2),
    )
    db_session.add(draft_act)
    await db_session.flush()
    assert draft_act.id is not None
    draft_sess = ActivitySession(
        activity_id=draft_act.id,
        session_number=1,
        session_date=(now + timedelta(days=3)).date(),
        start_time=now + timedelta(days=3),
        end_time=now + timedelta(days=3, hours=2),
        location="Auditorium",
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(draft_sess)
    await db_session.commit()
    await db_session.refresh(draft_act)
    await db_session.refresh(draft_sess)
    act_ver = compute_activity_version(draft_act, [draft_sess])
    org_id = org.id
    pres_uid = pres.id
    drafter_uid = drafter.id
    pres_stu_id = pres_stu.id
    acting_stu_id = acting_stu.id
    drafter_stu_id = drafter_stu.id
    grp_cid = str(grp.conversation_id)
    draft_act_id = draft_act.id

    fake_msg.seed_conversation(
        str(grp.conversation_id),
        members=[{"kind": "human", "sub": pres.id, "role": "manager"}],
    )

    pres_h = _user_headers(pres, pres_stu)
    acting_h = _user_headers(acting, acting_stu)
    drafter_h = _user_headers(drafter, drafter_stu)

    # Note: Do NOT open President DM yet! Verify submit_president_request lazily provisions it!
    drafter_dm = (await client.post("/api/messaging/assistant/personal-dm", headers=drafter_h)).json()["conversation_id"]

    # --- 1. Pillar 4: Drafter submits publish_activity request -> lazily provisions President DM! ---
    p1_pub = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p1_pub,
        owner_user_id=drafter.id,
        conversation_id=drafter_dm,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "submit_president_request",
                "reason": "Workshop schedule finalized, ready to publish.",
                "requested_action": {
                    "type": "publish_activity",
                    "activity_id": draft_act.id,
                    "expected_version": act_ver,
                    "create_group": False,
                },
            }
        ],
    )
    r_p1 = await client.post(
        f"/api/messaging/assistant/proposals/{p1_pub}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=drafter_h,
    )
    assert r_p1.status_code == 200, r_p1.text
    p2_pub_id = r_p1.json()["execution_result"]["handed_off_proposal_id"]
    assert p2_pub_id is not None
    # Verify President's DM was lazily provisioned in DB & AI Engine!
    assert pres.id in fake_ai.personal_dms
    pres_dm_row = (
        await db_session.exec(select(AIPersonalDm).where(AIPersonalDm.user_id == pres.id))
    ).first()
    assert pres_dm_row is not None
    pres_dm = str(pres_dm_row.conversation_id)
    # Verify fresh inner expected_versions forwarded to p2!
    assert fake_ai.proposals[p2_pub_id]["expected_versions"] == {str(draft_act.id): act_ver}

    # --- 2. President APPROVES p2_pub_id -> publishes activity AND returns follow_up_suggestions! ---
    r_p2_ok = await client.post(
        f"/api/messaging/assistant/proposals/{p2_pub_id}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=pres_h,
    )
    assert r_p2_ok.status_code == 200, r_p2_ok.text
    p2_res = r_p2_ok.json()["execution_result"]
    assert p2_res["activity_status"] == "PUBLISHED"
    assert len(p2_res["follow_up_suggestions"]) == 1
    assert "LLM Workshop" in p2_res["follow_up_suggestions"][0]

    # --- 3. Pillar 4: Member requests group_notice.send -> President approves -> additive grant preserves attendance.manage! ---
    p1_pow = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p1_pow,
        owner_user_id=drafter.id,
        conversation_id=drafter_dm,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "submit_president_request",
                "reason": "Need to send workshop notices",
                "requested_action": {
                    "type": "grant_org_member_powers",
                    "powers": [POWER_GROUP_NOTICE_SEND],
                },
            }
        ],
    )
    r_p1_pow = await client.post(
        f"/api/messaging/assistant/proposals/{p1_pow}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=drafter_h,
    )
    assert r_p1_pow.status_code == 200, r_p1_pow.text
    p2_pow_id = r_p1_pow.json()["execution_result"]["handed_off_proposal_id"]

    r_p2_pow = await client.post(
        f"/api/messaging/assistant/proposals/{p2_pow_id}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=pres_h,
    )
    assert r_p2_pow.status_code == 200, r_p2_pow.text
    db_session.expire_all()
    active_powers = set(
        (
            await db_session.exec(
                select(OrganizationPowerGrant.power).where(
                    OrganizationPowerGrant.org_id == org_id,
                    OrganizationPowerGrant.student_id == drafter_stu_id,
                    OrganizationPowerGrant.revoked_at.is_(None),
                )
            )
        ).all()
    )
    assert {POWER_ACTIVITY_CREATE, POWER_ACTIVITY_EDIT, POWER_ATTENDANCE_MANAGE, POWER_GROUP_NOTICE_SEND} <= active_powers

    # --- 4. Pillar 4: President DECLINES a member_request (with transient Step 3 blip -> sweep reconciles!) ---
    p1_dec = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p1_dec,
        owner_user_id=drafter_uid,
        conversation_id=drafter_dm,
        org_id=org_id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "submit_president_request",
                "reason": "Want leader access",
                "requested_action": {
                    "type": "add_org_group_leader",
                    "conversation_ids": [grp_cid],
                },
            }
        ],
    )
    p2_dec_id = (
        await client.post(
            f"/api/messaging/assistant/proposals/{p1_dec}/decisions",
            json={"revision": 1, "decision": "approve", "variant": "execute"},
            headers=drafter_h,
        )
    ).json()["execution_result"]["handed_off_proposal_id"]
    # Verify p2.hydrated_entities.groups[*].member_count uses Real President viewer (1), NOT requester (None)!
    p2_dec_payload = next(m for m in fake_ai.member_requests_created if m["proposal_id"] == p2_dec_id)
    assert p2_dec_payload["hydrated_entities"]["groups"][0]["member_count"] == 1

    fake_ai.fail_finalize_status = 503
    try:
        r_decl = await client.post(
            f"/api/messaging/assistant/proposals/{p2_dec_id}/decisions",
            json={"revision": 1, "decision": "cancel"},
            headers=pres_h,
        )
        assert r_decl.status_code == 200
        # Cancel fallback preserves member_request metadata!
        assert r_decl.json()["origin"] == "member_request"
        assert r_decl.json()["requested_by_user_id"] == drafter_uid
        assert r_decl.json()["requested_by_name"] == "Alice Drafter"
    finally:
        fake_ai.fail_finalize_status = None

    # Unsynced cancel receipt reconciled by sweep!
    fin_before = len(fake_ai.finalize_calls)
    sweep_stats = await sweep_unsynced_proposal_receipts(
        ai_client=v3m2_env["ai_client"],
        min_age_seconds=0,
    )
    assert sweep_stats["synced"] >= 1
    assert any(
        c["proposal_id"] == p2_dec_id and c["body"]["decision"] == "cancel"
        for c in fake_ai.finalize_calls[fin_before:]
    )

    # --- 5. Pillar 3: Mid-bundle rollback test (action 1 MUST roll back if action 2 fails!) ---
    p_rb = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_rb,
        owner_user_id=pres_uid,
        conversation_id=pres_dm,
        org_id=org_id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "update_org_member_powers",
                "student_id": drafter_stu_id,
                "mode": "add",
                "powers": [POWER_GROUP_ASSISTANT_MANAGE],
            },
            {
                "type": "remove_org_member",
                "student_id": pres_stu_id,  # Real President cannot be removed -> rolls back action 1!
            },
        ],
    )
    r_rb = await client.post(
        f"/api/messaging/assistant/proposals/{p_rb}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=pres_h,
    )
    assert r_rb.status_code == 422
    assert r_rb.json()["error"] == "cannot_remove_president"
    db_session.expire_all()
    ga_grant = (
        await db_session.exec(
            select(OrganizationPowerGrant).where(
                OrganizationPowerGrant.org_id == org_id,
                OrganizationPowerGrant.student_id == drafter_stu_id,
                OrganizationPowerGrant.power == POWER_GROUP_ASSISTANT_MANAGE,
                OrganizationPowerGrant.revoked_at.is_(None),
            )
        )
    ).first()
    assert ga_grant is None  # 100% rolled back!

    # --- 6. Pillar 3: Atomic [revoke_acting_president, remove_org_member] succeeds in ONE TX! ---
    p_atomic = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_atomic,
        owner_user_id=pres_uid,
        conversation_id=pres_dm,
        org_id=org_id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {"type": "revoke_acting_president", "student_id": acting_stu_id},
            {"type": "remove_org_member", "student_id": acting_stu_id},
        ],
    )
    r_atom = await client.post(
        f"/api/messaging/assistant/proposals/{p_atomic}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=pres_h,
    )
    assert r_atom.status_code == 200, r_atom.text
    assert r_atom.json()["execution_result"]["affected_student_ids"] == [acting_stu_id]
    db_session.expire_all()
    active_acting_roles = (
        await db_session.exec(
            select(OrganizationRole).where(
                OrganizationRole.org_id == org_id,
                OrganizationRole.student_id == acting_stu_id,
                OrganizationRole.is_active == True,  # noqa: E712
            )
        )
    ).all()
    assert active_acting_roles == []

    # --- 7. Governance revocation overlay: member viewing pending delegation sees missing_powers sentinel! ---
    p_ov = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_ov,
        owner_user_id=drafter_uid,
        conversation_id=drafter_dm,
        org_id=org_id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[{"type": "assign_acting_president", "student_id": drafter_stu_id}],
    )
    r_ov = await client.get(f"/api/messaging/assistant/proposals/{p_ov}", headers=drafter_h)
    assert r_ov.status_code == 200
    assert r_ov.json()["missing_powers"] == ["org.real_president"]

    # --- 8. Revocation overlay for submit_president_request when owner is already Real President ---
    p_ov_pres = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_ov_pres,
        owner_user_id=pres_uid,
        conversation_id=pres_dm,
        org_id=org_id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "submit_president_request",
                "reason": "Promoted mid-flight",
                "requested_action": {
                    "type": "add_org_group_leader",
                    "conversation_ids": [grp_cid],
                },
            }
        ],
    )
    r_ov_pres = await client.get(f"/api/messaging/assistant/proposals/{p_ov_pres}", headers=pres_h)
    assert r_ov_pres.status_code == 200
    assert "already_org_president" in r_ov_pres.json()["missing_powers"]

    # --- 8b. Mid-flight promotion to Acting President overlays already_authorized on
    #         non-group-leader submit_president_request while keeping add_org_group_leader eligible ---
    temp_acting = OrganizationRole(
        student_id=drafter_stu_id,
        org_id=org_id,
        role=OrgRole.PRESIDENT,
        is_acting=True,
        is_active=True,
    )
    db_session.add(temp_acting)
    await db_session.commit()
    try:
        p_ov_act_grant = str(uuid.uuid4())
        fake_ai.seed_proposal(
            proposal_id=p_ov_act_grant,
            owner_user_id=drafter_uid,
            conversation_id=drafter_dm,
            org_id=org_id,
            revision=1,
            allowed_variants=["execute"],
            preferred_variant="execute",
            actions=[
                {
                    "type": "submit_president_request",
                    "reason": "Need publish access",
                    "requested_action": {
                        "type": "grant_org_member_powers",
                        "powers": ["activity.publish"],
                    },
                }
            ],
        )
        r_ov_ag = await client.get(
            f"/api/messaging/assistant/proposals/{p_ov_act_grant}", headers=drafter_h
        )
        assert r_ov_ag.status_code == 200
        assert r_ov_ag.json()["missing_powers"] == ["already_authorized"]

        p_ov_act_gl = str(uuid.uuid4())
        fake_ai.seed_proposal(
            proposal_id=p_ov_act_gl,
            owner_user_id=drafter_uid,
            conversation_id=drafter_dm,
            org_id=org_id,
            revision=1,
            allowed_variants=["execute"],
            preferred_variant="execute",
            actions=[
                {
                    "type": "submit_president_request",
                    "reason": "Need leader role in group",
                    "requested_action": {
                        "type": "add_org_group_leader",
                        "conversation_ids": [grp_cid],
                    },
                }
            ],
        )
        r_ov_agl = await client.get(
            f"/api/messaging/assistant/proposals/{p_ov_act_gl}", headers=drafter_h
        )
        assert r_ov_agl.status_code == 200
        assert r_ov_agl.json()["missing_powers"] == []
    finally:
        temp_acting.is_active = False
        db_session.add(temp_acting)
        await db_session.commit()

    # --- 9. add_org_group_leader partial mutation (add_member ok, set_member_role 503):
    #        MUST record failed receipt and NEVER silently revert to pending_approval! ---
    fake_msg.fail_set_role_status[grp_cid] = 503
    p_gl_part = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_gl_part,
        owner_user_id=pres_uid,
        conversation_id=pres_dm,
        org_id=org_id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "add_org_group_leader",
                "student_id": drafter_stu_id,
                "conversation_ids": [grp_cid],
            }
        ],
    )
    try:
        r_gl_part = await client.post(
            f"/api/messaging/assistant/proposals/{p_gl_part}/decisions",
            json={"revision": 1, "decision": "approve", "variant": "execute"},
            headers=pres_h,
        )
    finally:
        fake_msg.fail_set_role_status.pop(grp_cid, None)

    assert r_gl_part.status_code == 503
    assert fake_ai.finalize_calls[-1]["body"]["revert_to_pending"] is False
    failed_gl_receipt = (
        await db_session.exec(
            select(AIApprovalReceipt).where(AIApprovalReceipt.proposal_id == uuid.UUID(p_gl_part))
        )
    ).first()
    assert failed_gl_receipt is not None
    assert failed_gl_receipt.execution_status == "failed"
    assert failed_gl_receipt.execution_result is not None
    assert "promoting to group leader failed" in failed_gl_receipt.execution_result["failed_groups"][0]["error"]
