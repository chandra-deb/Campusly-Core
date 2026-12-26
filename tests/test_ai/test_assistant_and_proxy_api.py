"""End-to-end API tests for assistant enablement, linked activities, viewer statuses, and M2 proxy."""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta, timezone
import json
from typing import Any, Callable, Optional
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
import httpx
from pydantic import SecretStr
import pytest_asyncio
from sqlmodel import select

from app.ai.client import AIEngineClient
from app.ai.keyring import serialize_public_key_spki_pem
from app.ai.runtime import (
    get_optional_ai_client,
    init_ai_runtime,
    reset_ai_runtime,
)
from app.ai.tokens import CORE_TO_AI_AUDIENCE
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
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    ActivityType,
    Department,
    OrgRole,
    RegistrationStatus,
    SessionStatus,
    UserType,
    WaitlistStatus,
)
from app.models.messaging import MessagingGroup
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.student import Student
from app.models.team_registration import ActivityTeam, ActivityTeamMembership
from app.models.user import User
from tests.test_messaging.test_messaging_api import FakeMessagingEngine


def _b64url_decode(seg: str) -> bytes:
    pad = "=" * (-len(seg) % 4)
    return base64.urlsafe_b64decode(seg + pad)


class FakeAIEngine:
    """In-memory AI Engine server wire-verifying Core -> AI Ed25519 JWTs & scopes."""

    def __init__(self, *, public_key: Ed25519PublicKey, kid: str, issuer: str) -> None:
        self.public_key = public_key
        self.kid = kid
        self.issuer = issuer
        self.groups: dict[str, dict[str, Any]] = {}
        self.recorded: list[dict[str, Any]] = []
        self.fault_hook: Optional[Callable[[str, str, httpx.Request], Any]] = None

    def _verify(self, request: httpx.Request, required_scope: str) -> dict[str, Any]:
        auth = request.headers.get("authorization") or ""
        assert auth.startswith("Bearer "), f"Missing bearer on {request.method} {request.url}"
        token = auth.removeprefix("Bearer ").strip()
        h_b64, p_b64, s_b64 = token.split(".")
        header = json.loads(_b64url_decode(h_b64))
        payload = json.loads(_b64url_decode(p_b64))
        assert header == {"alg": "EdDSA", "typ": "JWT", "kid": self.kid}
        self.public_key.verify(_b64url_decode(s_b64), f"{h_b64}.{p_b64}".encode("ascii"))
        assert payload["iss"] == self.issuer
        assert payload["aud"] == CORE_TO_AI_AUDIENCE
        assert 0 < payload["exp"] - payload["iat"] <= 600
        scopes = set(payload["scope"].split(" "))
        assert required_scope in scopes, f"Expected scope {required_scope!r}, got {scopes!r}"
        return payload

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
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

        parts = [p for p in path.split("/") if p]
        assert parts[:2] == ["v1", "groups"], f"Unexpected path {path}"
        gid = parts[2]
        tail = parts[3:]

        # PUT /v1/groups/{gid} (matches real AI Engine idempotent contract: never overwrites mode)
        if method == "PUT" and not tail:
            claims = self._verify(request, "groups:write")
            body = json.loads(raw_content.decode("utf-8"))
            self.recorded[-1]["claims"] = claims
            existing = self.groups.get(gid)
            if existing is not None:
                if (
                    existing.get("org_id") != body["org_id"]
                    or (
                        existing.get("conversation_id") is not None
                        and existing.get("conversation_id") != body["conversation_id"]
                    )
                    or (
                        existing.get("agent_sub") is not None
                        and existing.get("agent_sub") != body["agent_sub"]
                    )
                ):
                    return httpx.Response(409, json={"error": "group_conflict"})
                return httpx.Response(204)
            for other_gid, other in self.groups.items():
                if other_gid != gid and other.get("conversation_id") == body["conversation_id"]:
                    return httpx.Response(409, json={"error": "group_conflict"})
            self.groups[gid] = {
                **body,
                "paused_until": None,
                "knowledge": [],
                "next_kid": 1,
            }
            return httpx.Response(204)

        # DELETE /v1/groups/{gid}
        if method == "DELETE" and not tail:
            claims = self._verify(request, "groups:write")
            assert raw_content == b""
            self.recorded[-1]["claims"] = claims
            self.groups.pop(gid, None)
            return httpx.Response(204)

        grp = self.groups.get(gid)
        if grp is None:
            return httpx.Response(404, json={"error": "group_not_found"})

        # GET /settings
        if method == "GET" and tail == ["settings"]:
            self.recorded[-1]["claims"] = self._verify(request, "groups:read")
            return httpx.Response(
                200,
                json={
                    "group_id": gid,
                    "mode": grp["mode"],
                    "paused_until": grp["paused_until"],
                    "is_paused": grp["paused_until"] is not None,
                },
            )

        # PATCH /settings
        if method == "PATCH" and tail == ["settings"]:
            self.recorded[-1]["claims"] = self._verify(request, "groups:write")
            body = json.loads(raw_content.decode("utf-8"))
            if "mode" in body:
                grp["mode"] = body["mode"]
            if "paused_until" in body:
                grp["paused_until"] = body["paused_until"]
            return httpx.Response(
                200,
                json={
                    "group_id": gid,
                    "mode": grp["mode"],
                    "paused_until": grp["paused_until"],
                    "is_paused": grp["paused_until"] is not None,
                },
            )

        # GET /knowledge
        if method == "GET" and tail == ["knowledge"]:
            self.recorded[-1]["claims"] = self._verify(request, "knowledge:read")
            return httpx.Response(200, json={"items": grp["knowledge"], "next_cursor": None})

        # POST /knowledge
        if method == "POST" and tail == ["knowledge"]:
            claims = self._verify(request, "knowledge:write")
            self.recorded[-1]["claims"] = claims
            body = json.loads(raw_content.decode("utf-8"))
            assert "author_sub" not in body
            item_id = grp["next_kid"]
            grp["next_kid"] += 1
            now_iso = datetime.now(timezone.utc).isoformat()
            item = {
                "id": item_id,
                "org_id": grp["org_id"],
                "group_id": gid,
                "activity_id": body.get("activity_id"),
                "topic": body["topic"],
                "statement": body["statement"],
                "status": body.get("status", "answer"),
                "source_kind": "manual",
                "source_message_id": None,
                "source_seq": None,
                "author_sub": claims["actor_id"],
                "stated_at": now_iso,
                "created_at": now_iso,
            }
            grp["knowledge"].append(item)
            return httpx.Response(201, json=item)

        # PATCH /knowledge/{item_id}
        if method == "PATCH" and len(tail) == 2 and tail[0] == "knowledge":
            claims = self._verify(request, "knowledge:write")
            self.recorded[-1]["claims"] = claims
            item_id = int(tail[1])
            body = json.loads(raw_content.decode("utf-8"))
            if item_id == 999:
                return httpx.Response(409, json={"error": "knowledge_inactive"})
            return httpx.Response(
                200,
                json={
                    "item": {
                        "id": item_id + 1,
                        "org_id": grp["org_id"],
                        "group_id": gid,
                        "activity_id": body.get("activity_id"),
                        "topic": body.get("topic", "updated"),
                        "statement": body.get("statement", "updated"),
                        "status": body.get("status", "answer"),
                        "source_kind": "manual",
                        "source_message_id": None,
                        "source_seq": None,
                        "author_sub": claims["actor_id"],
                        "stated_at": datetime.now(timezone.utc).isoformat(),
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    },
                    "superseded_item_id": item_id,
                    "closed_conflict_ids": [],
                },
            )

        # DELETE /knowledge/{item_id}
        if method == "DELETE" and len(tail) == 2 and tail[0] == "knowledge":
            claims = self._verify(request, "knowledge:write")
            self.recorded[-1]["claims"] = claims
            assert raw_content == b""
            return httpx.Response(204)

        # GET /escalations
        if method == "GET" and tail == ["escalations"]:
            self.recorded[-1]["claims"] = self._verify(request, "escalations:read")
            return httpx.Response(200, json={"questions": [], "conflicts": []})

        # POST /escalations/{id}/dismiss
        if method == "POST" and len(tail) == 3 and tail[0] == "escalations" and tail[2] == "dismiss":
            claims = self._verify(request, "escalations:write")
            self.recorded[-1]["claims"] = claims
            assert raw_content == b""
            return httpx.Response(
                200,
                json={
                    "id": int(tail[1]),
                    "group_id": gid,
                    "kind": "question",
                    "status": "closed",
                    "closed_reason": "dismissed",
                    "closed_at": datetime.now(timezone.utc).isoformat(),
                    "closed_by": claims["actor_id"],
                },
            )

        # POST /conflicts/{id}/resolve
        if method == "POST" and len(tail) == 3 and tail[0] == "conflicts" and tail[2] == "resolve":
            claims = self._verify(request, "escalations:write")
            self.recorded[-1]["claims"] = claims
            cid_num = int(tail[1])
            body = json.loads(raw_content.decode("utf-8"))
            if cid_num == 888:
                return httpx.Response(409, json={"error": "conflict_already_closed"})
            return httpx.Response(
                200,
                json={
                    "conflict_id": cid_num,
                    "group_id": gid,
                    "status": "closed",
                    "closed_reason": "resolved",
                    "closed_at": datetime.now(timezone.utc).isoformat(),
                    "closed_by": claims["actor_id"],
                    "resolution": body,
                    "clarification_suggestion": "Quick update on venue: Room B201",
                    "closed_related_conflict_ids": [],
                },
            )

        return httpx.Response(404, json={"error": "not_found"})


@pytest_asyncio.fixture
async def full_assistant_env(monkeypatch):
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
    msg_minter = get_messaging_minter()
    msg_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_engine.handle))
    msg_client = MessagingEngineClient(
        base_url="http://engine.test", minter=msg_minter, http_client=msg_http
    )

    core_minter, _, _ = init_ai_runtime(settings)
    fake_ai = FakeAIEngine(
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
        yield fake_engine, fake_ai
    finally:
        app.dependency_overrides.pop(get_engine_client, None)
        app.dependency_overrides.pop(get_optional_ai_client, None)
        await msg_http.aclose()
        await ai_http.aclose()
        reset_ai_runtime()
        reset_messaging_runtime()


async def _make_student(db_session, *, name: str) -> tuple[User, Student, str]:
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


async def test_org_assistant_creation_auth_outage_lazy_sync_and_gc(
    client, db_session, full_assistant_env
):
    fake_engine, fake_ai = full_assistant_env

    org1 = Organization(name="CESS Org", is_active=True)
    org2 = Organization(name="Debate Society", is_active=True)
    db_session.add_all([org1, org2])
    await db_session.flush()
    assert org1.id is not None and org2.id is not None

    pres_u, pres_s, pres_tok = await _make_student(db_session, name="Chandra President")
    creator_u, _, creator_tok = await _make_student(db_session, name="Lin Activity Creator")
    plain_u, _, plain_tok = await _make_student(db_session, name="Ordinary Student")
    assert pres_s.id is not None

    db_session.add(
        OrganizationRole(
            student_id=pres_s.id,
            org_id=org1.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    act1 = Activity(
        org_id=org1.id,
        created_by=creator_u.id,
        title="Code Sprint 2026",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.PUBLISHED,
    )
    act2 = Activity(
        org_id=org1.id,
        created_by=pres_u.id,
        title="CESS Workshop",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
    )
    other_org_act = Activity(
        org_id=org2.id,
        created_by=creator_u.id,
        title="Debate Cup",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.PUBLISHED,
    )
    draft_act = Activity(
        org_id=org1.id,
        created_by=creator_u.id,
        title="Hidden Draft Event",
        type=ActivityType.GENERAL,
        status=ActivityStatus.DRAFT,
    )
    db_session.add_all([act1, act2, other_org_act, draft_act])
    await db_session.flush()
    assert act1.id is not None and act2.id is not None and other_org_act.id is not None and draft_act.id is not None

    # 1. Eligible activities matches simple president-or-creator rule
    r_elig_pres = await client.get(
        "/api/messaging/assistant/eligible-activities",
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_elig_pres.status_code == 200
    assert {a["id"] for a in r_elig_pres.json()["activities"]} == {act1.id, act2.id, draft_act.id}

    r_elig_creator = await client.get(
        "/api/messaging/assistant/eligible-activities",
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert {a["id"] for a in r_elig_creator.json()["activities"]} == {act1.id, other_org_act.id, draft_act.id}

    # 2. Ordinary student denied (403) without probing existence/status
    for bad_aid in (act1.id, 99999999):
        r_denied = await client.post(
            "/api/messaging/groups",
            json={
                "name": "Unauthorized Bot Group",
                "activity_ids": [bad_aid],
                "enable_assistant": True,
            },
            headers={"Authorization": f"Bearer {plain_tok}"},
        )
        assert r_denied.status_code == 403

    # 3. Activity creator CAN create assistant-enabled group with mention_only even when AI Engine is down!
    fake_ai.fault_hook = lambda m, p, req: httpx.Response(503, json={"error": "down"})
    r_create = await client.post(
        "/api/messaging/groups",
        json={
            "name": "Code Sprint Official",
            "description": "Q&A chat",
            "client_key": "cs-ai-1",
            "activity_ids": [act1.id, draft_act.id],
            "enable_assistant": True,
            "assistant_mode": "mention_only",
        },
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_create.status_code == 201, r_create.text
    g = r_create.json()
    cid = g["conversation_id"]
    assert g["org_id"] == org1.id
    assert g["assistant_enabled"] is True
    assert g["agent_sub"] == f"org-{org1.id}-assistant"
    assert g["assistant_synced"] is False  # AI Engine was down, chat creation STILL succeeded!
    assert f"agent:org-{org1.id}-assistant" in fake_engine.conversations[cid]["members"]

    # Idempotent replay with missing org+activities -> 400; mismatched activity_ids/mode -> 409; matching -> 200
    r_bad_empty = await client.post(
        "/api/messaging/groups",
        json={
            "name": "Code Sprint Official",
            "description": "Q&A chat",
            "client_key": "cs-ai-1",
            "activity_ids": [],
            "enable_assistant": True,
        },
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_bad_empty.status_code == 400

    # Non-president creator CANNOT create an org-wide (activity_ids=[]) assistant group -> 403
    r_org_wide_denied = await client.post(
        "/api/messaging/groups",
        json={
            "name": "Code Sprint Official",
            "description": "Q&A chat",
            "client_key": "cs-ai-orgwide",
            "org_id": org1.id,
            "activity_ids": [],
            "enable_assistant": True,
            "assistant_mode": "mention_only",
        },
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_org_wide_denied.status_code == 403

    # Mismatched activity_ids on same client_key -> 409
    r_conflict = await client.post(
        "/api/messaging/groups",
        json={
            "name": "Code Sprint Official",
            "description": "Q&A chat",
            "client_key": "cs-ai-1",
            "activity_ids": [act1.id],
            "enable_assistant": True,
            "assistant_mode": "mention_only",
        },
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_conflict.status_code == 409
    r_replay = await client.post(
        "/api/messaging/groups",
        json={
            "name": "Code Sprint Official",
            "description": "Q&A chat",
            "client_key": "cs-ai-1",
            "activity_ids": [act1.id, draft_act.id],
            "enable_assistant": True,
            "assistant_mode": "mention_only",
        },
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_replay.status_code == 200
    assert r_replay.json()["conversation_id"] == cid

    # 4. AI Engine recovers -> first proxy GET /settings lazily syncs preserving mention_only!
    fake_ai.fault_hook = None
    r_settings = await client.get(
        f"/api/messaging/groups/{cid}/assistant/settings",
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_settings.status_code == 200, r_settings.text
    assert r_settings.json()["mode"] == "mention_only"

    row = (
        await db_session.exec(
            select(MessagingGroup).where(MessagingGroup.conversation_id == uuid.UUID(cid))
        )
    ).one()
    assert row.assistant_synced_at is not None

    # 4b. If AI Engine wipes its DB (404 group_not_found), proxy automatically self-heals preserving mode!
    fake_ai.groups.clear()
    r_healed = await client.get(
        f"/api/messaging/groups/{cid}/assistant/settings",
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_healed.status_code == 200, r_healed.text
    assert r_healed.json()["mode"] == "mention_only"

    # 5. Group detail: manager sees both published & draft; plain member NEVER sees draft!
    fake_engine.conversations[cid]["members"][f"human:{plain_u.id}"] = "member"
    r_detail = await client.get(
        f"/api/messaging/groups/{cid}",
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_detail.status_code == 200
    detail = r_detail.json()
    assert detail["org_id"] == org1.id
    assert detail["org_name"] == "CESS Org"
    assert detail["assistant_enabled"] is True
    assert detail["member_count"] == 2  # excludes agent from human member count
    assert {a["id"] for a in detail["linked_activities"]} == {act1.id, draft_act.id}

    r_member_detail = await client.get(
        f"/api/messaging/groups/{cid}",
        headers={"Authorization": f"Bearer {plain_tok}"},
    )
    assert r_member_detail.status_code == 200
    assert [a["id"] for a in r_member_detail.json()["linked_activities"]] == [act1.id]

    # Remove plain_u again before testing outsider / GC
    fake_engine.conversations[cid]["members"].pop(f"human:{plain_u.id}")

    # 6. Activity -> Groups discovery hides draft activity from non-owners (404) & filters groups by membership
    r_draft_404 = await client.get(
        f"/api/messaging/activities/{draft_act.id}/groups",
        headers={"Authorization": f"Bearer {plain_tok}"},
    )
    assert r_draft_404.status_code == 404
    r_draft_owner = await client.get(
        f"/api/messaging/activities/{draft_act.id}/groups",
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_draft_owner.status_code == 200
    assert [x["conversation_id"] for x in r_draft_owner.json()["groups"]] == [cid]

    r_ag_member = await client.get(
        f"/api/messaging/activities/{act1.id}/groups",
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_ag_member.json()["activity_title"] == "Code Sprint 2026"
    assert [x["conversation_id"] for x in r_ag_member.json()["groups"]] == [cid]
    assert r_ag_member.json()["groups"][0]["member_count"] == 1
    r_ag_outsider = await client.get(
        f"/api/messaging/activities/{act1.id}/groups",
        headers={"Authorization": f"Bearer {plain_tok}"},
    )
    assert r_ag_outsider.json()["groups"] == []

    # 7. Cross-org activity linking (creator owns other_org_act in org2) fails 409; unauthorized org1 act2 -> 403
    r_cross = await client.post(
        f"/api/messaging/groups/{cid}/activities",
        json={"activity_id": other_org_act.id},
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_cross.status_code == 409

    r_not_creator = await client.post(
        f"/api/messaging/groups/{cid}/activities",
        json={"activity_id": act2.id},
        headers={"Authorization": f"Bearer {creator_tok}"},
    )
    assert r_not_creator.status_code == 403

    # 8. Empty-group GC when all humans leave cleans up BOTH Messaging and AI Engine!
    assert str(row.id) in fake_ai.groups
    invite_code = g["active_invite"]["code"]
    fake_engine.conversations[cid]["members"].pop(f"human:{creator_u.id}")
    r_gc = await client.get(
        f"/api/messaging/invites/{invite_code}",
        headers={"Authorization": f"Bearer {plain_tok}"},
    )
    assert r_gc.status_code == 404
    await db_session.refresh(row)
    assert row.status == "deleted"
    assert str(row.id) not in fake_ai.groups


async def test_enable_existing_group_all_9_leader_panel_proxy_routes_and_delete(
    client, db_session, full_assistant_env
):
    fake_engine, fake_ai = full_assistant_env

    org = Organization(name="AI Guild", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    pres_u, pres_s, pres_tok = await _make_student(db_session, name="President Pat")
    mem_u, _, mem_tok = await _make_student(db_session, name="Member Sam")
    outsider_u, _, outsider_tok = await _make_student(db_session, name="Outsider Zoe")
    assert pres_s.id is not None

    db_session.add(
        OrganizationRole(
            student_id=pres_s.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    act = Activity(
        org_id=org.id,
        created_by=pres_u.id,
        title="AI Workshop",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
    )
    db_session.add(act)
    await db_session.flush()
    assert act.id is not None

    # Create plain group first (assistant_enabled=False), add mem_u as plain member
    r_plain = await client.post(
        "/api/messaging/groups",
        json={"name": "AI Guild Chat"},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_plain.status_code == 201
    cid = r_plain.json()["conversation_id"]
    fake_engine.conversations[cid]["members"][f"human:{mem_u.id}"] = "member"

    # Non-assistant group returns 404 group_not_found on proxy routes
    r_404 = await client.get(
        f"/api/messaging/groups/{cid}/assistant/settings",
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_404.status_code == 404
    assert r_404.json()["error"] == "group_not_found"

    # Enable assistant on existing group (non-manager blocked 403; president manager succeeds 200)
    r_en_403 = await client.post(
        f"/api/messaging/groups/{cid}/assistant/enable",
        json={"activity_ids": [act.id]},
        headers={"Authorization": f"Bearer {mem_tok}"},
    )
    assert r_en_403.status_code == 403

    r_en = await client.post(
        f"/api/messaging/groups/{cid}/assistant/enable",
        json={"activity_ids": [act.id], "mode": "mention_only"},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_en.status_code == 200, r_en.text
    en_data = r_en.json()
    assert en_data["assistant_enabled"] is True
    assert en_data["assistant_synced"] is True
    assert en_data["agent_sub"] == f"org-{org.id}-assistant"
    assert f"agent:org-{org.id}-assistant" in fake_engine.conversations[cid]["members"]

    # Link & unlink activity
    r_unlink = await client.delete(
        f"/api/messaging/groups/{cid}/activities/{act.id}",
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_unlink.status_code == 204
    r_relink = await client.post(
        f"/api/messaging/groups/{cid}/activities",
        json={"activity_id": act.id},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_relink.status_code == 200
    assert [a["id"] for a in r_relink.json()["linked_activities"]] == [act.id]

    # --- All 9 Frozen M2 Leader Panel & Settings Proxy Routes ---

    # Outsider -> 404 on settings
    assert (
        await client.get(
            f"/api/messaging/groups/{cid}/assistant/settings",
            headers={"Authorization": f"Bearer {outsider_tok}"},
        )
    ).status_code == 404

    # Plain member CAN GET settings, but gets 403 on all 8 leader routes
    r_m_set = await client.get(
        f"/api/messaging/groups/{cid}/assistant/settings",
        headers={"Authorization": f"Bearer {mem_tok}"},
    )
    assert r_m_set.status_code == 200
    assert r_m_set.json()["mode"] == "mention_only"

    leader_only_calls = [
        ("PATCH", f"/api/messaging/groups/{cid}/assistant/settings", {"mode": "auto"}),
        ("GET", f"/api/messaging/groups/{cid}/assistant/knowledge", None),
        (
            "POST",
            f"/api/messaging/groups/{cid}/assistant/knowledge",
            {"topic": "parking", "statement": "Lot C"},
        ),
        (
            "PATCH",
            f"/api/messaging/groups/{cid}/assistant/knowledge/1",
            {"statement": "Lot D"},
        ),
        ("DELETE", f"/api/messaging/groups/{cid}/assistant/knowledge/1", None),
        ("GET", f"/api/messaging/groups/{cid}/assistant/escalations", None),
        ("POST", f"/api/messaging/groups/{cid}/assistant/escalations/1/dismiss", None),
        (
            "POST",
            f"/api/messaging/groups/{cid}/assistant/conflicts/1/resolve",
            {"action": "confirm_core"},
        ),
    ]
    for method, path, body in leader_only_calls:
        kwargs: dict[str, Any] = {"headers": {"Authorization": f"Bearer {mem_tok}"}}
        if body is not None:
            kwargs["json"] = body
        resp = await client.request(method, path, **kwargs)
        assert resp.status_code == 403, f"Member allowed on {method} {path}: {resp.status_code}"

    # 1-2. PATCH settings preserves explicit null paused_until without injecting mode
    pause_iso = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    r_p1 = await client.patch(
        f"/api/messaging/groups/{cid}/assistant/settings",
        json={"paused_until": pause_iso},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_p1.status_code == 200
    assert r_p1.json()["is_paused"] is True
    r_p2 = await client.patch(
        f"/api/messaging/groups/{cid}/assistant/settings",
        json={"paused_until": None},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_p2.status_code == 200
    assert r_p2.json()["is_paused"] is False
    assert r_p2.json()["mode"] == "mention_only"  # mode untouched!

    # 3-6. Knowledge CRUD + anti-spoofing author_sub rejected 422 + verbatim 409 passthrough
    r_spoof = await client.post(
        f"/api/messaging/groups/{cid}/assistant/knowledge",
        json={"topic": "t", "statement": "s", "author_sub": "someone-else"},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_spoof.status_code == 422

    r_k_create = await client.post(
        f"/api/messaging/groups/{cid}/assistant/knowledge",
        json={"topic": "parking", "statement": "Free at Lot C", "activity_id": act.id},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_k_create.status_code == 201
    created_item = r_k_create.json()
    assert created_item["author_sub"] == pres_u.id  # bound via Core -> AI JWT actor_id!

    r_k_list = await client.get(
        f"/api/messaging/groups/{cid}/assistant/knowledge",
        params={"limit": 50},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_k_list.status_code == 200
    assert len(r_k_list.json()["items"]) == 1

    r_k_patch = await client.patch(
        f"/api/messaging/groups/{cid}/assistant/knowledge/{created_item['id']}",
        json={"statement": "Free at Lot D", "activity_id": None},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_k_patch.status_code == 200
    assert r_k_patch.json()["item"]["activity_id"] is None

    r_k_409 = await client.patch(
        f"/api/messaging/groups/{cid}/assistant/knowledge/999",
        json={"statement": "Race"},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_k_409.status_code == 409
    assert r_k_409.json() == {"error": "knowledge_inactive"}

    r_k_del = await client.delete(
        f"/api/messaging/groups/{cid}/assistant/knowledge/{created_item['id']}",
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_k_del.status_code == 204

    # 7-9. Escalations list, dismiss (empty body), conflict resolve + verbatim 409
    r_esc = await client.get(
        f"/api/messaging/groups/{cid}/assistant/escalations",
        params={"status": "open", "limit": 50},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_esc.status_code == 200
    assert r_esc.json() == {"questions": [], "conflicts": []}

    r_dis = await client.post(
        f"/api/messaging/groups/{cid}/assistant/escalations/12/dismiss",
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_dis.status_code == 200
    assert r_dis.json()["closed_by"] == pres_u.id

    r_res = await client.post(
        f"/api/messaging/groups/{cid}/assistant/conflicts/7/resolve",
        json={"action": "choose_item", "winning_item_id": 4},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_res.status_code == 200
    assert r_res.json()["clarification_suggestion"] == "Quick update on venue: Room B201"

    r_res_409 = await client.post(
        f"/api/messaging/groups/{cid}/assistant/conflicts/888/resolve",
        json={"action": "confirm_core"},
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_res_409.status_code == 409
    assert r_res_409.json() == {"error": "conflict_already_closed"}

    # Internal AI Engine 401/500 maps cleanly to 503 assistant_unavailable (NEVER 401!)
    fake_ai.fault_hook = lambda m, p, req: httpx.Response(401, json={"error": "unauthorized"})
    r_503_auth = await client.get(
        f"/api/messaging/groups/{cid}/assistant/settings",
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_503_auth.status_code == 503
    assert r_503_auth.json()["error"] == "assistant_unavailable"

    # Delete group succeeds even while AI Engine is returning 500!
    fake_ai.fault_hook = lambda m, p, req: httpx.Response(500, json={"error": "boom"})
    r_del = await client.delete(
        f"/api/messaging/groups/{cid}",
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_del.status_code == 204


async def test_private_viewer_statuses_all_states_and_isolation(
    client, db_session, full_assistant_env
):
    fake_engine, _ = full_assistant_env

    org = Organization(name="Status Org", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    pres_u, pres_s, pres_tok = await _make_student(db_session, name="Pres")
    s1_u, s1, s1_tok = await _make_student(db_session, name="Student One")
    s2_u, s2, s2_tok = await _make_student(db_session, name="Student Two")
    outsider_u, _, outsider_tok = await _make_student(db_session, name="Outsider")
    assert pres_s.id is not None and s1.id is not None and s2.id is not None

    db_session.add(
        OrganizationRole(
            student_id=pres_s.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    now = datetime.now(timezone.utc)

    # 1. Checked-in activity (for s1; s2 is waitlisted #1)
    act_checked = Activity(
        org_id=org.id,
        created_by=pres_u.id,
        title="Checked-In Event",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.ACTIVE,
        max_participants=1,
        has_waitlist=True,
    )
    # 2. Check-in open activity (s1 registered + active window open; s2 not registered)
    act_open = Activity(
        org_id=org.id,
        created_by=pres_u.id,
        title="Check-In Open Event",
        type=ActivityType.SEMINAR,
        status=ActivityStatus.ACTIVE,
        max_participants=50,
    )
    # 3. Team activity (s1 confirmed team; s2 waitlisted team #1)
    act_team = Activity(
        org_id=org.id,
        created_by=pres_u.id,
        title="Team Cup",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.PUBLISHED,
        registration_mode="TEAM",
        team_size_min=2,
        team_size_max=4,
        max_teams=1,
        has_waitlist=True,
        max_waitlisted_teams=3,
        team_grace_seconds=1800,
    )
    # 4. Walk-in activity (no open window)
    act_walkin = Activity(
        org_id=org.id,
        created_by=pres_u.id,
        title="Walk-In Talk",
        type=ActivityType.SEMINAR,
        status=ActivityStatus.PUBLISHED,
        entry_mode=ActivityEntryMode.WALK_IN,
    )
    db_session.add_all([act_checked, act_open, act_team, act_walkin])
    await db_session.flush()
    assert act_checked.id and act_open.id and act_team.id and act_walkin.id

    sess_c = ActivitySession(
        activity_id=act_checked.id,
        session_number=1,
        session_date=now.date(),
        start_time=now - timedelta(hours=1),
        end_time=now + timedelta(hours=2),
        status=SessionStatus.ACTIVE,
    )
    sess_o = ActivitySession(
        activity_id=act_open.id,
        session_number=1,
        session_date=now.date(),
        start_time=now - timedelta(minutes=10),
        end_time=now + timedelta(hours=2),
        status=SessionStatus.ACTIVE,
    )
    db_session.add_all([sess_c, sess_o])
    await db_session.flush()
    assert sess_c.id and sess_o.id

    win_c = AttendanceWindow(
        session_id=sess_c.id,
        window_number=1,
        qr_token=f"qr-{uuid.uuid4().hex}",
        opens_at=now - timedelta(minutes=30),
        closes_at=now + timedelta(minutes=30),
        is_active=True,
    )
    win_o = AttendanceWindow(
        session_id=sess_o.id,
        window_number=1,
        qr_token=f"qr-{uuid.uuid4().hex}",
        opens_at=now - timedelta(minutes=10),
        closes_at=now + timedelta(minutes=50),
        is_active=True,
    )
    db_session.add_all([win_c, win_o])
    await db_session.flush()
    assert win_c.id and win_o.id

    # s1 checked in to act_checked, registered for act_open, confirmed team in act_team
    db_session.add(
        ActivityRegistration(activity_id=act_checked.id, student_id=s1.id, status=RegistrationStatus.REGISTERED)
    )
    db_session.add(
        AttendanceCheck(
            window_id=win_c.id,
            student_id=s1.id,
            matched_activity_id=act_checked.id,
            is_valid=True,
        )
    )
    db_session.add(
        ActivityRegistration(activity_id=act_open.id, student_id=s1.id, status=RegistrationStatus.REGISTERED)
    )
    team1 = ActivityTeam(
        activity_id=act_team.id, name="ByteForce", leader_student_id=s1.id, status="CONFIRMED"
    )
    team2 = ActivityTeam(
        activity_id=act_team.id,
        name="NullPtr",
        leader_student_id=s2.id,
        status="WAITLISTED",
        waitlist_sequence=1,
        waitlisted_at=now,
    )
    db_session.add_all([team1, team2])
    await db_session.flush()
    assert team1.id and team2.id
    db_session.add(ActivityTeamMembership(activity_id=act_team.id, team_id=team1.id, student_id=s1.id))
    db_session.add(ActivityTeamMembership(activity_id=act_team.id, team_id=team2.id, student_id=s2.id))
    db_session.add(
        RegistrationWaitlist(activity_id=act_checked.id, student_id=s2.id, status=WaitlistStatus.WAITING)
    )
    await db_session.flush()

    r_g = await client.post(
        "/api/messaging/groups",
        json={
            "name": "All Activities Chat",
            "activity_ids": [act_checked.id, act_open.id, act_team.id, act_walkin.id],
            "enable_assistant": True,
        },
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_g.status_code == 201
    cid = r_g.json()["conversation_id"]
    fake_engine.conversations[cid]["members"][f"human:{s1_u.id}"] = "member"
    fake_engine.conversations[cid]["members"][f"human:{s2_u.id}"] = "member"

    # Outsider gets 404
    assert (
        await client.get(
            f"/api/messaging/groups/{cid}/viewer-statuses",
            headers={"Authorization": f"Bearer {outsider_tok}"},
        )
    ).status_code == 404

    # Student 1 sees strictly their own statuses
    r_s1 = await client.get(
        f"/api/messaging/groups/{cid}/viewer-statuses",
        headers={"Authorization": f"Bearer {s1_tok}"},
    )
    assert r_s1.status_code == 200, r_s1.text
    assert r_s1.headers.get("cache-control") == "no-store"
    by_act_s1 = {item["activity_id"]: item for item in r_s1.json()["statuses"]}
    assert by_act_s1[act_checked.id]["kind"] == "checked-in"
    assert by_act_s1[act_open.id]["kind"] == "check-in-open"
    assert by_act_s1[act_team.id]["kind"] == "registered"
    assert "ByteForce" in by_act_s1[act_team.id]["detail"]
    assert by_act_s1[act_walkin.id]["kind"] == "not-registered"
    assert by_act_s1[act_walkin.id]["label"] == "Walk-in"

    # Student 2 sees strictly their own statuses (never s1's!)
    r_s2 = await client.get(
        f"/api/messaging/groups/{cid}/viewer-statuses",
        headers={"Authorization": f"Bearer {s2_tok}"},
    )
    assert r_s2.status_code == 200
    by_act_s2 = {item["activity_id"]: item for item in r_s2.json()["statuses"]}
    assert by_act_s2[act_checked.id]["kind"] == "waitlist"
    assert by_act_s2[act_checked.id]["label"] == "Waitlist #1"
    assert by_act_s2[act_open.id]["kind"] == "not-registered"
    assert by_act_s2[act_team.id]["kind"] == "waitlist"
    assert by_act_s2[act_team.id]["label"] == "Waitlist #1"
    assert "NullPtr" in by_act_s2[act_team.id]["detail"]


async def test_existing_group_join_seq_rollbacks_ai_disabled_and_knowledge_org_scope(
    client, db_session, full_assistant_env, monkeypatch
):
    fake_engine, fake_ai = full_assistant_env

    org1 = Organization(name="Org One", is_active=True)
    org2 = Organization(name="Org Two", is_active=True)
    db_session.add_all([org1, org2])
    await db_session.flush()
    assert org1.id is not None and org2.id is not None

    pres1_u, pres1_s, pres1_tok = await _make_student(db_session, name="Pres One")
    pres2_u, pres2_s, pres2_tok = await _make_student(db_session, name="Pres Two")
    assert pres1_s.id is not None and pres2_s.id is not None

    db_session.add_all(
        [
            OrganizationRole(student_id=pres1_s.id, org_id=org1.id, role=OrgRole.PRESIDENT, is_active=True),
            OrganizationRole(student_id=pres2_s.id, org_id=org2.id, role=OrgRole.PRESIDENT, is_active=True),
        ]
    )
    act1 = Activity(
        org_id=org1.id,
        created_by=pres1_u.id,
        title="Org1 Activity",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
    )
    act2 = Activity(
        org_id=org2.id,
        created_by=pres2_u.id,
        title="Org2 Foreign Activity",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
    )
    db_session.add_all([act1, act2])
    await db_session.flush()
    assert act1.id is not None and act2.id is not None

    # 1. Create plain group with existing pre-join message history (last_seq = 42)
    r_plain = await client.post(
        "/api/messaging/groups",
        json={"name": "Existing History Group", "client_key": "hist-grp-1"},
        headers={"Authorization": f"Bearer {pres1_tok}"},
    )
    assert r_plain.status_code == 201
    cid = r_plain.json()["conversation_id"]
    fake_engine.conversations[cid]["last_seq"] = 42

    # 2. Messaging 503 during add_agent_member rolls back org_id & agent_sub cleanly
    fake_engine.fault_hook = lambda m, p, req: (
        httpx.Response(503, json={"error": "down"}) if p.endswith("/members/add") else None
    )
    r_503 = await client.post(
        f"/api/messaging/groups/{cid}/assistant/enable",
        json={"activity_ids": [act1.id], "mode": "mention_only"},
        headers={"Authorization": f"Bearer {pres1_tok}"},
    )
    fake_engine.fault_hook = None
    assert r_503.status_code == 503
    row = (
        await db_session.exec(
            select(MessagingGroup).where(MessagingGroup.conversation_id == uuid.UUID(cid))
        )
    ).one()
    await db_session.refresh(row)
    assert row.assistant_enabled is False
    assert row.org_id is None
    assert row.agent_sub is None

    # 3. AI Engine 409 conflict rolls back assistant_enabled, agent_sub, AND removes Messaging agent
    fake_ai.fault_hook = lambda m, p, req: (
        httpx.Response(409, json={"error": "group_conflict"}) if m == "PUT" else None
    )
    r_409 = await client.post(
        f"/api/messaging/groups/{cid}/assistant/enable",
        json={"org_id": org1.id, "mode": "mention_only"},
        headers={"Authorization": f"Bearer {pres1_tok}"},
    )
    fake_ai.fault_hook = None
    assert r_409.status_code == 409
    await db_session.refresh(row)
    assert row.assistant_enabled is False
    assert row.agent_sub is None
    assert row.org_id is None
    assert f"agent:org-{org1.id}-assistant" not in fake_engine.conversations[cid]["members"]

    # 4. Successful enable captures last_seq=42 as agent_joined_seq
    r_ok = await client.post(
        f"/api/messaging/groups/{cid}/assistant/enable",
        json={"activity_ids": [act1.id], "mode": "mention_only"},
        headers={"Authorization": f"Bearer {pres1_tok}"},
    )
    assert r_ok.status_code == 200, r_ok.text
    gid_str = r_ok.json()["group_id"]
    assert fake_ai.groups[gid_str]["agent_joined_seq"] == 42
    assert fake_ai.groups[gid_str]["mode"] == "mention_only"

    # 5. PATCH /settings mode='auto', then wipe AI DB -> 404 self-heal preserves BOTH mode='auto' AND agent_joined_seq=42
    r_patch = await client.patch(
        f"/api/messaging/groups/{cid}/assistant/settings",
        json={"mode": "auto"},
        headers={"Authorization": f"Bearer {pres1_tok}"},
    )
    assert r_patch.status_code == 200
    fake_ai.groups.clear()
    r_healed = await client.get(
        f"/api/messaging/groups/{cid}/assistant/settings",
        headers={"Authorization": f"Bearer {pres1_tok}"},
    )
    assert r_healed.status_code == 200
    assert r_healed.json()["mode"] == "auto"
    assert fake_ai.groups[gid_str]["agent_joined_seq"] == 42

    # 5b. Create a new assistant group with client_key, change mode via PATCH /settings,
    #     and verify idempotent replay with original client_key + original assistant_mode still returns 200!
    r_cg = await client.post(
        "/api/messaging/groups",
        json={
            "name": "Replay Stable Mode Group",
            "client_key": "stable-mode-replay-1",
            "activity_ids": [act1.id],
            "enable_assistant": True,
            "assistant_mode": "mention_only",
        },
        headers={"Authorization": f"Bearer {pres1_tok}"},
    )
    assert r_cg.status_code == 201
    cg_cid = r_cg.json()["conversation_id"]
    r_cg_patch = await client.patch(
        f"/api/messaging/groups/{cg_cid}/assistant/settings",
        json={"mode": "auto"},
        headers={"Authorization": f"Bearer {pres1_tok}"},
    )
    assert r_cg_patch.status_code == 200
    r_cg_replay = await client.post(
        "/api/messaging/groups",
        json={
            "name": "Replay Stable Mode Group",
            "client_key": "stable-mode-replay-1",
            "activity_ids": [act1.id],
            "enable_assistant": True,
            "assistant_mode": "mention_only",
        },
        headers={"Authorization": f"Bearer {pres1_tok}"},
    )
    assert r_cg_replay.status_code == 200
    assert r_cg_replay.json()["conversation_id"] == cg_cid

    # 6. Manual knowledge proxy rejects foreign-org activity_id with 422 before hitting AI Engine
    r_foreign_k = await client.post(
        f"/api/messaging/groups/{cid}/assistant/knowledge",
        json={"topic": "venue", "statement": "Hall A", "activity_id": act2.id},
        headers={"Authorization": f"Bearer {pres1_tok}"},
    )
    assert r_foreign_k.status_code == 422
    assert r_foreign_k.json()["error"] == "invalid_activity_id"

    # 7. When AI_ENGINE_ENABLED=False (ai_client=None), explicit assistant enablement fails closed 503
    #    while casual group creation continues working cleanly.
    app.dependency_overrides[get_optional_ai_client] = lambda: None
    try:
        r_casual_ok = await client.post(
            "/api/messaging/groups",
            json={"name": "Casual While AI Off"},
            headers={"Authorization": f"Bearer {pres1_tok}"},
        )
        assert r_casual_ok.status_code == 201
        casual_cid = r_casual_ok.json()["conversation_id"]

        r_create_ai_off = await client.post(
            "/api/messaging/groups",
            json={"name": "AI While Off", "org_id": org1.id, "enable_assistant": True},
            headers={"Authorization": f"Bearer {pres1_tok}"},
        )
        assert r_create_ai_off.status_code == 503

        r_enable_ai_off = await client.post(
            f"/api/messaging/groups/{casual_cid}/assistant/enable",
            json={"org_id": org1.id},
            headers={"Authorization": f"Bearer {pres1_tok}"},
        )
        assert r_enable_ai_off.status_code == 503
        assert f"agent:org-{org1.id}-assistant" not in fake_engine.conversations[casual_cid]["members"]
    finally:
        # Restored by fixture teardown; keep clean
        pass


async def test_viewer_statuses_multi_window_and_priority_waitlist_rank(
    client, db_session, full_assistant_env
):
    fake_engine, _ = full_assistant_env

    org = Organization(name="Multi-Window Org", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    pres_u, pres_s, pres_tok = await _make_student(db_session, name="Pres")
    stu_a_u, stu_a, stu_a_tok = await _make_student(db_session, name="Student A")
    stu_b_u, stu_b, stu_b_tok = await _make_student(db_session, name="Student B")
    assert pres_s.id and stu_a.id and stu_b.id

    db_session.add(
        OrganizationRole(student_id=pres_s.id, org_id=org.id, role=OrgRole.PRESIDENT, is_active=True)
    )
    now = datetime.now(timezone.utc)

    # Multi-window activity: student A scanned Window 1 (closed), Window 2 is OPEN now
    act_multi = Activity(
        org_id=org.id,
        created_by=pres_u.id,
        title="Two-Window Summit",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.ACTIVE,
        max_participants=50,
    )
    # Priority waitlist activity: A joined earlier with allocation_rank=2; B joined later with allocation_rank=1
    act_prio = Activity(
        org_id=org.id,
        created_by=pres_u.id,
        title="Priority Lab",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
        max_participants=1,
        has_waitlist=True,
        priority_departments=["CST"],
    )
    db_session.add_all([act_multi, act_prio])
    await db_session.flush()
    assert act_multi.id and act_prio.id

    sess = ActivitySession(
        activity_id=act_multi.id,
        session_number=1,
        session_date=now.date(),
        start_time=now - timedelta(hours=3),
        end_time=now + timedelta(hours=2),
        status=SessionStatus.ACTIVE,
    )
    db_session.add(sess)
    await db_session.flush()
    assert sess.id

    win1 = AttendanceWindow(
        session_id=sess.id,
        window_number=1,
        qr_token=f"qr-{uuid.uuid4().hex}",
        opens_at=now - timedelta(hours=3),
        closes_at=now - timedelta(hours=2),
        is_active=True,
    )
    win2 = AttendanceWindow(
        session_id=sess.id,
        window_number=2,
        qr_token=f"qr-{uuid.uuid4().hex}",
        opens_at=now - timedelta(minutes=15),
        closes_at=now + timedelta(minutes=30),
        is_active=True,
    )
    db_session.add_all([win1, win2])
    await db_session.flush()
    assert win1.id and win2.id

    db_session.add(
        ActivityRegistration(activity_id=act_multi.id, student_id=stu_a.id, status=RegistrationStatus.REGISTERED)
    )
    db_session.add(
        AttendanceCheck(
            window_id=win1.id,
            student_id=stu_a.id,
            matched_activity_id=act_multi.id,
            is_valid=True,
        )
    )

    db_session.add(
        RegistrationWaitlist(
            activity_id=act_prio.id,
            student_id=stu_a.id,
            status=WaitlistStatus.WAITING,
            joined_at=now - timedelta(hours=2),
            allocation_rank=2,
        )
    )
    db_session.add(
        RegistrationWaitlist(
            activity_id=act_prio.id,
            student_id=stu_b.id,
            status=WaitlistStatus.WAITING,
            joined_at=now - timedelta(hours=1),
            allocation_rank=1,
        )
    )
    await db_session.flush()

    r_g = await client.post(
        "/api/messaging/groups",
        json={
            "name": "Multi & Priority Group",
            "activity_ids": [act_multi.id, act_prio.id],
            "enable_assistant": True,
        },
        headers={"Authorization": f"Bearer {pres_tok}"},
    )
    assert r_g.status_code == 201
    cid = r_g.json()["conversation_id"]
    fake_engine.conversations[cid]["members"][f"human:{stu_a_u.id}"] = "member"
    fake_engine.conversations[cid]["members"][f"human:{stu_b_u.id}"] = "member"

    # Before scanning Window 2, Student A MUST see 'check-in-open' (not stale 'checked-in' from Window 1)
    # and Waitlist #2 on priority activity
    r_a1 = await client.get(
        f"/api/messaging/groups/{cid}/viewer-statuses",
        headers={"Authorization": f"Bearer {stu_a_tok}"},
    )
    assert r_a1.status_code == 200
    by_a1 = {s["activity_id"]: s for s in r_a1.json()["statuses"]}
    assert by_a1[act_multi.id]["kind"] == "check-in-open"
    assert by_a1[act_prio.id]["kind"] == "waitlist"
    assert by_a1[act_prio.id]["label"] == "Waitlist #2"

    # Student B has allocation_rank=1 despite later joined_at -> Waitlist #1
    r_b = await client.get(
        f"/api/messaging/groups/{cid}/viewer-statuses",
        headers={"Authorization": f"Bearer {stu_b_tok}"},
    )
    assert r_b.status_code == 200
    by_b = {s["activity_id"]: s for s in r_b.json()["statuses"]}
    assert by_b[act_prio.id]["kind"] == "waitlist"
    assert by_b[act_prio.id]["label"] == "Waitlist #1"

    # Once Student A scans Window 2 too, status becomes 'checked-in'
    db_session.add(
        AttendanceCheck(
            window_id=win2.id,
            student_id=stu_a.id,
            matched_activity_id=act_multi.id,
            is_valid=True,
        )
    )
    await db_session.flush()
    r_a2 = await client.get(
        f"/api/messaging/groups/{cid}/viewer-statuses",
        headers={"Authorization": f"Bearer {stu_a_tok}"},
    )
    assert r_a2.status_code == 200
    by_a2 = {s["activity_id"]: s for s in r_a2.json()["statuses"]}
    assert by_a2[act_multi.id]["kind"] == "checked-in"
