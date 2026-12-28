"""Real-PostgreSQL tests for V2 Personal DM, 3-step proposal protocol, C7/C10, rollback, overlay, sweep, and NullPool concurrency."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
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
from app.models.attendance_window import AttendanceWindow
from app.models.enums import (
    ActivityStatus,
    ActivityType,
    AttendanceMode,
    Department,
    OrgRole,
    SessionStatus,
    UserType,
)
from app.models.messaging import AIApprovalReceipt, AIPersonalDm
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.session_volunteer import SessionVolunteer
from app.models.student import Student
from app.models.user import User
from app.schemas.ai_tools_v2 import compute_activity_version, compute_proposal_content_hash
from app.services.permission_service import ALL_FULL_ORG_POWERS
from app.services.personal_assistant_executor import (
    ProposalExecutionError,
    execute_approved_proposal,
)
from app.services.personal_assistant_service import sweep_unsynced_proposal_receipts
from tests.migrations import migrate
from tests.test_ai.test_m4_draft_recheck_sweep import M4FakeAIEngine
from tests.test_messaging.test_messaging_api import FakeMessagingEngine

WAIT_TIMEOUT = 5.0


class V2FakeAIEngine(M4FakeAIEngine):
    """Extends M4FakeAIEngine with V2 `/v1/personal-dms/*` and `/v1/proposals/*` endpoints."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.personal_dms: dict[str, dict[str, Any]] = {}
        self.proposals: dict[str, dict[str, Any]] = {}
        self.finalize_calls: list[dict[str, Any]] = []
        self.fail_finalize_status: Optional[int] = None
        self.tamper_begin_hash: Optional[str] = None
        self.on_begin_decision: Optional[Callable[[str, dict[str, Any]], None]] = None

    def seed_proposal(
        self,
        *,
        proposal_id: str,
        owner_user_id: str,
        conversation_id: str,
        org_id: int,
        revision: int,
        actions: list[dict[str, Any]],
        allowed_variants: list[str],
        preferred_variant: str = "publish",
        expected_versions: Optional[dict[str, str]] = None,
        hydrated_entities: Optional[dict[str, Any]] = None,
        status: str = "pending_approval",
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        rec: dict[str, Any] = {
            "proposal_id": proposal_id,
            "owner_user_id": owner_user_id,
            "conversation_id": conversation_id,
            "org_id": org_id,
            "org_name": "",
            "revision": revision,
            "status": status,
            "kind": actions[0]["type"] if actions else "action",
            "title": actions[0].get("title", "Proposal") if actions else "Proposal",
            "summary": "Review proposed changes",
            "cloned_from": None,
            "changes_from_previous": [],
            "allowed_variants": list(allowed_variants),
            "preferred_variant": preferred_variant,
            "publish_blockers": [],
            "warnings": [],
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "actions": actions,
            "expected_versions": dict(expected_versions or {}),
            "decision": None,
            "execution_result": None,
            "error": None,
        }
        if hydrated_entities is not None:
            rec["hydrated_entities"] = hydrated_entities
        self.proposals[proposal_id] = rec
        return rec

    def _public_proposal(self, rec: dict[str, Any]) -> dict[str, Any]:
        return {
            k: v
            for k, v in rec.items()
            if k not in ("owner_user_id", "expected_versions")
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        parts = [p for p in path.split("/") if p]

        # PUT /v1/personal-dms/{user_id}
        if method == "PUT" and len(parts) == 3 and parts[0] == "v1" and parts[1] == "personal-dms":
            if self.fault_hook is not None:
                injected = self.fault_hook(method, path, request)
                if isinstance(injected, Exception):
                    raise injected
                if isinstance(injected, httpx.Response):
                    return injected
            self._verify(request, "personal_dms:write")
            uid = parts[2]
            body = json.loads(request.content.decode("utf-8"))
            assert body["agent_sub"] == f"pa-{uid}"
            existing = self.personal_dms.get(uid)
            if existing and (
                existing["conversation_id"] != body["conversation_id"]
                or existing["agent_sub"] != body["agent_sub"]
            ):
                return httpx.Response(409, json={"error": "personal_dm_conflict"})
            self.personal_dms[uid] = body
            return httpx.Response(204)

        # GET /v1/proposals/{proposal_id}
        if method == "GET" and len(parts) == 3 and parts[0] == "v1" and parts[1] == "proposals":
            if self.fault_hook is not None:
                injected = self.fault_hook(method, path, request)
                if isinstance(injected, Exception):
                    raise injected
                if isinstance(injected, httpx.Response):
                    return injected
            claims = self._verify(request, "proposals:read")
            pid = parts[2]
            rec = self.proposals.get(pid)
            if rec is None or rec["owner_user_id"] != claims.get("actor_id"):
                return httpx.Response(404, json={"error": "proposal_not_found"})
            return httpx.Response(200, json=self._public_proposal(rec))

        # POST /v1/proposals/{proposal_id}/begin-decision
        if (
            method == "POST"
            and len(parts) == 4
            and parts[0] == "v1"
            and parts[1] == "proposals"
            and parts[3] == "begin-decision"
        ):
            if self.fault_hook is not None:
                injected = self.fault_hook(method, path, request)
                if isinstance(injected, Exception):
                    raise injected
                if isinstance(injected, httpx.Response):
                    return injected
            claims = self._verify(request, "proposals:write")
            pid = parts[2]
            rec = self.proposals.get(pid)
            if rec is None or rec["owner_user_id"] != claims.get("actor_id"):
                return httpx.Response(404, json={"error": "proposal_not_found"})
            body = json.loads(request.content.decode("utf-8"))
            if body["revision"] < rec["revision"]:
                return httpx.Response(409, json={"error": "proposal_superseded"})
            if rec["status"] == "executing":
                return httpx.Response(409, json={"error": "proposal_executing"})
            if rec["status"] in ("executed", "cancelled", "failed"):
                return httpx.Response(409, json={"error": "proposal_already_decided"})
            if body["decision"] == "approve" and body["variant"] not in rec["allowed_variants"]:
                return httpx.Response(409, json={"error": "invalid_variant"})

            if body["decision"] == "cancel":
                rec["status"] = "cancelled"
                rec["decision"] = {
                    "decision": "cancel",
                    "variant": None,
                    "decided_at": datetime.now(timezone.utc).isoformat(),
                }
                chash = compute_proposal_content_hash(
                    proposal_id=pid,
                    revision=rec["revision"],
                    org_id=rec["org_id"],
                    variant="cancel",
                    actions=rec["actions"],
                )
            else:
                rec["status"] = "executing"
                chash = self.tamper_begin_hash or compute_proposal_content_hash(
                    proposal_id=pid,
                    revision=rec["revision"],
                    org_id=rec["org_id"],
                    variant=body["variant"],
                    actions=rec["actions"],
                )
            if self.on_begin_decision is not None:
                self.on_begin_decision(pid, body)
            return httpx.Response(
                200,
                json={
                    "proposal_id": pid,
                    "owner_user_id": rec["owner_user_id"],
                    "conversation_id": rec["conversation_id"],
                    "org_id": rec["org_id"],
                    "revision": rec["revision"],
                    "status": rec["status"],
                    "decision": body["decision"],
                    "variant": body["variant"],
                    "content_hash": chash,
                    "actions": rec["actions"],
                    "expected_versions": rec["expected_versions"],
                },
            )

        # POST /v1/proposals/{proposal_id}/finalize-decision
        if (
            method == "POST"
            and len(parts) == 4
            and parts[0] == "v1"
            and parts[1] == "proposals"
            and parts[3] == "finalize-decision"
        ):
            if self.fault_hook is not None:
                injected = self.fault_hook(method, path, request)
                if isinstance(injected, Exception):
                    raise injected
                if isinstance(injected, httpx.Response):
                    return injected
            claims = self._verify(request, "proposals:write")
            pid = parts[2]
            body = json.loads(request.content.decode("utf-8"))
            self.finalize_calls.append({"proposal_id": pid, "actor_id": claims.get("actor_id"), "body": body})
            if self.fail_finalize_status is not None:
                return httpx.Response(self.fail_finalize_status, json={"error": "temporary_blip"})
            rec = self.proposals.get(pid)
            if rec is None or rec["owner_user_id"] != claims.get("actor_id"):
                return httpx.Response(404, json={"error": "proposal_not_found"})
            if body.get("revert_to_pending"):
                rec["status"] = "pending_approval"
            elif body["execution_status"] == "succeeded":
                rec["status"] = "executed"
                rec["execution_result"] = body["execution_result"]
                rec["decision"] = {
                    "decision": body["decision"],
                    "variant": body["variant"],
                    "decided_at": datetime.now(timezone.utc).isoformat(),
                }
            elif body["execution_status"] == "cancelled":
                rec["status"] = "cancelled"
            else:
                rec["status"] = "failed"
                rec["error"] = body.get("error")
            rec["updated_at"] = datetime.now(timezone.utc).isoformat()
            return httpx.Response(200, json=self._public_proposal(rec))

        return super().handle(request)


@pytest_asyncio.fixture
async def v2_env(monkeypatch):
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
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KID", "msg-v2-k1")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KEY_FILE", None)
    monkeypatch.setattr(
        settings,
        "MESSAGING_SIGNING_KEY_PEM",
        SecretStr(serialize_private_key_pkcs8_pem(msg_priv).decode("utf-8")),
    )
    monkeypatch.setattr(settings, "AI_ENGINE_ENABLED", True)
    monkeypatch.setattr(settings, "AI_ENGINE_HTTP_URL", "http://ai-engine.test")
    monkeypatch.setattr(settings, "AI_CORE_JWT_ISSUER", "campusly-core")
    monkeypatch.setattr(settings, "AI_CORE_SIGNING_KID", "core-v2-k1")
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
        json.dumps({"ai-v2-k1": serialize_public_key_spki_pem(ai_priv).decode("utf-8")}),
    )
    reset_messaging_runtime()
    reset_ai_runtime()

    fake_msg = FakeMessagingEngine(
        public_key=msg_priv.public_key(),
        kid="msg-v2-k1",
        app_id="campusly",
        issuer="campusly-core-test",
    )
    fake_ai = V2FakeAIEngine(
        public_key=core_priv.public_key(),
        kid="core-v2-k1",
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
        yield fake_msg, fake_ai, ai_client
    finally:
        app.dependency_overrides.pop(get_engine_client, None)
        app.dependency_overrides.pop(get_optional_ai_client, None)
        await msg_http.aclose()
        await ai_http.aclose()
        reset_ai_runtime()
        reset_messaging_runtime()


async def _mk_student(
    session: AsyncSession,
    *,
    name: str,
    university_id: Optional[str] = None,
) -> tuple[User, Student]:
    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        email=f"{uid[:8]}@nuist.edu.cn",
        password_hash=hash_password("Pass1234!"),
        name=name,
        user_type=UserType.STUDENT,
        is_active=True,
    )
    session.add(user)
    await session.flush()
    stu = Student(
        user_id=uid,
        student_id=university_id or f"STU-{uid[:8]}",
        department=Department.CST,
        year=3,
    )
    session.add(stu)
    await session.flush()
    return user, stu


async def test_personal_dm_eligibility_lazy_provisioning_and_principal_resolve(
    client, db_session, v2_env
):
    fake_msg, fake_ai, _ = v2_env
    org = Organization(name="CESS", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_student(db_session, name="Chandra")
    vp, vp_stu = await _mk_student(db_session, name="VP Sam")
    assert pres_stu.id and vp_stu.id
    role = OrganizationRole(
        student_id=pres_stu.id,
        org_id=org.id,
        role=OrgRole.PRESIDENT,
        is_active=True,
    )
    db_session.add_all(
        [
            role,
            OrganizationRole(
                student_id=vp_stu.id,
                org_id=org.id,
                role=OrgRole.VICE_PRESIDENT,
                is_active=True,
            ),
        ]
    )
    await db_session.flush()

    pres_headers = {"Authorization": f"Bearer {create_access_token({'sub': pres.id})}"}
    vp_headers = {"Authorization": f"Bearer {create_access_token({'sub': vp.id})}"}

    # 1. VP receives eligible=False cleanly
    r_vp = await client.post("/api/messaging/assistant/personal-dm", headers=vp_headers)
    assert r_vp.status_code == 200
    assert r_vp.headers.get("cache-control") == "no-store"
    assert r_vp.json() == {
        "eligible": False,
        "conversation_id": None,
        "agent_sub": None,
        "assistant_name": None,
        "default_timezone": "Asia/Shanghai",
        "organizations": [],
    }

    # 2. Eligible president lazily provisions canonical direct DM + syncs AI Engine
    r1 = await client.post("/api/messaging/assistant/personal-dm", json={}, headers=pres_headers)
    assert r1.status_code == 200, r1.text
    assert r1.headers.get("cache-control") == "no-store"
    body1 = r1.json()
    assert body1["eligible"] is True
    assert body1["agent_sub"] == f"pa-{pres.id}"
    assert body1["assistant_name"] == "Campusly Assistant"
    assert body1["organizations"] == [
        {
            "org_id": org.id,
            "name": "CESS",
            "role": "PRESIDENT",
            "is_acting": False,
            "display_title": None,
            "powers": list(ALL_FULL_ORG_POWERS),
            "can_manage_members": True,
            "can_manage_acting_presidents": True,
        }
    ]
    conv_id = body1["conversation_id"]
    assert conv_id in fake_msg.conversations
    assert fake_msg.conversations[conv_id]["kind"] == "direct"
    assert pres.id in fake_ai.personal_dms

    # 3. Second call is idempotent without re-provisioning
    req_count_before = len(fake_msg.recorded_requests)
    r2 = await client.post("/api/messaging/assistant/personal-dm", headers=pres_headers)
    assert r2.status_code == 200
    assert r2.json()["conversation_id"] == conv_id
    assert len(fake_msg.recorded_requests) == req_count_before

    # 4. principals/resolve resolves pa-<user_id> as kind="agent"
    r_prof = await client.post(
        "/api/messaging/principals/resolve",
        json={"ids": [f"pa-{pres.id}", pres.id]},
        headers=pres_headers,
    )
    assert r_prof.status_code == 200
    profs = r_prof.json()["principals"]
    assert profs[0] == {
        "id": f"pa-{pres.id}",
        "display_name": "Campusly Assistant",
        "avatar_url": None,
        "kind": "agent",
        "org": None,
    }
    assert profs[1]["kind"] == "human"

    # 4b. Regular human DM endpoint MUST reject `pa-<user_id>` agent peer (404, no conversation provisioned)
    dm_req_before = len(fake_msg.recorded_requests)
    r_dm_agent = await client.post(
        "/api/messaging/dm",
        json={"peer_user_id": f"pa-{pres.id}"},
        headers=vp_headers,
    )
    assert r_dm_agent.status_code == 404
    assert len(fake_msg.recorded_requests) == dm_req_before

    # 4c. Disabled `ai_personal_dms` row is cleanly reactivated + resynced on open_personal_dm
    dm_row = (
        await db_session.exec(select(AIPersonalDm).where(AIPersonalDm.user_id == pres.id))
    ).first()
    assert dm_row is not None
    dm_row.status = "disabled"
    db_session.add(dm_row)
    await db_session.flush()
    r_reactivate = await client.post("/api/messaging/assistant/personal-dm", headers=pres_headers)
    assert r_reactivate.status_code == 200, r_reactivate.text
    assert r_reactivate.json()["conversation_id"] == conv_id
    await db_session.refresh(dm_row)
    assert dm_row.status == "active"

    # 4d. When AI Engine is disabled (`ai_client=None`), personal-dm fails closed (503) BEFORE
    #     provisioning a Messaging conversation or inserting an ai_personal_dms row!
    pres2, pres2_stu = await _mk_student(db_session, name="Pres Disabled AI")
    assert pres2_stu.id
    db_session.add(
        OrganizationRole(
            student_id=pres2_stu.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    await db_session.flush()
    pres2_headers = {"Authorization": f"Bearer {create_access_token({'sub': pres2.id})}"}
    prev_override = app.dependency_overrides[get_optional_ai_client]
    app.dependency_overrides[get_optional_ai_client] = lambda: None
    try:
        req_count_disabled = len(fake_msg.recorded_requests)
        r_ai_off = await client.post(
            "/api/messaging/assistant/personal-dm", headers=pres2_headers
        )
        assert r_ai_off.status_code == 503
        assert len(fake_msg.recorded_requests) == req_count_disabled
        assert (
            await db_session.exec(
                select(AIPersonalDm).where(AIPersonalDm.user_id == pres2.id)
            )
        ).first() is None
    finally:
        app.dependency_overrides[get_optional_ai_client] = prev_override

    # 5. Revoking president role immediately flips eligible -> False
    role.is_active = False
    db_session.add(role)
    await db_session.flush()
    r_rev = await client.post("/api/messaging/assistant/personal-dm", headers=pres_headers)
    assert r_rev.status_code == 200
    assert r_rev.json()["eligible"] is False


async def test_all_12_proposal_actions_two_button_create_and_v1_group_link(
    client, db_session, v2_env
):
    fake_msg, fake_ai, _ = v2_env
    org = Organization(name="CESS", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_student(db_session, name="Chandra")
    vol_a, stu_a = await _mk_student(db_session, name="Rahim", university_id="STU-2023-0012")
    vol_b, stu_b = await _mk_student(db_session, name="Sara", university_id="STU-2023-0013")
    assert pres_stu.id and stu_a.id and stu_b.id
    db_session.add(
        OrganizationRole(
            student_id=pres_stu.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    await db_session.flush()

    headers = {"Authorization": f"Bearer {create_access_token({'sub': pres.id})}"}
    dm_id = (
        await client.post("/api/messaging/assistant/personal-dm", headers=headers)
    ).json()["conversation_id"]

    now = datetime.now(timezone.utc)
    s1_start = now + timedelta(days=5)
    s1_end = s1_start + timedelta(hours=3)
    s2_start = now + timedelta(days=6)
    s2_end = s2_start + timedelta(hours=2)

    # --- 1. create_activity_bundle (variant="publish" + create_group=True) ---
    p_pub = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_pub,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["publish", "draft"],
        actions=[
            {
                "type": "create_activity_bundle",
                "title": "Python Bootcamp 2026",
                "activity_type": "WORKSHOP",
                "description": "Hands-on workshop",
                "category": "Technology",
                "entry_mode": "REGISTERED",
                "max_participants": 60,
                "has_waitlist": True,
                "waitlist_max": 20,
                "create_group": True,
                "sessions": [
                    {
                        "session_date": s1_start.date().isoformat(),
                        "start_time": s1_start.isoformat(),
                        "end_time": s1_end.isoformat(),
                        "location": "Hall B201",
                    }
                ],
            }
        ],
    )
    r_pub = await client.post(
        f"/api/messaging/assistant/proposals/{p_pub}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "publish"},
        headers=headers,
    )
    assert r_pub.status_code == 200, r_pub.text
    res_pub = r_pub.json()
    assert res_pub["status"] == "executed"
    assert res_pub["org_name"] == "CESS"
    act_id = res_pub["execution_result"]["activity_id"]
    assert act_id is not None
    assert res_pub["execution_result"]["activity_status"] == "PUBLISHED"
    assert len(res_pub["execution_result"]["created_session_ids"]) == 1
    assert res_pub["execution_result"]["group_conversation_id"] is not None

    # --- 2. create_activity_bundle (variant="draft"), then add_session + update_activity + publish_activity ---
    p_draft = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_draft,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["draft"],
        preferred_variant="draft",
        actions=[
            {
                "type": "create_activity_bundle",
                "title": "Draft Talk",
                "activity_type": "SEMINAR",
                "sessions": [],
            }
        ],
    )
    r_draft = await client.post(
        f"/api/messaging/assistant/proposals/{p_draft}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "draft"},
        headers=headers,
    )
    assert r_draft.status_code == 200, r_draft.text
    draft_id = r_draft.json()["execution_result"]["activity_id"]
    assert r_draft.json()["execution_result"]["activity_status"] == "DRAFT"

    draft_row = await db_session.get(Activity, draft_id)
    assert draft_row is not None
    v_draft = compute_activity_version(draft_row, [])

    # Bundled [update_activity, add_session, publish_activity] in ONE transaction!
    p_bundle_pub = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_bundle_pub,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(draft_id): v_draft},
        actions=[
            {
                "type": "update_activity",
                "activity_id": draft_id,
                "expected_version": v_draft,
                "patch": {"title": "Published Talk", "max_participants": 40},
            },
            {
                "type": "add_session",
                "activity_id": draft_id,
                "expected_version": v_draft,
                "session": {
                    "session_date": s1_start.date().isoformat(),
                    "start_time": s1_start.isoformat(),
                    "end_time": s1_end.isoformat(),
                    "location": "Room 301",
                },
            },
            {
                "type": "add_session",
                "activity_id": draft_id,
                "expected_version": v_draft,
                "session": {
                    "session_date": s2_start.date().isoformat(),
                    "start_time": s2_start.isoformat(),
                    "end_time": s2_end.isoformat(),
                    "location": "Room 302",
                },
            },
            {
                "type": "publish_activity",
                "activity_id": draft_id,
                "expected_version": v_draft,
                "create_group": False,
            },
        ],
    )
    r_bp = await client.post(
        f"/api/messaging/assistant/proposals/{p_bundle_pub}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_bp.status_code == 200, r_bp.text
    sess_ids = r_bp.json()["execution_result"]["created_session_ids"]
    assert len(sess_ids) == 2

    # --- 3. update_session + delete_session ---
    await db_session.refresh(draft_row)
    curr_sessions = list(
        (
            await db_session.exec(
                select(ActivitySession).where(ActivitySession.activity_id == draft_id)
            )
        ).all()
    )
    v_after = compute_activity_version(draft_row, curr_sessions)
    p_sess_edit = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_sess_edit,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(draft_id): v_after},
        actions=[
            {
                "type": "update_session",
                "activity_id": draft_id,
                "session_id": sess_ids[0],
                "expected_version": v_after,
                "session": {
                    "session_date": s1_start.date().isoformat(),
                    "start_time": (s1_start + timedelta(minutes=30)).isoformat(),
                    "end_time": (s1_end + timedelta(minutes=30)).isoformat(),
                    "location": "Auditorium Main",
                },
            },
            {
                "type": "delete_session",
                "activity_id": draft_id,
                "session_id": sess_ids[1],
                "expected_version": v_after,
            },
        ],
    )
    r_se = await client.post(
        f"/api/messaging/assistant/proposals/{p_sess_edit}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_se.status_code == 200, r_se.text

    # --- 4. Bundled event-day: create_attendance_window + assign_session_volunteers ---
    pub_sess_id = res_pub["execution_result"]["created_session_ids"][0]
    p_ev = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_ev,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "create_attendance_window",
                "activity_id": act_id,
                "session_id": pub_sess_id,
                "attendance_mode": "VOLUNTEER",
                "is_live": False,
                "opens_at": s1_start.isoformat(),
                "closes_at": (s1_start + timedelta(minutes=30)).isoformat(),
            },
            {
                "type": "assign_session_volunteers",
                "activity_id": act_id,
                "session_id": pub_sess_id,
                "student_ids": [stu_a.id, stu_b.id],
            },
        ],
    )
    r_ev = await client.post(
        f"/api/messaging/assistant/proposals/{p_ev}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_ev.status_code == 200, r_ev.text
    win_id = r_ev.json()["execution_result"]["created_window_ids"][0]
    assert set(r_ev.json()["execution_result"]["assigned_volunteer_student_ids"]) == {
        stu_a.id,
        stu_b.id,
    }

    # --- 5. extend / deactivate / activate window + remove_session_volunteer ---
    p_win_ops = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_win_ops,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "extend_attendance_window",
                "activity_id": act_id,
                "window_id": win_id,
                "additional_minutes": 15,
            },
            {
                "type": "deactivate_attendance_window",
                "activity_id": act_id,
                "window_id": win_id,
            },
            {
                "type": "activate_attendance_window",
                "activity_id": act_id,
                "window_id": win_id,
            },
            {
                "type": "remove_session_volunteer",
                "activity_id": act_id,
                "session_id": pub_sess_id,
                "student_id": stu_b.id,
            },
        ],
    )
    r_wo = await client.post(
        f"/api/messaging/assistant/proposals/{p_win_ops}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_wo.status_code == 200, r_wo.text
    win_row = await db_session.get(AttendanceWindow, win_id)
    assert win_row is not None and win_row.is_active is True
    assert win_row.closes_at == s1_start + timedelta(minutes=45)

    # --- 6. Cancel proposal ---
    p_cancel = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_cancel,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["draft"],
        preferred_variant="draft",
        actions=[
            {
                "type": "create_activity_bundle",
                "title": "Cancelled Idea",
                "activity_type": "GENERAL",
                "sessions": [],
            }
        ],
    )
    # Rejects cancel with variant (422)
    r_bad_cancel = await client.post(
        f"/api/messaging/assistant/proposals/{p_cancel}/decisions",
        json={"revision": 1, "decision": "cancel", "variant": "draft"},
        headers=headers,
    )
    assert r_bad_cancel.status_code == 422

    r_cancel = await client.post(
        f"/api/messaging/assistant/proposals/{p_cancel}/decisions",
        json={"revision": 1, "decision": "cancel"},
        headers=headers,
    )
    assert r_cancel.status_code == 200, r_cancel.text
    assert r_cancel.json()["status"] == "cancelled"


async def test_c7_hash_mismatch_staleness_rollback_revocation_overlay_and_sweep(
    client, db_session, v2_env
):
    _, fake_ai, ai_client = v2_env
    org = Organization(name="CESS", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_student(db_session, name="Chandra")
    vol_a, stu_a = await _mk_student(db_session, name="Rahim", university_id="STU-2023-0012")
    assert pres_stu.id and stu_a.id
    role = OrganizationRole(
        student_id=pres_stu.id,
        org_id=org.id,
        role=OrgRole.PRESIDENT,
        is_active=True,
    )
    db_session.add(role)

    now = datetime.now(timezone.utc)
    s_start = now + timedelta(days=3)
    s_end = s_start + timedelta(hours=3)
    act = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Original Workshop",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
        start_date=s_start,
        end_date=s_end,
    )
    db_session.add(act)
    await db_session.flush()
    assert act.id

    sess = ActivitySession(
        activity_id=act.id,
        session_number=1,
        session_date=s_start.date(),
        start_time=s_start,
        end_time=s_end,
        location="Hall B201",
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(sess)
    await db_session.flush()
    assert sess.id

    existing_win = AttendanceWindow(
        session_id=sess.id,
        window_number=1,
        qr_token="qr-existing-1",
        opens_at=s_start,
        closes_at=s_start + timedelta(minutes=30),
        is_active=True,
        attendance_mode=AttendanceMode.VOLUNTEER,
    )
    db_session.add(existing_win)
    await db_session.flush()

    headers = {"Authorization": f"Bearer {create_access_token({'sub': pres.id})}"}
    dm_id = (
        await client.post("/api/messaging/assistant/personal-dm", headers=headers)
    ).json()["conversation_id"]

    # --- 1. C7 tampered content_hash refused with ZERO DB writes ---
    p_tamper = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_tamper,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["draft"],
        preferred_variant="draft",
        actions=[
            {
                "type": "create_activity_bundle",
                "title": "Should Never Exist",
                "activity_type": "WORKSHOP",
                "sessions": [],
            }
        ],
    )
    fake_ai.tamper_begin_hash = "0" * 64
    r_tamper = await client.post(
        f"/api/messaging/assistant/proposals/{p_tamper}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "draft"},
        headers=headers,
    )
    fake_ai.tamper_begin_hash = None
    assert r_tamper.status_code == 409
    assert r_tamper.json()["error"] == "content_hash_mismatch"
    assert (
        await db_session.exec(select(Activity).where(Activity.title == "Should Never Exist"))
    ).first() is None

    # --- 2. Atomic bundle rollback on partial failure (assign volunteer + overlapping window) ---
    p_rollback = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_rollback,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "assign_session_volunteers",
                "activity_id": act.id,
                "session_id": sess.id,
                "student_ids": [stu_a.id],
            },
            {
                "type": "create_attendance_window",
                "activity_id": act.id,
                "session_id": sess.id,
                "attendance_mode": "VOLUNTEER",
                "is_live": False,
                "opens_at": (s_start + timedelta(minutes=10)).isoformat(),
                "closes_at": (s_start + timedelta(minutes=40)).isoformat(),
            },
        ],
    )
    r_rb = await client.post(
        f"/api/messaging/assistant/proposals/{p_rollback}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_rb.status_code == 409
    assert r_rb.json()["error"] == "window_overlap"
    # Action 1 (volunteer assignment) MUST be 100% rolled back!
    vol_check = (
        await db_session.exec(
            select(SessionVolunteer).where(
                SessionVolunteer.session_id == sess.id,
                SessionVolunteer.student_id == stu_a.id,
            )
        )
    ).first()
    assert vol_check is None

    # --- 3. Optimistic staleness conflict (expected_version mismatch) ---
    p_stale = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_stale,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(act.id): "act-0000000000000000"},
        actions=[
            {
                "type": "update_activity",
                "activity_id": act.id,
                "expected_version": "act-0000000000000000",
                "patch": {"title": "Stale Overwrite"},
            }
        ],
    )
    r_stale = await client.post(
        f"/api/messaging/assistant/proposals/{p_stale}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_stale.status_code == 409
    assert r_stale.json()["error"] == "stale_activity"
    assert "current_proposal" in r_stale.json()
    await db_session.refresh(act)
    assert act.title == "Original Workshop"

    # --- 4. AI Engine Step 3 finalize-decision blip -> 200 + receipt overlay + APScheduler sweep ---
    p_blip = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_blip,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "assign_session_volunteers",
                "activity_id": act.id,
                "session_id": sess.id,
                "student_ids": [stu_a.id],
            }
        ],
    )
    fake_ai.fail_finalize_status = 503
    r_blip = await client.post(
        f"/api/messaging/assistant/proposals/{p_blip}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    # Core ALREADY committed -> MUST return 200 with executed status!
    assert r_blip.status_code == 200, r_blip.text
    assert r_blip.json()["status"] == "executed"
    assert r_blip.json()["execution_result"]["assigned_volunteer_student_ids"] == [stu_a.id]

    # AI Engine still thinks proposal is "executing" because finalize blipped!
    assert fake_ai.proposals[p_blip]["status"] == "executing"

    # GET /api/messaging/assistant/proposals/{id} MUST overlay authoritative local receipt!
    r_get_overlay = await client.get(
        f"/api/messaging/assistant/proposals/{p_blip}",
        headers=headers,
    )
    assert r_get_overlay.status_code == 200
    assert r_get_overlay.json()["status"] == "executed"
    assert r_get_overlay.json()["allowed_variants"] == []
    assert r_get_overlay.json()["execution_result"]["assigned_volunteer_student_ids"] == [stu_a.id]

    # Default grace window (min_age_seconds=15) skips freshly committed receipt so sweep never
    # races with in-flight Step 2.5 `create_group` / Step 3 calls.
    sweep_fresh = await sweep_unsynced_proposal_receipts(ai_client=ai_client)
    assert sweep_fresh["synced"] == 0 and sweep_fresh["aborted_unavailable"] == 0

    # With min_age_seconds=0, sweep circuit-breaks while AI Engine is still returning 503
    sweep_down = await sweep_unsynced_proposal_receipts(
        ai_client=ai_client, min_age_seconds=0
    )
    assert sweep_down["aborted_unavailable"] == 1
    assert sweep_down["synced"] == 0

    # AI Engine recovers -> sweep reconciles receipt and sets ai_synced_at!
    fake_ai.fail_finalize_status = None
    sweep_ok = await sweep_unsynced_proposal_receipts(
        ai_client=ai_client, min_age_seconds=0
    )
    assert sweep_ok["synced"] >= 1
    assert fake_ai.proposals[p_blip]["status"] == "executed"
    receipt_row = (
        await db_session.exec(
            select(AIApprovalReceipt).where(
                AIApprovalReceipt.proposal_id == uuid.UUID(p_blip)
            )
        )
    ).first()
    assert receipt_row is not None and receipt_row.ai_synced_at is not None

    # --- 5. Mid-proposal role revocation -> 403 permission_denied ---
    p_rev = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_rev,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["draft"],
        preferred_variant="draft",
        actions=[
            {
                "type": "create_activity_bundle",
                "title": "After Revocation",
                "activity_type": "GENERAL",
                "sessions": [],
            }
        ],
    )
    role.is_active = False
    db_session.add(role)
    await db_session.flush()

    r_rev_get = await client.get(f"/api/messaging/assistant/proposals/{p_rev}", headers=headers)
    assert r_rev_get.status_code == 403
    assert r_rev_get.json()["error"] == "permission_denied"

    r_rev_dec = await client.post(
        f"/api/messaging/assistant/proposals/{p_rev}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "draft"},
        headers=headers,
    )
    assert r_rev_dec.status_code == 403
    assert r_rev_dec.json()["error"] == "permission_denied"


async def test_nullpool_concurrent_double_tap_approval_idempotency_and_variant_race(postgres_url):
    """Real PostgreSQL NullPool concurrency test for C10 idempotency and conflicting variant race."""
    schema = f"v2_race_{uuid.uuid4().hex}"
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

        async with maker() as s:
            org = Organization(name="Race Org", is_active=True)
            uid = str(uuid.uuid4())
            pres = User(
                id=uid,
                email=f"{uid[:8]}@nuist.edu.cn",
                password_hash="x",
                name="Concurrent Pres",
                user_type=UserType.STUDENT,
                is_active=True,
            )
            s.add_all([org, pres])
            await s.flush()
            assert org.id
            stu = Student(user_id=uid, student_id=f"S{uid[:8]}", department=Department.CST, year=3)
            s.add(stu)
            await s.flush()
            assert stu.id
            s.add(
                OrganizationRole(
                    student_id=stu.id,
                    org_id=org.id,
                    role=OrgRole.PRESIDENT,
                    is_active=True,
                )
            )
            await s.commit()

        now = datetime.now(timezone.utc)
        s_start = now + timedelta(days=5)
        s_end = s_start + timedelta(hours=2)

        # --- Case 1: Identical concurrent double-tap approval (same variant="publish") ---
        p1 = uuid.uuid4()
        actions1 = [
            {
                "type": "create_activity_bundle",
                "title": "Double Tap Workshop",
                "activity_type": "WORKSHOP",
                "create_group": False,
                "sessions": [
                    {
                        "session_date": s_start.date().isoformat(),
                        "start_time": s_start.isoformat(),
                        "end_time": s_end.isoformat(),
                        "location": "Room 101",
                    }
                ],
            }
        ]
        chash1 = compute_proposal_content_hash(
            proposal_id=p1, revision=1, org_id=org.id, variant="publish", actions=actions1
        )
        barrier1 = asyncio.Barrier(2)

        async def _tap_same():
            await asyncio.wait_for(barrier1.wait(), timeout=WAIT_TIMEOUT)
            return await execute_approved_proposal(
                session_maker=maker,
                caller=pres,
                proposal_id=p1,
                revision=1,
                org_id=org.id,
                variant="publish",
                expected_content_hash=chash1,
                raw_actions=actions1,
            )

        res1 = await asyncio.gather(_tap_same(), _tap_same())
        replays = [r.idempotent_replay for r in res1]
        assert sorted(replays) == [False, True]
        assert res1[0].execution_result.activity_id == res1[1].execution_result.activity_id

        async with maker() as s:
            acts = (
                await s.exec(select(Activity).where(Activity.title == "Double Tap Workshop"))
            ).all()
            receipts = (
                await s.exec(select(AIApprovalReceipt).where(AIApprovalReceipt.proposal_id == p1))
            ).all()
            assert len(acts) == 1
            assert len(receipts) == 1

        # --- Case 2: Concurrent conflicting variants ("publish" vs "draft") on SAME revision ---
        p2 = uuid.uuid4()
        actions2 = [
            {
                "type": "create_activity_bundle",
                "title": "Variant Race Workshop",
                "activity_type": "WORKSHOP",
                "create_group": False,
                "sessions": [
                    {
                        "session_date": s_start.date().isoformat(),
                        "start_time": s_start.isoformat(),
                        "end_time": s_end.isoformat(),
                        "location": "Room 102",
                    }
                ],
            }
        ]
        chash_pub = compute_proposal_content_hash(
            proposal_id=p2, revision=1, org_id=org.id, variant="publish", actions=actions2
        )
        chash_draft = compute_proposal_content_hash(
            proposal_id=p2, revision=1, org_id=org.id, variant="draft", actions=actions2
        )
        barrier2 = asyncio.Barrier(2)

        async def _tap_variant(var: str, ch: str):
            await asyncio.wait_for(barrier2.wait(), timeout=WAIT_TIMEOUT)
            return await execute_approved_proposal(
                session_maker=maker,
                caller=pres,
                proposal_id=p2,
                revision=1,
                org_id=org.id,
                variant=var,  # type: ignore[arg-type]
                expected_content_hash=ch,
                raw_actions=actions2,
            )

        res2 = await asyncio.gather(
            _tap_variant("publish", chash_pub),
            _tap_variant("draft", chash_draft),
            return_exceptions=True,
        )
        wins = [r for r in res2 if not isinstance(r, BaseException)]
        errs = [r for r in res2 if isinstance(r, ProposalExecutionError)]
        assert len(wins) == 1 and len(errs) == 1, f"Unexpected race outcomes: {res2!r}"
        assert errs[0].status_code == 409
        assert errs[0].code == "proposal_already_decided"

        async with maker() as s:
            acts2 = (
                await s.exec(select(Activity).where(Activity.title == "Variant Race Workshop"))
            ).all()
            assert len(acts2) == 1
    finally:
        await engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()


async def test_sweep_poison_starvation_resistance_and_executor_edge_cases(
    client, db_session, v2_env
):
    """Verify receipt sweep paginates past >batch_size 404 poison rows and executor guards edge cases."""
    _, fake_ai, ai_client = v2_env
    org = Organization(name="Hardening Org", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_student(db_session, name="Pres Hard")
    vol, vol_stu = await _mk_student(db_session, name="Vol Hard", university_id="STU-HARD-1")
    outsider, _ = await _mk_student(db_session, name="Outsider")
    assert pres_stu.id and vol_stu.id
    db_session.add(
        OrganizationRole(
            student_id=pres_stu.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    now = datetime.now(timezone.utc)
    s_start = now + timedelta(days=4)
    s_end = s_start + timedelta(hours=2)
    act = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Edge Case Workshop",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
        start_date=s_start,
        end_date=s_end,
    )
    db_session.add(act)
    await db_session.flush()
    assert act.id
    sess = ActivitySession(
        activity_id=act.id,
        session_number=1,
        session_date=s_start.date(),
        start_time=s_start,
        end_time=s_end,
        location="Hall C",
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(sess)
    await db_session.flush()
    assert sess.id
    win = AttendanceWindow(
        session_id=sess.id,
        window_number=1,
        qr_token="qr-edge-1",
        opens_at=s_start,
        closes_at=s_start + timedelta(minutes=30),
        is_active=True,
        attendance_mode=AttendanceMode.VOLUNTEER,
    )
    db_session.add(win)
    await db_session.flush()
    assert win.id

    headers = {"Authorization": f"Bearer {create_access_token({'sub': pres.id})}"}
    dm_id = (
        await client.post("/api/messaging/assistant/personal-dm", headers=headers)
    ).json()["conversation_id"]

    # 1. Pure attendance/volunteer proposal succeeds even if activity description changed since draft!
    p_vol = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_vol,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(act.id): "act-oldstale00000000"},
        actions=[
            {
                "type": "assign_session_volunteers",
                "activity_id": act.id,
                "session_id": sess.id,
                "student_ids": [vol_stu.id],
            },
            {
                "type": "extend_attendance_window",
                "activity_id": act.id,
                "window_id": win.id,
                "additional_minutes": 15,
            },
        ],
    )
    r_vol = await client.post(
        f"/api/messaging/assistant/proposals/{p_vol}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_vol.status_code == 200, r_vol.text
    assert r_vol.json()["status"] == "executed"

    # 2. Moving session to a different date while an attendance window exists on it fails cleanly (422)
    await db_session.refresh(act)
    ver_now = compute_activity_version(act, [sess])
    p_move_sess = str(uuid.uuid4())
    moved_start = s_start + timedelta(days=2)
    fake_ai.seed_proposal(
        proposal_id=p_move_sess,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(act.id): ver_now},
        actions=[
            {
                "type": "update_session",
                "activity_id": act.id,
                "session_id": sess.id,
                "expected_version": ver_now,
                "session": {
                    "session_date": moved_start.date().isoformat(),
                    "start_time": moved_start.isoformat(),
                    "end_time": (moved_start + timedelta(hours=2)).isoformat(),
                    "location": "Hall D",
                },
            }
        ],
    )
    r_move = await client.post(
        f"/api/messaging/assistant/proposals/{p_move_sess}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_move.status_code == 422
    assert r_move.json()["error"] == "validation_failed"

    # 3. Unauthorized caller + nonexistent org_id + bad hash -> 403 permission_denied (no FK 500 or receipt!)
    from app.core import database as core_database

    bad_pid = uuid.uuid4()
    with pytest.raises(ProposalExecutionError) as exc_info:
        await execute_approved_proposal(
            session_maker=core_database.async_session_maker,
            caller=outsider,
            proposal_id=bad_pid,
            revision=1,
            org_id=999999,
            variant="draft",
            expected_content_hash="0" * 64,
            raw_actions=[
                {
                    "type": "create_activity_bundle",
                    "title": "Blocked",
                    "activity_type": "WORKSHOP",
                    "sessions": [],
                }
            ],
        )
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "permission_denied"
    assert (
        await db_session.exec(
            select(AIApprovalReceipt).where(AIApprovalReceipt.proposal_id == bad_pid)
        )
    ).first() is None

    # 4. Head-of-line starvation resistance: 25 older 404 poison receipts + 1 valid newer receipt
    base_time = now - timedelta(minutes=30)
    for i in range(25):
        poison_pid = uuid.uuid4()
        db_session.add(
            AIApprovalReceipt(
                proposal_id=poison_pid,
                revision=1,
                user_id=pres.id,
                org_id=org.id,
                decision="approve",
                variant="execute",
                content_hash="a" * 64,
                idempotency_key=f"{poison_pid}:1:execute",
                execution_status="succeeded",
                execution_result={
                    "summary": "Poison",
                    "activity_id": act.id,
                    "activity_status": "PUBLISHED",
                    "created_session_ids": [],
                    "created_window_ids": [],
                    "assigned_volunteer_student_ids": [],
                    "group_conversation_id": None,
                },
                ai_synced_at=None,
                decided_at=base_time + timedelta(seconds=i),
            )
        )

    valid_pid = uuid.uuid4()
    fake_ai.seed_proposal(
        proposal_id=str(valid_pid),
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        status="executing",
        actions=[
            {
                "type": "assign_session_volunteers",
                "activity_id": act.id,
                "session_id": sess.id,
                "student_ids": [vol_stu.id],
            }
        ],
    )
    db_session.add(
        AIApprovalReceipt(
            proposal_id=valid_pid,
            revision=1,
            user_id=pres.id,
            org_id=org.id,
            decision="approve",
            variant="execute",
            content_hash="b" * 64,
            idempotency_key=f"{valid_pid}:1:execute",
            execution_status="succeeded",
            execution_result={
                "summary": "Synced past poison",
                "activity_id": act.id,
                "activity_status": "PUBLISHED",
                "created_session_ids": [],
                "created_window_ids": [],
                "assigned_volunteer_student_ids": [vol_stu.id],
                "group_conversation_id": None,
            },
            ai_synced_at=None,
            decided_at=base_time + timedelta(minutes=5),
        )
    )
    await db_session.flush()

    sweep_res = await sweep_unsynced_proposal_receipts(
        ai_client=ai_client, batch_size=20, min_age_seconds=15
    )
    assert sweep_res["skipped_not_found"] >= 25
    assert sweep_res["synced"] == 1
    assert fake_ai.proposals[str(valid_pid)]["status"] == "executed"


async def test_proposal_hydrated_entities_passthrough_overlay_fallback_and_strict_schema(
    client, db_session, v2_env
):
    _, fake_ai, _ = v2_env
    org = Organization(name="CESS", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_student(db_session, name="Chandra")
    _, stu_a = await _mk_student(
        db_session, name="Rahim Ahmed", university_id="STU-2023-0012"
    )
    _, stu_b = await _mk_student(
        db_session, name="Sara Khan", university_id="STU-2023-0041"
    )
    assert pres_stu.id and stu_a.id and stu_b.id
    db_session.add(
        OrganizationRole(
            student_id=pres_stu.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )

    now = datetime.now(timezone.utc)
    s_start = now + timedelta(days=2)
    s_end = s_start + timedelta(hours=3)
    act = Activity(
        title="Code Sprint 2026",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.PUBLISHED,
        org_id=org.id,
        created_by=pres.id,
        start_date=s_start,
        end_date=s_end,
    )
    db_session.add(act)
    await db_session.flush()
    assert act.id
    sess = ActivitySession(
        activity_id=act.id,
        session_number=1,
        session_date=s_start.date(),
        start_time=s_start,
        end_time=s_end,
        location="Engineering Hall B201",
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(sess)
    await db_session.flush()
    assert sess.id

    headers = {"Authorization": f"Bearer {create_access_token({'sub': pres.id})}"}
    dm_id = (
        await client.post("/api/messaging/assistant/personal-dm", headers=headers)
    ).json()["conversation_id"]

    hydrated_payload = {
        "activities": [{"id": act.id, "title": "Code Sprint 2026", "status": "PUBLISHED"}],
        "sessions": [
            {
                "id": sess.id,
                "activity_id": act.id,
                "session_number": 1,
                "session_date": s_start.date().isoformat(),
                "start_time": s_start.isoformat().replace("+00:00", "Z"),
                "end_time": s_end.isoformat().replace("+00:00", "Z"),
                "location": "Engineering Hall B201",
            }
        ],
        "students": [
            {
                "student_id": stu_a.id,
                "university_id": "STU-2023-0012",
                "name": "Rahim Ahmed",
                "department": "CST",
                "year": 3,
            },
            {
                "student_id": stu_b.id,
                "university_id": "STU-2023-0041",
                "name": "Sara Khan",
                "department": "AI",
                "year": 3,
            },
        ],
    }

    # 1. GET + POST decision proxy hydrated_entities verbatim on bundled window + volunteer assign
    p_vol = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_vol,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        hydrated_entities=hydrated_payload,
        actions=[
            {
                "type": "create_attendance_window",
                "activity_id": act.id,
                "session_id": sess.id,
                "attendance_mode": "VOLUNTEER",
                "is_live": False,
                "opens_at": s_start.isoformat(),
                "closes_at": (s_start + timedelta(minutes=30)).isoformat(),
            },
            {
                "type": "assign_session_volunteers",
                "activity_id": act.id,
                "session_id": sess.id,
                "student_ids": [stu_a.id, stu_b.id],
            },
        ],
    )

    r_get = await client.get(f"/api/messaging/assistant/proposals/{p_vol}", headers=headers)
    assert r_get.status_code == 200, r_get.text
    get_body = r_get.json()
    assert get_body["org_name"] == "CESS"
    expected_hydrated = {
        **hydrated_payload,
        "activities": [{**a, "facts_version": None} for a in hydrated_payload["activities"]],
        "groups": [],
        "escalations": [],
        "knowledge_items": [],
        "org_members": [],
        "presets": [],
        "scheduled_actions": [],
    }
    assert get_body["hydrated_entities"] == expected_hydrated

    r_dec = await client.post(
        f"/api/messaging/assistant/proposals/{p_vol}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_dec.status_code == 200, r_dec.text
    dec_body = r_dec.json()
    assert dec_body["status"] == "executed"
    assert dec_body["hydrated_entities"] == expected_hydrated

    # 2. Step-3 finalize blip returns empty default hydrated_entities on fallback, and subsequent
    #    GET receipt overlay preserves AI Engine's hydrated_entities verbatim!
    hydrated_remove = {
        "activities": hydrated_payload["activities"],
        "sessions": hydrated_payload["sessions"],
        "students": [hydrated_payload["students"][0]],
    }
    p_rem = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_rem,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        hydrated_entities=hydrated_remove,
        actions=[
            {
                "type": "remove_session_volunteer",
                "activity_id": act.id,
                "session_id": sess.id,
                "student_id": stu_a.id,
            }
        ],
    )
    fake_ai.fail_finalize_status = 503
    try:
        r_blip = await client.post(
            f"/api/messaging/assistant/proposals/{p_rem}/decisions",
            json={"revision": 1, "decision": "approve", "variant": "execute"},
            headers=headers,
        )
        assert r_blip.status_code == 200, r_blip.text
        assert r_blip.json()["status"] == "executed"
        assert r_blip.json()["hydrated_entities"] == {
            "activities": [],
            "sessions": [],
            "students": [],
            "groups": [],
            "escalations": [],
            "knowledge_items": [],
            "org_members": [],
            "presets": [],
            "scheduled_actions": [],
        }
    finally:
        fake_ai.fail_finalize_status = None

    r_overlay = await client.get(f"/api/messaging/assistant/proposals/{p_rem}", headers=headers)
    assert r_overlay.status_code == 200, r_overlay.text
    assert r_overlay.json()["status"] == "executed"
    assert r_overlay.json()["hydrated_entities"] == {
        **hydrated_remove,
        "activities": [{**a, "facts_version": None} for a in hydrated_remove["activities"]],
        "groups": [],
        "escalations": [],
        "knowledge_items": [],
        "org_members": [],
        "presets": [],
        "scheduled_actions": [],
    }

    # 3. Strict extra="forbid" fails closed (503) on GET if AI Engine emits unknown keys in
    #    hydrated_entities, while POST /decisions falls back cleanly to the committed receipt
    #    (never returning 500 after Core has already committed!) and preserves domain errors.
    p_bad = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_bad,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        hydrated_entities={"activities": [], "sessions": [], "students": [], "rogue": 1},
        actions=[
            {
                "type": "assign_session_volunteers",
                "activity_id": act.id,
                "session_id": sess.id,
                "student_ids": [stu_a.id],
            }
        ],
    )
    r_bad = await client.get(f"/api/messaging/assistant/proposals/{p_bad}", headers=headers)
    assert r_bad.status_code == 503
    assert r_bad.json()["error"] == "assistant_unavailable"

    r_bad_dec = await client.post(
        f"/api/messaging/assistant/proposals/{p_bad}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_bad_dec.status_code == 200, r_bad_dec.text
    assert r_bad_dec.json()["status"] == "executed"
    assert r_bad_dec.json()["hydrated_entities"] == {
        "activities": [],
        "sessions": [],
        "students": [],
        "groups": [],
        "escalations": [],
        "knowledge_items": [],
        "org_members": [],
        "presets": [],
        "scheduled_actions": [],
    }

    p_bad_fail = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_bad_fail,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(act.id): "act-0000000000000000"},
        hydrated_entities={"activities": [], "sessions": [], "students": [], "rogue": 1},
        actions=[
            {
                "type": "update_activity",
                "activity_id": act.id,
                "expected_version": "act-0000000000000000",
                "patch": {"title": "Stale Title"},
            }
        ],
    )
    r_bad_fail = await client.post(
        f"/api/messaging/assistant/proposals/{p_bad_fail}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_bad_fail.status_code == 409, r_bad_fail.text
    fail_body = r_bad_fail.json()
    assert fail_body["error"] == "stale_activity"
    assert fail_body["current_proposal"]["status"] == "failed"
    assert fail_body["current_proposal"]["hydrated_entities"] == {
        "activities": [],
        "sessions": [],
        "students": [],
        "groups": [],
        "escalations": [],
        "knowledge_items": [],
        "org_members": [],
        "presets": [],
        "scheduled_actions": [],
    }
