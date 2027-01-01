"""Phase A1 tests: action-schema catalog, cross-repo C7/schema parity, draft PATCH, and revocation overlay."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import sys
from typing import Any, Optional
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import httpx
from pydantic import SecretStr, TypeAdapter
import pytest
import pytest_asyncio
from sqlmodel.ext.asyncio.session import AsyncSession

from app.ai.client import AIEngineClient
from app.ai.keyring import serialize_public_key_spki_pem
from app.ai.runtime import get_optional_ai_client, init_ai_runtime, reset_ai_runtime
from app.core.config import settings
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
    ActivityEntryMode,
    ActivityStatus,
    ActivityType,
    Department,
    OrgRole,
    SessionStatus,
)
from app.models.organization import Organization
from app.models.organization_power_grant import OrganizationPowerGrant
from app.models.organization_role import OrganizationRole
from app.schemas.ai_tools_v2 import (
    ProposalDetailOut,
    V2Action,
    compute_activity_facts_version,
    compute_activity_version,
    compute_proposal_content_hash,
    serialize_v2_action,
)
from app.services.action_schema_catalog import (
    ACTION_SCHEMA_VERSION,
    ACTION_UI_HINTS,
    VALID_FIELD_EDITORS,
    get_action_schema_payload,
    get_v2_action_models_by_type,
    resolve_pydantic_field_path,
)
from app.services.permission_service import (
    POWER_ACTIVITY_CREATE,
    POWER_ACTIVITY_EDIT,
    POWER_ACTIVITY_PUBLISH,
    POWER_ACTIVITY_READ_INTERNAL,
    POWER_GROUP_NOTICE_SEND,
)
from tests.test_ai.test_v3_m2_command_center import (
    V3M2FakeAIEngine,
    V3M2FakeMessagingEngine,
    _seed_org_group,
    _seed_user_student,
    _user_headers,
)


def _load_ai_engine_v2_models() -> Any:
    """Import sibling `campusly-ai-engine` v2_models for lockstep cross-repo parity checks."""
    engine_src = Path(__file__).resolve().parents[3] / "campusly-ai-engine" / "src"
    if not engine_src.is_dir():
        pytest.skip(f"Sibling repo not found at {engine_src}")
    v2_path = engine_src / "campusly_ai" / "core" / "v2_models.py"
    spec = importlib.util.spec_from_file_location("_cross_repo_engine_v2_models", v2_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class DraftPatchFakeAIEngine(V3M2FakeAIEngine):
    """Extends V3M2FakeAIEngine with revision history, `?revision=` GET, and `PATCH /draft`."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.revisions: dict[str, dict[int, dict[str, Any]]] = {}
        self.patch_calls: list[dict[str, Any]] = []
        self.get_calls: list[tuple[str, Optional[int]]] = []
        self.next_patch_conflict_code: Optional[str] = None

    def seed_proposal(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        edit_meta = kwargs.pop("edit_meta", None)
        rec = super().seed_proposal(*args, **kwargs)
        rev = rec["revision"]
        rec["edit_meta"] = edit_meta or {
            "edit_source": "ai",
            "ai_baseline_revision": rev,
            "user_edited_paths": [],
        }
        self.revisions.setdefault(rec["proposal_id"], {})[rev] = deepcopy(rec)
        return rec

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        parts = [p for p in path.split("/") if p]

        # GET /v1/proposals/{id}[?revision=N]
        if method == "GET" and len(parts) == 3 and parts[0] == "v1" and parts[1] == "proposals":
            claims = self._verify(request, "proposals:read")
            pid = parts[2]
            rev_param = request.url.params.get("revision")
            rev_num = int(rev_param) if rev_param is not None else None
            self.get_calls.append((pid, rev_num))
            rec = self.proposals.get(pid)
            if rec is None or rec["owner_user_id"] != claims.get("actor_id"):
                return httpx.Response(404, json={"error": "proposal_not_found"})
            if rev_num is not None:
                rev_rec = self.revisions.get(pid, {}).get(rev_num)
                if rev_rec is None:
                    return httpx.Response(404, json={"error": "proposal_not_found"})
                return httpx.Response(200, json=self._public_proposal(rev_rec))
            return httpx.Response(200, json=self._public_proposal(rec))

        # PATCH /v1/proposals/{id}/draft
        if (
            method == "PATCH"
            and len(parts) == 4
            and parts[0] == "v1"
            and parts[1] == "proposals"
            and parts[3] == "draft"
        ):
            claims = self._verify(request, "proposals:write")
            pid = parts[2]
            body = json.loads(request.content.decode("utf-8"))
            self.patch_calls.append({"proposal_id": pid, "actor_id": claims.get("actor_id"), "body": body})

            if self.next_patch_conflict_code is not None:
                code = self.next_patch_conflict_code
                self.next_patch_conflict_code = None
                return httpx.Response(409, json={"error": code, "message": code})

            rec = self.proposals.get(pid)
            if rec is None or rec["owner_user_id"] != claims.get("actor_id"):
                return httpx.Response(404, json={"error": "proposal_not_found"})
            if rec.get("origin", "self") != "self":
                return httpx.Response(
                    403,
                    json={
                        "error": "member_request_read_only",
                        "message": "Member approval requests cannot be directly edited",
                    },
                )
            if rec["revision"] != body["expected_revision"]:
                return httpx.Response(
                    409,
                    json={"error": "proposal_superseded", "message": "Stale revision"},
                )

            next_rev = rec["revision"] + 1
            prev_meta = rec.get("edit_meta") or {
                "edit_source": "ai",
                "ai_baseline_revision": rec["revision"],
                "user_edited_paths": [],
            }
            baseline_rev = int(prev_meta["ai_baseline_revision"])
            edited_paths = (
                []
                if body.get("reset_to_ai_baseline")
                else ["actions[0].max_participants"]
            )
            updated = deepcopy(rec)
            updated["revision"] = next_rev
            updated["actions"] = deepcopy(body["actions"])
            updated["allowed_variants"] = list(body["allowed_variants"])
            updated["preferred_variant"] = body["preferred_variant"]
            updated["publish_blockers"] = list(body.get("publish_blockers") or [])
            updated["warnings"] = list(body.get("warnings") or [])
            updated["expected_versions"] = dict(body.get("expected_versions") or {})
            updated["hydrated_entities"] = dict(body.get("hydrated_entities") or {})
            updated["edit_meta"] = {
                "edit_source": "user_patch",
                "ai_baseline_revision": baseline_rev,
                "user_edited_paths": edited_paths,
            }
            updated["updated_at"] = datetime.now(timezone.utc).isoformat()
            self.proposals[pid] = updated
            self.revisions.setdefault(pid, {})[next_rev] = deepcopy(updated)
            return httpx.Response(200, json=self._public_proposal(updated))

        return super().handle(request)


@pytest_asyncio.fixture
async def draft_patch_env(monkeypatch: pytest.MonkeyPatch):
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
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KID", "msg-a1-k1")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KEY_FILE", None)
    monkeypatch.setattr(
        settings,
        "MESSAGING_SIGNING_KEY_PEM",
        SecretStr(serialize_private_key_pkcs8_pem(msg_priv).decode("utf-8")),
    )
    monkeypatch.setattr(settings, "AI_ENGINE_ENABLED", True)
    monkeypatch.setattr(settings, "AI_SCHEDULER_SLICE1_ENABLED", True)
    monkeypatch.setattr(settings, "AI_ENGINE_HTTP_URL", "http://ai-engine.test")
    monkeypatch.setattr(settings, "AI_CORE_JWT_ISSUER", "campusly-core")
    monkeypatch.setattr(settings, "AI_CORE_SIGNING_KID", "core-a1-k1")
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

    fake_engine = V3M2FakeMessagingEngine(
        public_key=msg_priv.public_key(),
        kid="msg-a1-k1",
        app_id="campusly",
        issuer="campusly-core-test",
    )
    fake_ai = DraftPatchFakeAIEngine(
        public_key=core_priv.public_key(),
        kid="core-a1-k1",
        issuer="campusly-core",
    )

    msg_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_engine.handle))
    ai_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_ai.handle))
    engine_client = MessagingEngineClient(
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

    app.dependency_overrides[get_engine_client] = lambda: engine_client
    app.dependency_overrides[get_optional_ai_client] = lambda: ai_client

    try:
        yield {
            "engine": fake_engine,
            "ai": fake_ai,
            "ai_client": ai_client,
        }
    finally:
        app.dependency_overrides.pop(get_engine_client, None)
        app.dependency_overrides.pop(get_optional_ai_client, None)
        await engine_client.aclose()
        await ai_client.aclose()
        reset_ai_runtime()
        reset_messaging_runtime()


# ------------------------------------------------------------------
# 1. Cross-Repo Schema, UI-Hints Path, and C7 Hash Parity Tests
# ------------------------------------------------------------------


def test_cross_repo_v2_action_schema_ui_hints_and_c7_hash_parity() -> None:
    """Verify 31-action parity, ui_hints paths, and C7 / update_activity.patch hash parity."""
    cams_models = get_v2_action_models_by_type()
    assert len(cams_models) == 31

    # (a) Cross-repo 31 V2Action discriminator & model parity
    engine_v2 = _load_ai_engine_v2_models()
    engine_schema = TypeAdapter(engine_v2.V2Action).json_schema(mode="validation")
    engine_types = set((engine_schema.get("discriminator") or {}).get("mapping", {}).keys())
    assert engine_types == set(cams_models.keys())

    # (b) Action schema catalog & every ui_hints path resolves on its Pydantic model
    catalog = get_action_schema_payload()
    assert catalog["schema_version"] == ACTION_SCHEMA_VERSION
    assert set(catalog["actions"].keys()) == set(cams_models.keys())
    assert set(ACTION_UI_HINTS.keys()) == set(cams_models.keys())

    for action_type, model_cls in cams_models.items():
        entry = catalog["actions"][action_type]
        assert entry["type"] == action_type
        assert isinstance(entry["schema"], dict)
        hints = entry["ui_hints"]
        tab_ids = {t["id"] for t in hints["tabs"]}
        assert tab_ids, f"{action_type} must define at least one tab"
        assert hints["fields"], f"{action_type} must define at least one field"

        for field_spec in hints["fields"]:
            assert field_spec["editor"] in VALID_FIELD_EDITORS, (
                f"{action_type}.{field_spec['path']} invalid editor {field_spec['editor']!r}"
            )
            assert field_spec["tab"] in tab_ids, (
                f"{action_type}.{field_spec['path']} unknown tab {field_spec['tab']!r}"
            )
            assert resolve_pydantic_field_path(model_cls, field_spec["path"]), (
                f"ui_hints path {field_spec['path']!r} not found on {model_cls.__name__}"
            )
            for paired_key in ("paired_waitlist_toggle_path", "paired_waitlist_max_path"):
                paired_path = field_spec.get(paired_key)
                if paired_path is not None:
                    assert resolve_pydantic_field_path(model_cls, paired_path), (
                        f"{paired_key}={paired_path!r} not found on {model_cls.__name__}"
                    )
            vis = field_spec.get("visible_when")
            if isinstance(vis, dict) and isinstance(vis.get("path"), str):
                assert resolve_pydantic_field_path(model_cls, vis["path"]), (
                    f"visible_when.path={vis['path']!r} not found on {model_cls.__name__}"
                )

    # Verify trigger.type uses "at_time" (not "at_datetime") and stale_policy uses real StalePolicyLiteral values
    sched_fields = {f["path"]: f for f in catalog["actions"]["schedule_action"]["ui_hints"]["fields"]}
    assert sched_fields["trigger.run_at"]["visible_when"] == {"path": "trigger.type", "equals": "at_time"}
    assert sched_fields["stale_policy"]["presets"] == ["pause_on_change", "auto_shift_only"]
    resched_fields = {f["path"]: f for f in catalog["actions"]["reschedule_scheduled_action"]["ui_hints"]["fields"]}
    assert resched_fields["trigger.run_at"]["visible_when"] == {"path": "trigger.type", "equals": "at_time"}
    resume_fields = {f["path"]: f for f in catalog["actions"]["resume_scheduled_action"]["ui_hints"]["fields"]}
    assert resume_fields["trigger.run_at"]["visible_when"] == {"path": "trigger.type", "equals": "at_time"}
    assert "trigger.anchor" in resume_fields
    # Verify required entity fields are present in ui_hints
    conflict_paths = {f["path"] for f in catalog["actions"]["resolve_group_conflict"]["ui_hints"]["fields"]}
    assert {"group_id", "conflict_id", "winning_item_id"} <= conflict_paths
    for org_action in ("add_org_member", "update_org_member_powers", "update_org_member_title", "add_org_group_leader"):
        org_paths = {f["path"] for f in catalog["actions"][org_action]["ui_hints"]["fields"]}
        assert "student_id" in org_paths
    assert "session_id" in {f["path"] for f in catalog["actions"]["update_session"]["ui_hints"]["fields"]}

    # (c) Canonical serialization + C7 content_hash parity across CAMS and AI Engine
    sample_bundles: list[list[dict[str, Any]]] = [
        # update_activity with sparse patch (exclude_unset=True!) + explicit null clear
        [
            {
                "type": "update_activity",
                "activity_id": 101,
                "expected_version": "act-deadbeef12345678",
                "patch": {"max_participants": 50, "category": None},
            }
        ],
        # create_activity_bundle with related_roles & post_publish_notice
        [
            {
                "type": "create_activity_bundle",
                "title": "Singing Contest",
                "activity_type": "COMPETITION",
                "max_participants": 60,
                "has_waitlist": True,
                "waitlist_max": 20,
                "sessions": [
                    {
                        "session_date": "2027-01-20",
                        "start_time": "2027-01-20T10:00:00Z",
                        "end_time": "2027-01-20T12:00:00Z",
                        "location": "Auditorium",
                    }
                ],
                "role_label": "Singers",
                "related_roles": [
                    {
                        "role_label": "Audience",
                        "max_participants": 80,
                        "has_waitlist": True,
                        "waitlist_max": 15,
                    }
                ],
                "post_publish_notice": {
                    "conversation_ids": [str(uuid.uuid4())],
                    "text": "Registration open!",
                },
            }
        ],
        # schedule_action wrapping relative_to_event trigger + update_activity sparse patch
        [
            {
                "type": "schedule_action",
                "step_ref": "step_1",
                "title": "Adjust seats before start",
                "trigger": {
                    "type": "relative_to_event",
                    "activity_id": 101,
                    "anchor": "activity_start",
                    "offset_minutes": -60,
                    "expected_resolved_run_at": "2027-01-20T09:00:00Z",
                },
                "action": {
                    "type": "update_activity",
                    "activity_id": 101,
                    "expected_version": "act-deadbeef12345678",
                    "patch": {"max_participants": 75},
                },
            }
        ],
        # update_group_knowledge sparse exclude_unset
        [
            {
                "type": "update_group_knowledge",
                "group_id": str(uuid.uuid4()),
                "item_id": 42,
                "statement": "Bring student ID",
            }
        ],
    ]

    cams_adapter = TypeAdapter(V2Action)
    pid = str(uuid.uuid4())
    for raw_actions in sample_bundles:
        cams_serialized = [
            serialize_v2_action(cams_adapter.validate_python(a)) for a in raw_actions
        ]
        _, engine_serialized = engine_v2.canonicalize_v2_actions(raw_actions)
        assert cams_serialized == engine_serialized

        # Verify update_activity.patch preserved exclude_unset (did NOT expand unset fields)
        if raw_actions[0]["type"] == "update_activity":
            assert set(cams_serialized[0]["patch"].keys()) == {"max_participants", "category"}

        cams_hash = compute_proposal_content_hash(
            proposal_id=pid, revision=2, org_id=9, variant="execute", actions=cams_serialized
        )
        engine_hash = engine_v2.compute_proposal_content_hash(
            proposal_id=pid, revision=2, org_id=9, variant="execute", actions=engine_serialized
        )
        assert cams_hash == engine_hash

    # Lockstep ProposalDetailOut accepts edit_meta in both repos
    now_iso = datetime.now(timezone.utc).isoformat()
    detail_payload = {
        "proposal_id": pid,
        "conversation_id": str(uuid.uuid4()),
        "org_id": 9,
        "org_name": "Music Club",
        "revision": 2,
        "status": "pending_approval",
        "kind": "update_activity",
        "title": "Update",
        "summary": "Update",
        "allowed_variants": ["execute"],
        "preferred_variant": "execute",
        "expires_at": now_iso,
        "created_at": now_iso,
        "updated_at": now_iso,
        "actions": [],
        "edit_meta": {
            "edit_source": "user_patch",
            "ai_baseline_revision": 1,
            "user_edited_paths": ["actions[0].patch.max_participants"],
        },
    }
    cams_detail = ProposalDetailOut.model_validate(detail_payload)
    engine_detail = engine_v2.ProposalDetailOut.model_validate(detail_payload)
    assert cams_detail.edit_meta is not None
    assert engine_detail.edit_meta is not None
    assert cams_detail.edit_meta.model_dump() == engine_detail.edit_meta.model_dump()


# ------------------------------------------------------------------
# 2. Action-Schema Endpoint (ETag + Cache-Control + Auth)
# ------------------------------------------------------------------


async def test_action_schema_endpoint_etag_cache_control_and_auth(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    draft_patch_env: dict[str, Any],
) -> None:
    pres_user, pres_stu = await _seed_user_student(
        db_session,
        prefix="pres-schema",
        name="Asha",
    )
    plain_user, _ = await _seed_user_student(
        db_session,
        prefix="plain-schema",
        name="Bob",
    )
    assert pres_stu is not None
    org = Organization(name="Music Club", description="Music", created_by=pres_user.id)
    db_session.add(org)
    await db_session.flush()
    db_session.add(
        OrganizationRole(
            org_id=org.id,
            student_id=pres_stu.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    await db_session.flush()

    # Plain student without personal_assistant.use -> 403 + Cache-Control: no-store
    r_denied = await client.get(
        "/api/messaging/assistant/action-schema",
        headers=_user_headers(plain_user),
    )
    assert r_denied.status_code == 403
    assert r_denied.headers.get("cache-control") == "no-store"

    # Organizer -> 200 + ETag + Cache-Control: private, max-age=3600
    r_ok = await client.get(
        "/api/messaging/assistant/action-schema",
        headers=_user_headers(pres_user),
    )
    assert r_ok.status_code == 200
    assert r_ok.headers.get("cache-control") == "private, max-age=3600"
    etag = r_ok.headers.get("etag")
    assert etag and etag.startswith('"')
    body = r_ok.json()
    assert body["schema_version"] == ACTION_SCHEMA_VERSION
    assert len(body["actions"]) == 31
    assert "create_activity_bundle" in body["actions"]
    assert isinstance(body["defs"], dict)

    # Conditional If-None-Match -> 304 Not Modified
    r_304 = await client.get(
        "/api/messaging/assistant/action-schema",
        headers={**_user_headers(pres_user), "If-None-Match": etag},
    )
    assert r_304.status_code == 304
    assert r_304.headers.get("etag") == etag
    assert r_304.headers.get("cache-control") == "private, max-age=3600"


# ------------------------------------------------------------------
# 3. PATCH /api/messaging/assistant/proposals/{id}/draft + Revocation Overlay
# ------------------------------------------------------------------


async def test_patch_draft_full_lifecycle_reset_noop_type_lock_and_concurrency(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    draft_patch_env: dict[str, Any],
) -> None:
    fake_ai: DraftPatchFakeAIEngine = draft_patch_env["ai"]

    pres_user, pres_stu = await _seed_user_student(
        db_session,
        prefix="pres-patch",
        name="Asha",
    )
    assert pres_stu is not None
    org = Organization(name="Music Club", description="Music", created_by=pres_user.id)
    db_session.add(org)
    await db_session.flush()
    db_session.add(
        OrganizationRole(
            org_id=org.id,
            student_id=pres_stu.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    await db_session.flush()

    start_utc = datetime.now(timezone.utc) + timedelta(days=5)
    end_utc = start_utc + timedelta(hours=2)
    base_action = serialize_v2_action(
        TypeAdapter(V2Action).validate_python(
            {
                "type": "create_activity_bundle",
                "title": "Singing Contest",
                "activity_type": "COMPETITION",
                "max_participants": 60,
                "has_waitlist": True,
                "waitlist_max": 20,
                "sessions": [
                    {
                        "session_date": start_utc.date().isoformat(),
                        "start_time": start_utc.isoformat().replace("+00:00", "Z"),
                        "end_time": end_utc.isoformat().replace("+00:00", "Z"),
                        "location": "Auditorium",
                    }
                ],
                "role_label": "Singers",
                "related_roles": [
                    {
                        "role_label": "Audience",
                        "max_participants": 100,
                        "has_waitlist": True,
                        "waitlist_max": 25,
                    }
                ],
            }
        )
    )
    prop_id = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=prop_id,
        owner_user_id=pres_user.id,
        conversation_id=str(uuid.uuid4()),
        org_id=int(org.id),
        revision=1,
        actions=[base_action],
        allowed_variants=["publish", "draft"],
        preferred_variant="publish",
    )

    # 1. No-op short-circuit (identical actions & preferred_variant -> 200 without AI PATCH)
    r_noop = await client.patch(
        f"/api/messaging/assistant/proposals/{prop_id}/draft",
        headers=_user_headers(pres_user),
        json={
            "expected_revision": 1,
            "actions": [base_action],
            "preferred_variant": "publish",
        },
    )
    assert r_noop.status_code == 200
    assert r_noop.headers.get("cache-control") == "no-store"
    assert r_noop.json()["revision"] == 1
    assert len(fake_ai.patch_calls) == 0

    # Reset when already at baseline -> 200 no-op without baseline GET or AI PATCH
    r_reset_noop = await client.patch(
        f"/api/messaging/assistant/proposals/{prop_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 1, "reset_to_ai_baseline": True},
    )
    assert r_reset_noop.status_code == 200
    assert r_reset_noop.json()["revision"] == 1
    assert len(fake_ai.patch_calls) == 0

    # 2. Top-level action-type lock: create_activity_bundle -> publish_activity -> 422
    r_lock = await client.patch(
        f"/api/messaging/assistant/proposals/{prop_id}/draft",
        headers=_user_headers(pres_user),
        json={
            "expected_revision": 1,
            "actions": [
                {"type": "publish_activity", "activity_id": 999, "expected_version": "act-1"}
            ],
        },
    )
    assert r_lock.status_code == 422
    assert r_lock.json()["error"] == "action_type_change_unsupported"

    # 3. Pydantic raw-dict error maps cleanly to structured 422 errors[] with field_path
    bad_action = deepcopy(base_action)
    bad_action["max_participants"] = 0
    r_bad = await client.patch(
        f"/api/messaging/assistant/proposals/{prop_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 1, "actions": [bad_action]},
    )
    assert r_bad.status_code == 422
    bad_body = r_bad.json()
    assert bad_body["error"] == "validation_failed"
    assert isinstance(bad_body.get("errors"), list) and len(bad_body["errors"]) >= 1
    assert bad_body["errors"][0]["action_index"] == 0
    assert bad_body["errors"][0]["field_path"] == "actions[0].max_participants"

    # 3b. Request-envelope validation errors ALSO use standard error envelope (never FastAPI `detail`)
    r_env_both = await client.patch(
        f"/api/messaging/assistant/proposals/{prop_id}/draft",
        headers=_user_headers(pres_user),
        json={
            "expected_revision": 1,
            "actions": [base_action],
            "reset_to_ai_baseline": True,
        },
    )
    assert r_env_both.status_code == 422
    assert r_env_both.json()["error"] == "validation_failed"
    assert "detail" not in r_env_both.json()
    assert isinstance(r_env_both.json().get("errors"), list)

    r_env_bad_var = await client.patch(
        f"/api/messaging/assistant/proposals/{prop_id}/draft",
        headers=_user_headers(pres_user),
        json={
            "expected_revision": 1,
            "actions": [base_action],
            "preferred_variant": "bogus_variant",
        },
    )
    assert r_env_bad_var.status_code == 422
    assert r_env_bad_var.json()["error"] == "invalid_variant"
    assert "detail" not in r_env_bad_var.json()

    # 3c. Terminal proposal past expires_at returns 409 proposal_already_decided (not proposal_expired)
    done_prop_id = str(uuid.uuid4())
    done_rec = fake_ai.seed_proposal(
        proposal_id=done_prop_id,
        owner_user_id=pres_user.id,
        conversation_id=str(uuid.uuid4()),
        org_id=int(org.id),
        revision=1,
        actions=[base_action],
        allowed_variants=[],
        preferred_variant="publish",
        status="executed",
    )
    done_rec["expires_at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    r_done_past_ttl = await client.patch(
        f"/api/messaging/assistant/proposals/{done_prop_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 1, "actions": [base_action]},
    )
    assert r_done_past_ttl.status_code == 409
    assert r_done_past_ttl.json()["error"] == "proposal_already_decided"

    # 4. Real edit (60 -> 50 seats, switch to draft) -> appends r2 in AI Engine
    edited = deepcopy(base_action)
    edited["max_participants"] = 50
    r_edit = await client.patch(
        f"/api/messaging/assistant/proposals/{prop_id}/draft",
        headers=_user_headers(pres_user),
        json={
            "expected_revision": 1,
            "actions": [edited],
            "preferred_variant": "draft",
        },
    )
    assert r_edit.status_code == 200
    b2 = r_edit.json()
    assert b2["revision"] == 2
    assert b2["actions"][0]["max_participants"] == 50
    assert b2["preferred_variant"] == "draft"
    assert b2["edit_meta"] == {
        "edit_source": "user_patch",
        "ai_baseline_revision": 1,
        "user_edited_paths": ["actions[0].max_participants"],
    }
    assert len(fake_ai.patch_calls) == 1
    assert fake_ai.patch_calls[0]["actor_id"] == pres_user.id

    # 5. Stale expected_revision -> 409 proposal_stale_revision
    r_stale = await client.patch(
        f"/api/messaging/assistant/proposals/{prop_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 1, "actions": [edited]},
    )
    assert r_stale.status_code == 409
    assert r_stale.json()["error"] == "proposal_stale_revision"

    # 6. Concurrent AI Engine 409 proposal_superseded -> mapped to 409 proposal_stale_revision
    fake_ai.next_patch_conflict_code = "proposal_superseded"
    edited2 = deepcopy(edited)
    edited2["max_participants"] = 45
    r_race = await client.patch(
        f"/api/messaging/assistant/proposals/{prop_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 2, "actions": [edited2]},
    )
    assert r_race.status_code == 409
    assert r_race.json()["error"] == "proposal_stale_revision"

    # 7. Reset to AI baseline -> fetches ?revision=1 and appends r3 with baseline actions
    r_reset = await client.patch(
        f"/api/messaging/assistant/proposals/{prop_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 2, "reset_to_ai_baseline": True},
    )
    assert r_reset.status_code == 200
    b3 = r_reset.json()
    assert b3["revision"] == 3
    assert b3["actions"][0]["max_participants"] == 60
    assert b3["preferred_variant"] == "publish"
    assert b3["edit_meta"]["user_edited_paths"] == []
    assert (prop_id, 1) in fake_ai.get_calls

    # 8. Member request guard -> 403 member_request_read_only
    mreq_id = str(uuid.uuid4())
    mreq = fake_ai.seed_proposal(
        proposal_id=mreq_id,
        owner_user_id=pres_user.id,
        conversation_id=str(uuid.uuid4()),
        org_id=int(org.id),
        revision=1,
        actions=[base_action],
        allowed_variants=["publish", "draft"],
        preferred_variant="publish",
    )
    mreq["origin"] = "member_request"
    r_mreq = await client.patch(
        f"/api/messaging/assistant/proposals/{mreq_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 1, "actions": [edited]},
    )
    assert r_mreq.status_code == 403
    assert r_mreq.json()["error"] == "member_request_read_only"


async def test_patch_draft_relative_schedule_refresh_stale_activity_and_revocations(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    draft_patch_env: dict[str, Any],
) -> None:
    fake_ai: DraftPatchFakeAIEngine = draft_patch_env["ai"]
    fake_engine: V3M2FakeMessagingEngine = draft_patch_env["engine"]

    pres_user, pres_stu = await _seed_user_student(
        db_session,
        prefix="pres-sched-patch",
        name="Asha",
    )
    drafter_user, drafter_stu = await _seed_user_student(
        db_session,
        prefix="drafter-patch",
        name="Priya",
    )
    assert pres_stu is not None and drafter_stu is not None
    org = Organization(name="Music Club", description="Music", created_by=pres_user.id)
    db_session.add(org)
    await db_session.flush()
    db_session.add(
        OrganizationRole(
            org_id=org.id,
            student_id=pres_stu.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    drafter_role = OrganizationRole(
        org_id=org.id,
        student_id=drafter_stu.id,
        role=OrgRole.MEMBER,
        is_active=True,
    )
    db_session.add(drafter_role)
    await db_session.flush()
    for pwr in (POWER_ACTIVITY_CREATE, POWER_ACTIVITY_READ_INTERNAL):
        db_session.add(
            OrganizationPowerGrant(
                org_id=org.id,
                student_id=drafter_stu.id,
                power=pwr,
                granted_by=pres_user.id,
            )
        )

    # Seed an org group for launch notice testing
    grp = await _seed_org_group(
        db_session,
        org_id=int(org.id),
        creator_id=pres_user.id,
        name="Music Club Main",
        assistant_enabled=True,
    )
    grp_cid = str(grp.conversation_id)
    fake_engine.seed_conversation(
        grp_cid,
        members=[
            {"kind": "human", "sub": pres_user.id, "role": "manager"},
            {"kind": "human", "sub": drafter_user.id, "role": "manager"},
        ],
    )

    # Seed a DRAFT activity with one future session for relative schedule + stale_activity tests
    sess_start = (datetime.now(timezone.utc) + timedelta(days=6)).replace(microsecond=0)
    sess_end = sess_start + timedelta(hours=2)
    act = Activity(
        title="Spring Concert",
        description="Live showcase",
        type=ActivityType.GENERAL,
        org_id=org.id,
        created_by=pres_user.id,
        status=ActivityStatus.DRAFT,
        entry_mode=ActivityEntryMode.REGISTERED,
        max_participants=80,
        start_date=sess_start,
        end_date=sess_end,
        registration_open=datetime.now(timezone.utc) + timedelta(days=1),
        registration_close=datetime.now(timezone.utc) + timedelta(days=5),
    )
    db_session.add(act)
    await db_session.flush()
    sess = ActivitySession(
        activity_id=act.id,
        session_number=1,
        session_date=sess_start.date(),
        start_time=sess_start,
        end_time=sess_end,
        location="Hall A",
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(sess)
    await db_session.flush()
    live_ver = compute_activity_version(act, [sess])
    live_facts = compute_activity_facts_version(act, [sess])

    # 1. relative_to_event PATCH: editing offset_minutes re-derives expected_resolved_run_at!
    old_run = (sess_start - timedelta(minutes=120)).isoformat().replace("+00:00", "Z")
    sched_action_1 = serialize_v2_action(
        TypeAdapter(V2Action).validate_python(
            {
                "type": "schedule_action",
                "step_ref": "s1",
                "title": "Publish Concert",
                "trigger": {
                    "type": "relative_to_event",
                    "activity_id": int(act.id),
                    "anchor": "activity_start",
                    "offset_minutes": -120,
                    "expected_resolved_run_at": old_run,
                },
                "action": {
                    "type": "publish_activity",
                    "activity_id": int(act.id),
                    "expected_version": live_ver,
                },
            }
        )
    )
    sched_prop_id = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=sched_prop_id,
        owner_user_id=pres_user.id,
        conversation_id=str(uuid.uuid4()),
        org_id=int(org.id),
        revision=1,
        actions=[sched_action_1],
        allowed_variants=["execute"],
        preferred_variant="execute",
    )

    # Edit offset_minutes from -120 -> -60 WITHOUT updating expected_resolved_run_at; CAMS recomputes it!
    edited_sched = deepcopy(sched_action_1)
    edited_sched["trigger"]["offset_minutes"] = -60
    # Also test adding a second schedule_action step within the same schedule_action bundle
    second_step = {
        "type": "schedule_action",
        "step_ref": "s2",
        "title": "Post reminder notice",
        "trigger": {
            "type": "after_schedule",
            "depends_on_ref": "s1",
            "delay_minutes": 15,
        },
        "action": {
            "type": "post_group_notice",
            "conversation_ids": [grp_cid],
            "text": "Concert is now live!",
            "linked_activity_id": int(act.id),
            "expected_facts_version": live_facts,
        },
    }
    r_sched = await client.patch(
        f"/api/messaging/assistant/proposals/{sched_prop_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 1, "actions": [edited_sched, second_step]},
    )
    assert r_sched.status_code == 200, r_sched.text
    expected_recomputed = (sess_start - timedelta(minutes=60)).isoformat().replace("+00:00", "Z")
    assert r_sched.json()["actions"][0]["trigger"]["expected_resolved_run_at"] == expected_recomputed
    assert len(r_sched.json()["actions"]) == 2

    # 1b. Untouched relative_to_event trigger whose expected_resolved_run_at drifted STILL fails with stale_schedule_time!
    drifted_prop_id = str(uuid.uuid4())
    drifted_sched = deepcopy(sched_action_1)
    drifted_sched["trigger"]["expected_resolved_run_at"] = (
        sess_start - timedelta(minutes=240)
    ).isoformat().replace("+00:00", "Z")
    fake_ai.seed_proposal(
        proposal_id=drifted_prop_id,
        owner_user_id=pres_user.id,
        conversation_id=str(uuid.uuid4()),
        org_id=int(org.id),
        revision=1,
        actions=[drifted_sched],
        allowed_variants=["execute"],
        preferred_variant="execute",
    )
    edited_title_only = deepcopy(drifted_sched)
    edited_title_only["title"] = "Publish Concert Renamed"
    r_drift = await client.patch(
        f"/api/messaging/assistant/proposals/{drifted_prop_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 1, "actions": [edited_title_only]},
    )
    assert r_drift.status_code == 422
    assert r_drift.json()["errors"][0]["code"] == "stale_schedule_time"

    # 1b-ii. Reordering an unkeyed (no step_ref) untouched drifted trigger STILL fails with stale_schedule_time!
    unkeyed_a = deepcopy(drifted_sched)
    unkeyed_a["step_ref"] = None
    unkeyed_b = {
        "type": "schedule_action",
        "title": "Later notice",
        "trigger": {
            "type": "at_time",
            "run_at": (sess_start - timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        },
        "action": {
            "type": "post_group_notice",
            "conversation_ids": [grp_cid],
            "text": "Reminder!",
            "linked_activity_id": int(act.id),
            "expected_facts_version": live_facts,
        },
    }
    reorder_prop_id = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=reorder_prop_id,
        owner_user_id=pres_user.id,
        conversation_id=str(uuid.uuid4()),
        org_id=int(org.id),
        revision=1,
        actions=[unkeyed_a, unkeyed_b],
        allowed_variants=["execute"],
        preferred_variant="execute",
    )
    r_reordered_drift = await client.patch(
        f"/api/messaging/assistant/proposals/{reorder_prop_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 1, "actions": [unkeyed_b, unkeyed_a]},
    )
    assert r_reordered_drift.status_code == 422
    assert any(e["code"] == "stale_schedule_time" for e in r_reordered_drift.json()["errors"])

    # 1b-iii. Missing run_at on at_time trigger formats field_path as actions[0].trigger.run_at (no at_time leak)
    bad_at_time = deepcopy(unkeyed_b)
    bad_at_time["trigger"] = {"type": "at_time"}
    r_at_time = await client.patch(
        f"/api/messaging/assistant/proposals/{reorder_prop_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 1, "actions": [bad_at_time]},
    )
    assert r_at_time.status_code == 422
    assert any(
        e["field"] == "trigger.run_at" and e["field_path"] == "actions[0].trigger.run_at"
        for e in r_at_time.json()["errors"]
    )

    # 1c. Stale expected_facts_version on scheduled notice returns fresh current_facts_version!
    saved_sched_0 = r_sched.json()["actions"][0]
    stale_facts_step = deepcopy(second_step)
    stale_facts_step["action"]["expected_facts_version"] = "facts-0000000000000000"
    r_stale_facts = await client.patch(
        f"/api/messaging/assistant/proposals/{sched_prop_id}/draft",
        headers=_user_headers(pres_user),
        json={"expected_revision": 2, "actions": [saved_sched_0, stale_facts_step]},
    )
    assert r_stale_facts.status_code == 422, r_stale_facts.text
    sf_body = r_stale_facts.json()
    assert sf_body["current_facts_version"] == live_facts
    assert any(
        e["code"] == "stale_activity" and e.get("current_facts_version") == live_facts
        for e in sf_body["errors"]
    )

    # 2. stale_activity recovery metadata (current_version) on update_activity PATCH
    upd_prop_id = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=upd_prop_id,
        owner_user_id=pres_user.id,
        conversation_id=str(uuid.uuid4()),
        org_id=int(org.id),
        revision=1,
        actions=[
            {
                "type": "update_activity",
                "activity_id": int(act.id),
                "expected_version": "act-stale0000000000",
                "patch": {"max_participants": 90},
            }
        ],
        allowed_variants=["execute"],
        preferred_variant="execute",
    )
    r_stale_act = await client.patch(
        f"/api/messaging/assistant/proposals/{upd_prop_id}/draft",
        headers=_user_headers(pres_user),
        json={
            "expected_revision": 1,
            "actions": [
                {
                    "type": "update_activity",
                    "activity_id": int(act.id),
                    "expected_version": "act-stale0000000000",
                    "patch": {"max_participants": 95},
                }
            ],
        },
    )
    assert r_stale_act.status_code == 422
    stale_body = r_stale_act.json()
    assert stale_body["error"] == "validation_failed"
    assert stale_body["current_version"] == live_ver
    assert stale_body["errors"][0]["code"] == "stale_activity"
    assert stale_body["errors"][0]["current_version"] == live_ver
    assert stale_body["errors"][0]["field_path"] == "actions[0].expected_version"

    # 3. Drafter: invalid_variant ("publish" rejected), omitted clamped to "draft",
    #    revoked group_notice.send 422 on post_publish_notice, and removing notice succeeds!
    drafter_bundle = serialize_v2_action(
        TypeAdapter(V2Action).validate_python(
            {
                "type": "create_activity_bundle",
                "title": "Acoustic Night",
                "activity_type": "GENERAL",
                "max_participants": 40,
                "sessions": [
                    {
                        "session_date": sess_start.date().isoformat(),
                        "start_time": sess_start.isoformat().replace("+00:00", "Z"),
                        "end_time": sess_end.isoformat().replace("+00:00", "Z"),
                        "location": "Cafe Stage",
                    }
                ],
                "post_publish_notice": {
                    "conversation_ids": [grp_cid],
                    "text": "Join Acoustic Night!",
                },
            }
        )
    )
    drafter_prop_id = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=drafter_prop_id,
        owner_user_id=drafter_user.id,
        conversation_id=str(uuid.uuid4()),
        org_id=int(org.id),
        revision=1,
        actions=[drafter_bundle],
        allowed_variants=["publish", "draft"],
        preferred_variant="publish",
    )

    # Leaving post_publish_notice without group_notice.send -> field-scoped 422 on post_publish_notice
    r_notice_revoked = await client.patch(
        f"/api/messaging/assistant/proposals/{drafter_prop_id}/draft",
        headers=_user_headers(drafter_user),
        json={"expected_revision": 1, "actions": [drafter_bundle]},
    )
    assert r_notice_revoked.status_code == 422
    nr_body = r_notice_revoked.json()
    assert nr_body["error"] == "validation_failed"
    assert any(
        e["field"] == "post_publish_notice"
        and e["field_path"] == "actions[0].post_publish_notice"
        and e["code"] == "missing_power"
        for e in nr_body["errors"]
    )

    # Removing post_publish_notice while requesting preferred_variant="publish" as drafter -> 422 invalid_variant
    no_notice_bundle = deepcopy(drafter_bundle)
    no_notice_bundle["post_publish_notice"] = None
    r_bad_var = await client.patch(
        f"/api/messaging/assistant/proposals/{drafter_prop_id}/draft",
        headers=_user_headers(drafter_user),
        json={
            "expected_revision": 1,
            "actions": [no_notice_bundle],
            "preferred_variant": "publish",
        },
    )
    assert r_bad_var.status_code == 422
    assert r_bad_var.json()["error"] == "invalid_variant"

    # Removing post_publish_notice with omitted preferred_variant -> 200 clamped to "draft"
    r_drafter_ok = await client.patch(
        f"/api/messaging/assistant/proposals/{drafter_prop_id}/draft",
        headers=_user_headers(drafter_user),
        json={"expected_revision": 1, "actions": [no_notice_bundle]},
    )
    assert r_drafter_ok.status_code == 200, r_drafter_ok.text
    assert r_drafter_ok.json()["allowed_variants"] == ["draft"]
    assert r_drafter_ok.json()["preferred_variant"] == "draft"
    assert r_drafter_ok.json()["actions"][0]["post_publish_notice"] is None

    # 4. Tightened _overlay_revocation_on_proposal: when activity.create is revoked on GET,
    #    strip "publish" and clamp preferred_variant to "draft" even when missing_powers=["activity.create"]!
    no_create_user, no_create_stu = await _seed_user_student(
        db_session,
        prefix="revoked-create",
        name="Revoked",
    )
    assert no_create_stu is not None
    db_session.add(
        OrganizationRole(
            org_id=org.id,
            student_id=no_create_stu.id,
            role=OrgRole.MEMBER,
            is_active=True,
        )
    )
    # Only read power -> has personal_assistant.use, lacks BOTH activity.create and activity.publish
    db_session.add(
        OrganizationPowerGrant(
            org_id=org.id,
            student_id=no_create_stu.id,
            power=POWER_ACTIVITY_READ_INTERNAL,
            granted_by=pres_user.id,
        )
    )
    await db_session.flush()

    revoked_prop_id = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=revoked_prop_id,
        owner_user_id=no_create_user.id,
        conversation_id=str(uuid.uuid4()),
        org_id=int(org.id),
        revision=1,
        actions=[no_notice_bundle],
        allowed_variants=["publish", "draft"],
        preferred_variant="publish",
    )
    r_revoked_get = await client.get(
        f"/api/messaging/assistant/proposals/{revoked_prop_id}",
        headers=_user_headers(no_create_user),
    )
    assert r_revoked_get.status_code == 200
    rv_body = r_revoked_get.json()
    assert "publish" not in rv_body["allowed_variants"]
    assert rv_body["preferred_variant"] == "draft"
    assert rv_body["missing_powers"] == [POWER_ACTIVITY_CREATE]
