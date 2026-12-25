"""End-to-end API tests for /api/messaging/* against real PostgreSQL and a wire-verified Engine mock."""
from __future__ import annotations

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
import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlmodel import select

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.messaging.engine_client import MessagingEngineClient
from app.messaging.keyring import (
    public_key_standard_b64,
    serialize_private_key_pkcs8_pem,
)
from app.messaging.runtime import (
    get_engine_client,
    get_messaging_minter,
    reset_messaging_runtime,
)
from app.messaging.tokens import FORBIDDEN_HUMAN_SCOPES, MESSAGING_AUDIENCE
from app.models.enums import Department, OrgRole, UserType
from app.models.messaging import (
    MessagingGroup,
    MessagingGroupInvite,
    MessagingGroupInviteRedemption,
)
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User


def _b64url_decode(seg: str) -> bytes:
    pad = "=" * (-len(seg) % 4)
    return base64.urlsafe_b64decode(seg + pad)


class FakeMessagingEngine:
    """In-memory Messaging Engine v1 HTTP server implementing wire verification via httpx.MockTransport."""

    def __init__(self, *, public_key: Ed25519PublicKey, kid: str, app_id: str, issuer: str) -> None:
        self.public_key = public_key
        self.kid = kid
        self.app_id = app_id
        self.issuer = issuer

        # State
        self.direct_pairs: dict[tuple[str, str], str] = {}
        self.keyed_groups: dict[tuple[str, str], tuple[str, str]] = {}  # (creator, key) -> (cid, body_json)
        self.retired_keys: dict[tuple[str, str], str] = {}  # (creator, key) -> body_json
        self.conversations: dict[str, dict[str, Any]] = {}  # cid -> {"kind": ..., "members": {principal: role}}
        self.recorded_requests: list[dict[str, Any]] = []
        self.members_page_size: int = 100

        # Fault injection hooks: callable(method, path, request) -> Optional[httpx.Response | Exception]
        self.fault_hook: Optional[Callable[[str, str, httpx.Request], Any]] = None

    def _verify_auth(self, request: httpx.Request, required_scope: str) -> dict[str, Any]:
        auth = request.headers.get("authorization") or ""
        assert auth.startswith("Bearer "), f"Missing Bearer header on {request.method} {request.url}"
        token = auth.removeprefix("Bearer ").strip()
        h_b64, p_b64, s_b64 = token.split(".")
        header = json.loads(_b64url_decode(h_b64))
        payload = json.loads(_b64url_decode(p_b64))
        assert header == {"alg": "EdDSA", "typ": "messaging+jwt", "kid": self.kid}
        self.public_key.verify(_b64url_decode(s_b64), f"{h_b64}.{p_b64}".encode("ascii"))
        assert payload["iss"] == self.issuer
        assert payload["app"] == self.app_id
        assert payload["aud"] == [MESSAGING_AUDIENCE]
        assert payload["jti"]
        scopes = set(payload["scope"].split())
        assert required_scope in scopes, f"Missing required scope {required_scope!r} in {scopes}"
        if payload["kind"] == "human":
            assert not (scopes & FORBIDDEN_HUMAN_SCOPES)
        return payload

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        self.recorded_requests.append(
            {
                "method": method,
                "path": path,
                "query": dict(request.url.params),
                "content": bytes(request.content),
            }
        )
        if self.fault_hook is not None:
            injected = self.fault_hook(method, path, request)
            if isinstance(injected, Exception):
                raise injected
            if isinstance(injected, httpx.Response):
                return injected

        # POST /v1/conversations
        if method == "POST" and path == "/v1/conversations":
            claims = self._verify_auth(request, "provision")
            assert claims["kind"] == "service"
            body = json.loads(request.content.decode("utf-8"))
            kind = body["kind"]
            if kind == "direct":
                assert "client_key" not in body
                members = body["members"]
                assert len(members) == 2
                for m in members:
                    assert "role" not in m
                p_list = sorted(f"{m['kind']}:{m['sub']}" for m in members)
                pair = (p_list[0], p_list[1])
                if pair not in self.direct_pairs:
                    cid = str(uuid.uuid4())
                    self.direct_pairs[pair] = cid
                    self.conversations[cid] = {
                        "kind": "direct",
                        "members": {p_list[0]: "member", p_list[1]: "member"},
                    }
                return httpx.Response(200, json={"id": self.direct_pairs[pair]})

            assert kind == "group"
            ck = body.get("client_key")
            canonical_body = json.dumps(body, sort_keys=True)
            creator = f"service:{claims['sub']}"
            if ck is not None:
                ns = (creator, ck)
                if ns in self.retired_keys:
                    if self.retired_keys[ns] == canonical_body:
                        return httpx.Response(404, json={"error": "unavailable"})
                    return httpx.Response(409, json={"error": "key_conflict"})
                if ns in self.keyed_groups:
                    existing_cid, existing_body = self.keyed_groups[ns]
                    if existing_body != canonical_body:
                        return httpx.Response(409, json={"error": "key_conflict"})
                    return httpx.Response(200, json={"id": existing_cid})

            cid = str(uuid.uuid4())
            members_map = {
                f"{m['kind']}:{m['sub']}": m.get("role", "member")
                for m in body["members"]
            }
            self.conversations[cid] = {
                "kind": "group",
                "members": members_map,
                "provision_ns": (creator, ck) if ck is not None else None,
                "canonical_body": canonical_body,
            }
            if ck is not None:
                self.keyed_groups[(creator, ck)] = (cid, canonical_body)
            return httpx.Response(200, json={"id": cid})

        # GET /v1/conversations/{cid}/members
        if method == "GET" and path.startswith("/v1/conversations/") and path.endswith("/members"):
            claims = self._verify_auth(request, "members:read")
            cid = path.split("/")[3]
            conv = self.conversations.get(cid)
            if conv is None:
                return httpx.Response(404, json={"error": "unavailable"})
            if claims["kind"] != "service":
                caller_principal = f"{claims['kind']}:{claims['sub']}"
                if caller_principal not in conv["members"]:
                    return httpx.Response(404, json={"error": "unavailable"})

            sorted_members = sorted(conv["members"].items(), key=lambda kv: kv[0])
            req_limit = int(request.url.params.get("limit", "50"))
            effective_limit = min(req_limit, self.members_page_size)
            cursor = request.url.params.get("cursor")
            start = int(cursor) if cursor is not None else 0
            page = sorted_members[start : start + effective_limit]
            out = {
                "members": [
                    {
                        "principal": principal,
                        "role": role,
                        "joined_at": "2026-12-15T12:00:00.000000Z",
                    }
                    for principal, role in page
                ]
            }
            if start + effective_limit < len(sorted_members):
                out["next_cursor"] = str(start + effective_limit)
            return httpx.Response(200, json=out)

        # POST /v1/conversations/{cid}/members/add
        if method == "POST" and path.startswith("/v1/conversations/") and path.endswith("/members/add"):
            claims = self._verify_auth(request, "members:write")
            assert claims["kind"] == "service"
            cid = path.split("/")[3]
            conv = self.conversations.get(cid)
            if conv is None or conv["kind"] != "group":
                return httpx.Response(404, json={"error": "unavailable"})
            body = json.loads(request.content.decode("utf-8"))
            assert "role" not in body, "Core MUST omit role on members/add!"
            principal = f"{body['kind']}:{body['sub']}"
            conv["members"].setdefault(principal, "member")
            return httpx.Response(204)

        # POST /v1/conversations/{cid}/members/remove
        if method == "POST" and path.startswith("/v1/conversations/") and path.endswith("/members/remove"):
            claims = self._verify_auth(request, "members:write")
            assert claims["kind"] == "service"
            cid = path.split("/")[3]
            conv = self.conversations.get(cid)
            if conv is None or conv["kind"] != "group":
                return httpx.Response(404, json={"error": "unavailable"})
            body = json.loads(request.content.decode("utf-8"))
            principal = f"{body['kind']}:{body['sub']}"
            conv["members"].pop(principal, None)
            return httpx.Response(204)

        # GET /v1/conversations/{cid}/messages
        if method == "GET" and path.startswith("/v1/conversations/") and path.endswith("/messages"):
            claims = self._verify_auth(request, "history")
            cid = path.split("/")[3]
            conv = self.conversations.get(cid)
            if conv is None:
                return httpx.Response(404, json={"error": "unavailable"})
            caller_principal = f"{claims['kind']}:{claims['sub']}"
            if caller_principal not in conv["members"]:
                return httpx.Response(404, json={"error": "unavailable"})
            return httpx.Response(200, json={"messages": [], "last_seq": conv.get("last_seq", 0)})

        # POST /v1/conversations/{cid}/members/role
        if method == "POST" and path.startswith("/v1/conversations/") and path.endswith("/members/role"):
            claims = self._verify_auth(request, "members:write")
            assert claims["kind"] == "service"
            cid = path.split("/")[3]
            conv = self.conversations.get(cid)
            if conv is None or conv["kind"] != "group":
                return httpx.Response(404, json={"error": "unavailable"})
            body = json.loads(request.content.decode("utf-8"))
            principal = f"{body['kind']}:{body['sub']}"
            role = body["role"]
            if principal not in conv["members"]:
                return httpx.Response(404, json={"error": "unavailable"})
            if role == "member" and conv["members"][principal] == "manager":
                mgr_count = sum(1 for r in conv["members"].values() if r == "manager")
                if mgr_count <= 1:
                    return httpx.Response(409, json={"error": "last_manager"})
            conv["members"][principal] = role
            return httpx.Response(204)

        # POST /v1/conversations/{cid}/delete
        if method == "POST" and path.startswith("/v1/conversations/") and path.endswith("/delete"):
            claims = self._verify_auth(request, "conversations:delete")
            assert claims["kind"] == "service"
            assert request.content == b"", "Engine delete requires zero-byte body!"
            cid = path.split("/")[3]
            conv = self.conversations.pop(cid, None)
            if conv is None or conv["kind"] != "group":
                return httpx.Response(404, json={"error": "unavailable"})
            ns = conv.get("provision_ns")
            if ns is not None:
                self.keyed_groups.pop(ns, None)
                self.retired_keys[ns] = conv["canonical_body"]
            return httpx.Response(204)

        return httpx.Response(404, json={"error": "not_found"})


@pytest_asyncio.fixture
async def messaging_env(monkeypatch):
    """Enable messaging with a fresh Ed25519 key and wire-verified FakeMessagingEngine."""
    priv = Ed25519PrivateKey.generate()
    pem_str = serialize_private_key_pkcs8_pem(priv).decode("utf-8")
    pub_b64 = public_key_standard_b64(priv)
    pub_key = Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64))

    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "MESSAGING_APP_ID", "campusly")
    monkeypatch.setattr(settings, "MESSAGING_TOKEN_ISSUER", "campusly-core-local")
    monkeypatch.setattr(settings, "MESSAGING_SERVICE_SUB", "cams-core")
    monkeypatch.setattr(settings, "MESSAGING_ENGINE_HTTP_URL", "http://engine.test")
    monkeypatch.setattr(settings, "MESSAGING_PUBLIC_HTTP_URL", "http://127.0.0.1:28094")
    monkeypatch.setattr(settings, "MESSAGING_PUBLIC_WS_URL", "ws://127.0.0.1:28096/v1/ws")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KID", "test-kid-1")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KEY_FILE", None)
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KEY_PEM", SecretStr(pem_str))
    monkeypatch.setattr(settings, "MESSAGING_HUMAN_TOKEN_TTL_SECONDS", 600)
    monkeypatch.setattr(settings, "MESSAGING_SERVICE_TOKEN_TTL_SECONDS", 60)
    reset_messaging_runtime()

    fake_engine = FakeMessagingEngine(
        public_key=pub_key,
        kid="test-kid-1",
        app_id="campusly",
        issuer="campusly-core-local",
    )
    minter = get_messaging_minter()
    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_engine.handle))
    engine_client = MessagingEngineClient(
        base_url="http://engine.test",
        minter=minter,
        http_client=mock_http,
    )

    previous = app.dependency_overrides.copy()
    app.dependency_overrides[get_engine_client] = lambda: engine_client
    try:
        yield fake_engine, pub_key
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
        await mock_http.aclose()
        reset_messaging_runtime()


async def _make_user(
    db_session,
    *,
    name: str,
    email: Optional[str] = None,
    is_active: bool = True,
    with_student: bool = True,
    phone: Optional[str] = None,
    student_id: Optional[str] = None,
) -> tuple[User, str]:
    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        email=email or f"{uid[:8]}@nuist.edu.cn",
        password_hash=hash_password("pass123"),
        name=name,
        user_type=UserType.STUDENT if with_student else UserType.ADMIN,
        is_active=is_active,
    )
    db_session.add(user)
    await db_session.flush()
    if with_student:
        st = Student(
            user_id=user.id,
            student_id=student_id or f"STU-{uid[:8]}",
            department=Department.CST,
            year=2,
            phone=phone,
        )
        db_session.add(st)
        await db_session.flush()
        user.student = st  # type: ignore[attr-defined]
    token = create_access_token({"sub": user.id})
    return user, token


# =====================================================================
# Token endpoint
# =====================================================================


async def test_token_mint_empty_body_cache_control_and_inactive_rejection(
    client, db_session, messaging_env
):
    _, pub_key = messaging_env
    alice, alice_tok = await _make_user(db_session, name="Alice Chen")
    inactive, inactive_tok = await _make_user(db_session, name="Ghost User", is_active=False)

    # Empty body with Content-Type: application/json must NOT 422
    resp = await client.post(
        "/api/messaging/token",
        content=b"",
        headers={
            "Authorization": f"Bearer {alice_tok}",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("cache-control") == "no-store"
    data = resp.json()
    assert data["token_type"] == "messaging+jwt"
    assert data["expires_in"] == 600
    assert data["app_id"] == "campusly"
    assert data["issuer"] == "campusly-core-local"
    assert data["principal"] == {"kind": "human", "sub": alice.id}
    assert data["http_base_url"] == "http://127.0.0.1:28094"
    assert data["ws_url"] == "ws://127.0.0.1:28096/v1/ws"

    # Cryptographic verify
    h, p, s = data["token"].split(".")
    pub_key.verify(_b64url_decode(s), f"{h}.{p}".encode("ascii"))
    claims = json.loads(_b64url_decode(p))
    assert claims["sub"] == alice.id
    assert claims["kind"] == "human"
    assert not (set(claims["scope"].split()) & FORBIDDEN_HUMAN_SCOPES)

    # Inactive user rejected
    resp_inactive = await client.post(
        "/api/messaging/token",
        headers={"Authorization": f"Bearer {inactive_tok}"},
    )
    assert resp_inactive.status_code == 401


# =====================================================================
# Stateless DMs
# =====================================================================


async def test_dm_provisioning_validation_and_canonical_dedup(client, db_session, messaging_env):
    alice, alice_tok = await _make_user(db_session, name="Alice Lin")
    bob, bob_tok = await _make_user(db_session, name="Bob Wu")
    inactive, _ = await _make_user(db_session, name="Inactive User", is_active=False)

    # Self DM rejected 400
    r_self = await client.post(
        "/api/messaging/dms",
        json={"peer_user_id": alice.id},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_self.status_code == 400

    # Missing or inactive peer -> 404
    for bad_id in (str(uuid.uuid4()), inactive.id):
        r_bad = await client.post(
            "/api/messaging/dms",
            json={"peer_user_id": bad_id},
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
        assert r_bad.status_code == 404

    # Alice -> Bob and Bob -> Alice return canonical conversation_id
    r1 = await client.post(
        "/api/messaging/dms",
        json={"peer_user_id": bob.id},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["kind"] == "direct"
    assert d1["peer"]["id"] == bob.id
    assert d1["peer"]["display_name"] == "Bob Wu"
    assert d1["peer"]["avatar_url"] is None
    assert d1["peer"]["kind"] == "human"

    r2 = await client.post(
        "/api/messaging/dms",
        json={"peer_user_id": alice.id},
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r2.status_code == 200
    assert r2.json()["conversation_id"] == d1["conversation_id"]


# =====================================================================
# Crash-safe group creation, idempotency, self-heal, resolve, detail
# =====================================================================


async def test_group_two_phase_provisioning_replay_conflict_503_and_self_heal(
    client, db_session, messaging_env
):
    fake_engine, _ = messaging_env
    alice, alice_tok = await _make_user(db_session, name="Alice Creator")
    bob, bob_tok = await _make_user(db_session, name="Bob Outsider")

    # 1. Transient Engine 503 during Phase 2 leaves row in status='provisioning'
    fake_engine.fault_hook = lambda m, p, req: (
        httpx.Response(503, json={"error": "storage_unavailable"})
        if (m == "POST" and p == "/v1/conversations")
        else None
    )
    r_503 = await client.post(
        "/api/messaging/groups",
        json={"name": "Algorithms Study", "description": "Weekly problem solving", "client_key": "ck-algo-1"},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_503.status_code == 503

    row = (
        await db_session.exec(
            select(MessagingGroup).where(
                MessagingGroup.creator_user_id == alice.id,
                MessagingGroup.client_key == "ck-algo-1",
            )
        )
    ).one()
    assert row.status == "provisioning"
    assert row.conversation_id is None
    assert row.engine_client_key == f"grp-{row.id.hex}"

    # 2. Retry with mismatched metadata -> 409
    fake_engine.fault_hook = None
    r_mismatch = await client.post(
        "/api/messaging/groups",
        json={"name": "Different Name", "description": "Weekly problem solving", "client_key": "ck-algo-1"},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_mismatch.status_code == 409

    # 3. Retry with matching metadata succeeds -> 201 + default invite
    r_create = await client.post(
        "/api/messaging/groups",
        json={"name": "Algorithms Study", "description": "Weekly problem solving", "client_key": "ck-algo-1"},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_create.status_code == 201, r_create.text
    g1 = r_create.json()
    cid = g1["conversation_id"]
    assert g1["name"] == "Algorithms Study"
    assert g1["active_invite"] is not None
    assert g1["active_invite"]["max_uses"] is None
    assert g1["active_invite"]["use_count"] == 0
    assert len(g1["active_invite"]["code"]) == 12

    # 4. Active idempotent replay returns 200 with identical conversation_id
    r_replay = await client.post(
        "/api/messaging/groups",
        json={"name": "Algorithms Study", "description": "Weekly problem solving", "client_key": "ck-algo-1"},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_replay.status_code == 200
    assert r_replay.json()["conversation_id"] == cid

    # 5. Confused-deputy isolation: Bob using SAME client_key gets an independent group!
    r_bob = await client.post(
        "/api/messaging/groups",
        json={"name": "Bob Group", "client_key": "ck-algo-1"},
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_bob.status_code == 201
    assert r_bob.json()["conversation_id"] != cid

    # 6. Resolve groups: Alice sees only her group (never active_invite), Bob cannot see Alice's group
    r_res_alice = await client.post(
        "/api/messaging/groups/resolve",
        json={"conversation_ids": [cid, r_bob.json()["conversation_id"]]},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_res_alice.status_code == 200
    res_groups = r_res_alice.json()["groups"]
    assert [g["conversation_id"] for g in res_groups] == [cid]
    assert "active_invite" not in res_groups[0]
    assert "invite_code" not in res_groups[0]

    # 7. Stale provisioning self-heal on groups/resolve:
    # Simulate CAMS crash right after Engine created a keyed group (row stays 'provisioning' > 5s old).
    stale_gid = uuid.uuid4()
    stale_eck = f"grp-{stale_gid.hex}"
    stale_pbody = {
        "kind": "group",
        "visibility": "private",
        "admission": "managed",
        "client_key": stale_eck,
        "members": [{"kind": "human", "sub": alice.id, "role": "manager"}],
    }
    # Pre-seed Engine as if Phase 2 succeeded before CAMS crashed
    stale_cid = str(uuid.uuid4())
    fake_engine.conversations[stale_cid] = {
        "kind": "group",
        "members": {f"human:{alice.id}": "manager"},
        "provision_ns": ("service:cams-core", stale_eck),
        "canonical_body": json.dumps(stale_pbody, sort_keys=True),
    }
    fake_engine.keyed_groups[("service:cams-core", stale_eck)] = (
        stale_cid,
        json.dumps(stale_pbody, sort_keys=True),
    )
    old_time = datetime.now(timezone.utc) - timedelta(seconds=30)
    db_session.add(
        MessagingGroup(
            id=stale_gid,
            conversation_id=None,
            creator_user_id=alice.id,
            client_key="stale-ck-1",
            engine_client_key=stale_eck,
            name="Recovered Group",
            description="Self-healed",
            provision_body=stale_pbody,
            status="provisioning",
            created_at=old_time,
            updated_at=old_time,
        )
    )
    await db_session.flush()

    r_heal = await client.post(
        "/api/messaging/groups/resolve",
        json={"conversation_ids": [stale_cid]},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_heal.status_code == 200, r_heal.text
    assert [g["conversation_id"] for g in r_heal.json()["groups"]] == [stale_cid]
    assert r_heal.json()["groups"][0]["name"] == "Recovered Group"


# =====================================================================
# Group detail, invite preview/redeem, leases, role changes, deletion
# =====================================================================


async def test_group_detail_invites_redemption_roles_and_deletion_lifecycle(
    client, db_session, messaging_env
):
    fake_engine, _ = messaging_env
    fake_engine.members_page_size = 1  # Exercise multi-page members:read pagination!

    alice, alice_tok = await _make_user(db_session, name="Alice Manager")
    bob, bob_tok = await _make_user(db_session, name="Bob Member")
    charlie, charlie_tok = await _make_user(db_session, name="Charlie Joiner")
    inactive_member, _ = await _make_user(db_session, name="Inactive Member", is_active=False)

    # Create group
    r_g = await client.post(
        "/api/messaging/groups",
        json={"name": "Robotics Lab", "description": "Hardware chat", "client_key": "robotics-1"},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_g.status_code == 201
    cid = r_g.json()["conversation_id"]
    initial_code = r_g.json()["active_invite"]["code"]

    # Non-member cannot GET group detail
    assert (
        await client.get(f"/api/messaging/groups/{cid}", headers={"Authorization": f"Bearer {bob_tok}"})
    ).status_code == 404

    # Manager rotates invite with max_uses=1
    r_rot = await client.post(
        f"/api/messaging/groups/{cid}/invites",
        json={"max_uses": 1},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_rot.status_code == 200
    code = r_rot.json()["code"]
    assert code != initial_code
    assert r_rot.json()["max_uses"] == 1
    assert r_rot.json()["use_count"] == 0

    # Old code is uniform 404 on preview & redeem
    assert (
        await client.get(f"/api/messaging/invites/{initial_code}", headers={"Authorization": f"Bearer {bob_tok}"})
    ).status_code == 404
    assert (
        await client.post(
            f"/api/messaging/invites/{initial_code}/redeem",
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
    ).status_code == 404

    # Preview with lowercase + hyphens normalizes cleanly; hides conversation_id from non-member
    formatted = f" {code[:4].lower()}-{code[4:8]}-{code[8:].lower()} "
    r_prev = await client.get(
        f"/api/messaging/invites/{formatted}",
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_prev.status_code == 200, r_prev.text
    prev_data = r_prev.json()
    assert prev_data["code"] == code
    assert prev_data["conversation_id"] is None
    assert prev_data["group_name"] == "Robotics Lab"
    assert prev_data["member_count"] == 1
    assert prev_data["manager_names"] == ["Alice Manager"]
    assert prev_data["already_member"] is False
    assert "max_uses" not in prev_data
    assert "consumed_count" not in prev_data

    # Already-member (Alice) redeeming burns 0 uses and gets already_member=True
    r_alice_redeem = await client.post(
        f"/api/messaging/invites/{code}/redeem",
        content=b"",
        headers={"Authorization": f"Bearer {alice_tok}", "Content-Type": "application/json"},
    )
    assert r_alice_redeem.status_code == 200
    assert r_alice_redeem.json()["already_member"] is True

    # Concrete Engine 503 during Bob's redeem releases reservation immediately
    fake_engine.fault_hook = lambda m, p, req: (
        httpx.Response(503, json={"error": "storage_unavailable"})
        if p.endswith("/members/add")
        else None
    )
    r_bob_503 = await client.post(
        f"/api/messaging/invites/{code}/redeem",
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_bob_503.status_code == 503
    fake_engine.fault_hook = None

    # Bob retries and succeeds -> consumes the 1 slot
    r_bob_ok = await client.post(
        f"/api/messaging/invites/{code}/redeem",
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_bob_ok.status_code == 200, r_bob_ok.text
    assert r_bob_ok.json() == {
        "conversation_id": cid,
        "name": "Robotics Lab",
        "description": "Hardware chat",
        "already_member": False,
    }

    # Now invite is full (max_uses=1): Charlie gets uniform 404 on preview and 409 on redeem!
    assert (
        await client.get(f"/api/messaging/invites/{code}", headers={"Authorization": f"Bearer {charlie_tok}"})
    ).status_code == 404
    assert (
        await client.post(
            f"/api/messaging/invites/{code}/redeem",
            headers={"Authorization": f"Bearer {charlie_tok}"},
        )
    ).status_code == 409

    # Already-member (Bob) STILL sees preview with conversation_id populated even when full!
    r_bob_prev = await client.get(
        f"/api/messaging/invites/{code}",
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_bob_prev.status_code == 200
    assert r_bob_prev.json()["already_member"] is True
    assert r_bob_prev.json()["conversation_id"] == cid

    # Group detail: Bob (member) does NOT see active_invite; Alice (manager) DOES!
    r_det_bob = await client.get(
        f"/api/messaging/groups/{cid}",
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_det_bob.status_code == 200
    assert r_det_bob.json()["caller_role"] == "member"
    assert r_det_bob.json()["member_count"] == 2
    assert r_det_bob.json()["active_invite"] is None

    r_det_alice = await client.get(
        f"/api/messaging/groups/{cid}",
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_det_alice.status_code == 200
    assert r_det_alice.json()["caller_role"] == "manager"
    assert r_det_alice.json()["active_invite"]["code"] == code
    assert r_det_alice.json()["active_invite"]["use_count"] == 1

    # Non-manager Bob cannot rotate/revoke invites, change roles, or delete group (403)
    assert (
        await client.post(
            f"/api/messaging/groups/{cid}/invites",
            json={},
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/messaging/groups/{cid}/invites/revoke",
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/messaging/groups/{cid}/members/role",
            json={"user_id": bob.id, "role": "manager"},
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
    ).status_code == 403
    assert (
        await client.delete(
            f"/api/messaging/groups/{cid}",
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
    ).status_code == 403

    # Role management: demoting sole manager Alice -> 409 ConflictError
    assert (
        await client.post(
            f"/api/messaging/groups/{cid}/members/role",
            json={"user_id": alice.id, "role": "member"},
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
    ).status_code == 409

    # Promoting inactive member -> 400
    fake_engine.conversations[cid]["members"][f"human:{inactive_member.id}"] = "member"
    assert (
        await client.post(
            f"/api/messaging/groups/{cid}/members/role",
            json={"user_id": inactive_member.id, "role": "manager"},
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
    ).status_code == 400

    # Promote Bob -> 204, then demote Alice -> 204
    assert (
        await client.post(
            f"/api/messaging/groups/{cid}/members/role",
            json={"user_id": bob.id, "role": "manager"},
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
    ).status_code == 204
    assert (
        await client.post(
            f"/api/messaging/groups/{cid}/members/role",
            json={"user_id": alice.id, "role": "member"},
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
    ).status_code == 204

    # Revoke invite is idempotent 204
    for _ in range(2):
        assert (
            await client.post(
                f"/api/messaging/groups/{cid}/invites/revoke",
                content=b"",
                headers={"Authorization": f"Bearer {bob_tok}", "Content-Type": "application/json"},
            )
        ).status_code == 204

    # Deletion with transient Engine 503 leaves status='deleting' (active_invite hidden, still readable, retryable)
    r_new_inv = await client.post(
        f"/api/messaging/groups/{cid}/invites",
        json={},
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_new_inv.status_code == 200
    fake_engine.fault_hook = lambda m, p, req: (
        httpx.Response(503, json={"error": "storage_unavailable"})
        if p.endswith("/delete")
        else None
    )
    r_del_503 = await client.delete(
        f"/api/messaging/groups/{cid}",
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_del_503.status_code == 503
    fake_engine.fault_hook = None

    # During 'deleting', GET /groups/{cid} is readable with active_invite=None
    r_det_deleting = await client.get(
        f"/api/messaging/groups/{cid}",
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_det_deleting.status_code == 200
    assert r_det_deleting.json()["active_invite"] is None

    # Retry deletion succeeds -> 204, invites purged, tombstone preserved so client_key stays retired (404)
    r_del_ok = await client.request(
        "DELETE",
        f"/api/messaging/groups/{cid}",
        content=b"",
        headers={"Authorization": f"Bearer {bob_tok}", "Content-Type": "application/json"},
    )
    assert r_del_ok.status_code == 204

    assert (
        await client.get(f"/api/messaging/groups/{cid}", headers={"Authorization": f"Bearer {bob_tok}"})
    ).status_code == 404
    assert (
        await client.post(
            "/api/messaging/groups",
            json={"name": "Robotics Lab", "description": "Hardware chat", "client_key": "robotics-1"},
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
    ).status_code == 404


# =====================================================================
# Ambiguous timeout lease reconciliation & R3 empty-group GC
# =====================================================================


async def test_ambiguous_timeout_lease_reconciliation_and_empty_group_gc(
    client, db_session, messaging_env
):
    fake_engine, _ = messaging_env
    alice, alice_tok = await _make_user(db_session, name="Alice Owner")
    bob, bob_tok = await _make_user(db_session, name="Bob Timeout")
    charlie, charlie_tok = await _make_user(db_session, name="Charlie Next")

    r_g = await client.post(
        "/api/messaging/groups",
        json={"name": "Lease Test", "client_key": "lease-g1"},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    cid = r_g.json()["conversation_id"]
    r_inv = await client.post(
        f"/api/messaging/groups/{cid}/invites",
        json={"max_uses": 1},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    code = r_inv.json()["code"]

    # Case 1: Timeout AFTER Engine admitted Bob -> lease stays intact -> Bob's retry finalizes cleanly!
    def _admit_then_timeout(m, p, req):
        if p.endswith("/members/add"):
            fake_engine.conversations[cid]["members"][f"human:{bob.id}"] = "member"
            return httpx.ReadTimeout("timeout after engine commit")
        return None

    fake_engine.fault_hook = _admit_then_timeout
    r_t1 = await client.post(
        f"/api/messaging/invites/{code}/redeem",
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_t1.status_code == 503
    fake_engine.fault_hook = None

    inv_row = (
        await db_session.exec(select(MessagingGroupInvite).where(MessagingGroupInvite.code == code))
    ).one()
    assert inv_row.reserved_count == 1
    assert inv_row.consumed_count == 0

    # Bob retries -> Step 0 sees Bob in Engine + reserved row -> finalizes reserved->redeemed!
    r_t2 = await client.post(
        f"/api/messaging/invites/{code}/redeem",
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_t2.status_code == 200
    assert r_t2.json()["already_member"] is False

    await db_session.refresh(inv_row)
    assert inv_row.reserved_count == 0
    assert inv_row.consumed_count == 1

    # Case 2: Timeout BEFORE Engine admits Charlie on a fresh max_uses=1 invite -> expire lease -> next succeeds!
    r_inv2 = await client.post(
        f"/api/messaging/groups/{cid}/invites",
        json={"max_uses": 1},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    code2 = r_inv2.json()["code"]
    fake_engine.fault_hook = lambda m, p, req: (
        httpx.ReadTimeout("timeout before admit") if p.endswith("/members/add") else None
    )
    assert (
        await client.post(
            f"/api/messaging/invites/{code2}/redeem",
            headers={"Authorization": f"Bearer {charlie_tok}"},
        )
    ).status_code == 503
    fake_engine.fault_hook = None

    # While lease is live (< 30s), same user Charlie gets 409 in-flight conflict
    assert (
        await client.post(
            f"/api/messaging/invites/{code2}/redeem",
            headers={"Authorization": f"Bearer {charlie_tok}"},
        )
    ).status_code == 409

    # Force lease expiry in DB (deterministic, zero sleep!)
    inv2_row = (
        await db_session.exec(select(MessagingGroupInvite).where(MessagingGroupInvite.code == code2))
    ).one()
    await db_session.execute(
        sa.update(MessagingGroupInviteRedemption)
        .where(MessagingGroupInviteRedemption.invite_id == inv2_row.id)
        .values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    )
    await db_session.flush()

    # Now Charlie retries -> Step 0 reconciles expired lease (not in Engine -> releases) -> Step 1 reserves -> 200!
    r_charlie_ok = await client.post(
        f"/api/messaging/invites/{code2}/redeem",
        headers={"Authorization": f"Bearer {charlie_tok}"},
    )
    assert r_charlie_ok.status_code == 200
    assert r_charlie_ok.json()["already_member"] is False

    # Case 3: R3 empty-group GC when Engine reports 0 members
    r_inv3 = await client.post(
        f"/api/messaging/groups/{cid}/invites",
        json={},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    code3 = r_inv3.json()["code"]
    fake_engine.conversations[cid]["members"].clear()

    assert (
        await client.post(
            f"/api/messaging/invites/{code3}/redeem",
            headers={"Authorization": f"Bearer {charlie_tok}"},
        )
    ).status_code == 404
    assert cid not in fake_engine.conversations  # Engine delete was called!
    grp_row = (
        await db_session.exec(
            select(MessagingGroup).where(MessagingGroup.conversation_id == uuid.UUID(cid))
        )
    ).one()
    assert grp_row.status == "deleted"


# =====================================================================
# Principals directory (resolve + search)
# =====================================================================


async def test_principals_resolve_lateral_org_precedence_and_search_escaping(
    client, db_session, messaging_env
):
    admin, _ = await _make_user(db_session, name="Admin Root", with_student=False)
    caller, caller_tok = await _make_user(db_session, name="Caller Self", email="caller_unique@nuist.edu.cn")
    u_pres, _ = await _make_user(
        db_session,
        name="Zhang Wei",
        email="secret_email_xyz@nuist.edu.cn",
        phone="13899998888",
        student_id="SECRET-SID-999",
    )
    u_sub, _ = await _make_user(db_session, name="Li Zhang")
    u_pct, _ = await _make_user(db_session, name="100% Club_Member\\Hero")
    u_inactive, _ = await _make_user(db_session, name="Zhang Inactive", is_active=False)

    # Create orgs to verify:
    # - inactive org excluded even with PRESIDENT role
    # - inactive role excluded even in active org
    # - active PRESIDENT > MEMBER > legacy VICE_PRESIDENT, tie-break by o.id ASC
    org_inactive = Organization(name="Inactive Org", created_by=admin.id, is_active=False)
    org_vp_legacy = Organization(name="Alpha Legacy VP Org", created_by=admin.id, is_active=True)
    org_member_first = Organization(name="Beta Member Org 1", created_by=admin.id, is_active=True)
    org_member_second = Organization(name="Gamma Member Org 2", created_by=admin.id, is_active=True)
    org_pres_inactive_role = Organization(name="Delta Pres Inactive Role", created_by=admin.id, is_active=True)
    for o in (org_inactive, org_vp_legacy, org_member_first, org_member_second, org_pres_inactive_role):
        db_session.add(o)
    await db_session.flush()

    st_id = u_pres.student.id
    db_session.add_all(
        [
            OrganizationRole(student_id=st_id, org_id=org_inactive.id, role=OrgRole.PRESIDENT, is_active=True),
            OrganizationRole(student_id=st_id, org_id=org_pres_inactive_role.id, role=OrgRole.PRESIDENT, is_active=False),
            OrganizationRole(student_id=st_id, org_id=org_vp_legacy.id, role=OrgRole.VICE_PRESIDENT, is_active=True),
            OrganizationRole(student_id=st_id, org_id=org_member_second.id, role=OrgRole.MEMBER, is_active=True),
            OrganizationRole(student_id=st_id, org_id=org_member_first.id, role=OrgRole.MEMBER, is_active=True),
        ]
    )
    await db_session.flush()

    # Resolve: deduplicates, preserves active only, picks org_member_first (MEMBER, smallest o.id)
    r_res = await client.post(
        "/api/messaging/principals/resolve",
        json={"ids": [u_pres.id, u_inactive.id, u_pres.id, u_sub.id]},
        headers={"Authorization": f"Bearer {caller_tok}"},
    )
    assert r_res.status_code == 200, r_res.text
    principals = r_res.json()["principals"]
    assert [p["id"] for p in principals] == [u_pres.id, u_sub.id]
    assert principals[0]["org"] == "Beta Member Org 1"
    assert principals[0]["kind"] == "human"
    assert principals[0]["avatar_url"] is None
    assert principals[1]["org"] is None

    # Search: prefix ("Zhang Wei") ranks ahead of substring ("Li Zhang"), excludes inactive
    r_search = await client.get(
        "/api/messaging/principals/search",
        params={"q": "Zhang"},
        headers={"Authorization": f"Bearer {caller_tok}"},
    )
    assert r_search.status_code == 200, r_search.text
    assert [p["id"] for p in r_search.json()["principals"]] == [u_pres.id, u_sub.id]

    # Search MUST NOT match email, phone, or student_id
    for secret_q in ("secret_email_xyz", "13899998888", "SECRET-SID-999"):
        r_no = await client.get(
            "/api/messaging/principals/search",
            params={"q": secret_q},
            headers={"Authorization": f"Bearer {caller_tok}"},
        )
        assert r_no.status_code == 200
        assert r_no.json()["principals"] == []

    # Search LIKE metacharacters (%, _, \) escaped literally!
    r_pct = await client.get(
        "/api/messaging/principals/search",
        params={"q": "100%"},
        headers={"Authorization": f"Bearer {caller_tok}"},
    )
    assert [p["id"] for p in r_pct.json()["principals"]] == [u_pct.id]

    r_under = await client.get(
        "/api/messaging/principals/search",
        params={"q": "Club_Member\\Hero"},
        headers={"Authorization": f"Bearer {caller_tok}"},
    )
    assert [p["id"] for p in r_under.json()["principals"]] == [u_pct.id]

    # exclude_self default True vs False
    r_self_excl = await client.get(
        "/api/messaging/principals/search",
        params={"q": "Caller Self"},
        headers={"Authorization": f"Bearer {caller_tok}"},
    )
    assert r_self_excl.json()["principals"] == []

    r_self_incl = await client.get(
        "/api/messaging/principals/search",
        params={"q": "Caller Self", "exclude_self": "false"},
        headers={"Authorization": f"Bearer {caller_tok}"},
    )
    assert [p["id"] for p in r_self_incl.json()["principals"]] == [caller.id]


# =====================================================================
# Additional edge cases: Phase-2 404, delete crash recovery, revoke-in-flight,
# repeat redeem after leave, and expired-lease-admitted reconciliation
# =====================================================================


async def test_phase2_404_delete_crash_recovery_and_redeem_edge_cases(
    client, db_session, messaging_env
):
    fake_engine, _ = messaging_env
    alice, alice_tok = await _make_user(db_session, name="Alice Edge")
    bob, bob_tok = await _make_user(db_session, name="Bob Edge")
    charlie, charlie_tok = await _make_user(db_session, name="Charlie Edge")

    # 1. Engine 404 during Phase 2 marks provisioning -> deleted and subsequent retry returns 404
    fake_engine.fault_hook = lambda m, p, req: (
        httpx.Response(404, json={"error": "unavailable"})
        if (m == "POST" and p == "/v1/conversations")
        else None
    )
    assert (
        await client.post(
            "/api/messaging/groups",
            json={"name": "Retired Out Of Band", "client_key": "retired-ck-1"},
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
    ).status_code == 404
    fake_engine.fault_hook = None

    retired_row = (
        await db_session.exec(
            select(MessagingGroup).where(
                MessagingGroup.creator_user_id == alice.id,
                MessagingGroup.client_key == "retired-ck-1",
            )
        )
    ).one()
    assert retired_row.status == "deleted"
    assert retired_row.deleted_at is not None

    assert (
        await client.post(
            "/api/messaging/groups",
            json={"name": "Retired Out Of Band", "client_key": "retired-ck-1"},
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
    ).status_code == 404

    # 2. Delete crash recovery: Engine already deleted (404) while DB is 'deleting'
    r_g = await client.post(
        "/api/messaging/groups",
        json={"name": "Crash Delete Group", "client_key": "crash-del-1"},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    cid = r_g.json()["conversation_id"]
    # Simulate Engine 503 after Tx 1 sets status='deleting', deleting_by_user_id=alice.id
    fake_engine.fault_hook = lambda m, p, req: (
        httpx.Response(503, json={"error": "storage_unavailable"})
        if p.endswith("/delete")
        else None
    )
    assert (
        await client.delete(f"/api/messaging/groups/{cid}", headers={"Authorization": f"Bearer {alice_tok}"})
    ).status_code == 503
    fake_engine.fault_hook = None

    # Now pretend Engine actually deleted the room before the 503/timeout
    fake_engine.conversations.pop(cid, None)
    # Non-initiator Bob gets 404 (and finalizes DB deleted), OR initiator Alice gets 204!
    # Test initiator Alice gets 204:
    assert (
        await client.delete(f"/api/messaging/groups/{cid}", headers={"Authorization": f"Bearer {alice_tok}"})
    ).status_code == 204
    # Second delete by Alice is 404
    assert (
        await client.delete(f"/api/messaging/groups/{cid}", headers={"Authorization": f"Bearer {alice_tok}"})
    ).status_code == 404

    # 3. Repeat redeem after leave + concrete 503 preserves redemption_count >= 1
    r_g2 = await client.post(
        "/api/messaging/groups",
        json={"name": "Rejoin Group", "client_key": "rejoin-g1"},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    cid2 = r_g2.json()["conversation_id"]
    code2 = r_g2.json()["active_invite"]["code"]

    assert (
        await client.post(
            f"/api/messaging/invites/{code2}/redeem",
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
    ).status_code == 200

    # Bob leaves in Engine
    fake_engine.conversations[cid2]["members"].pop(f"human:{bob.id}", None)

    # Bob tries to re-redeem -> concrete Engine 503 must restore state='redeemed' with redemption_count=1
    fake_engine.fault_hook = lambda m, p, req: (
        httpx.Response(503, json={"error": "storage_unavailable"})
        if p.endswith("/members/add")
        else None
    )
    assert (
        await client.post(
            f"/api/messaging/invites/{code2}/redeem",
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
    ).status_code == 503
    fake_engine.fault_hook = None

    inv2 = (
        await db_session.exec(select(MessagingGroupInvite).where(MessagingGroupInvite.code == code2))
    ).one()
    red_bob = await db_session.get(MessagingGroupInviteRedemption, (inv2.id, bob.id))
    assert red_bob is not None
    assert red_bob.state == "redeemed"
    assert red_bob.redemption_count == 1
    assert inv2.reserved_count == 0
    assert inv2.consumed_count == 1

    # Bob retries -> succeeds with redemption_count == 2 and consumed_count == 2
    assert (
        await client.post(
            f"/api/messaging/invites/{code2}/redeem",
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
    ).status_code == 200
    await db_session.refresh(inv2)
    await db_session.refresh(red_bob)
    assert red_bob.redemption_count == 2
    assert inv2.consumed_count == 2
    assert inv2.reserved_count == 0

    # 4. Expired lease where Engine HAD admitted Bob -> Step 0 reconciles & consumes slot -> Charlie gets 409!
    r_inv3 = await client.post(
        f"/api/messaging/groups/{cid2}/invites",
        json={"max_uses": 1},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    code3 = r_inv3.json()["code"]
    fake_engine.conversations[cid2]["members"].pop(f"human:{bob.id}", None)

    def _admit_bob_then_timeout(m, p, req):
        if p.endswith("/members/add"):
            fake_engine.conversations[cid2]["members"][f"human:{bob.id}"] = "member"
            return httpx.ReadTimeout("timeout after commit")
        return None

    fake_engine.fault_hook = _admit_bob_then_timeout
    assert (
        await client.post(
            f"/api/messaging/invites/{code3}/redeem",
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
    ).status_code == 503
    fake_engine.fault_hook = None

    inv3 = (
        await db_session.exec(select(MessagingGroupInvite).where(MessagingGroupInvite.code == code3))
    ).one()
    await db_session.execute(
        sa.update(MessagingGroupInviteRedemption)
        .where(MessagingGroupInviteRedemption.invite_id == inv3.id)
        .values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    )
    await db_session.flush()

    # Charlie tries to redeem: Step 0 reconciles Bob's expired lease -> consumed=1, reserved=0 -> 409!
    assert (
        await client.post(
            f"/api/messaging/invites/{code3}/redeem",
            headers={"Authorization": f"Bearer {charlie_tok}"},
        )
    ).status_code == 409
    await db_session.refresh(inv3)
    assert inv3.consumed_count == 1
    assert inv3.reserved_count == 0


async def test_group_replay_hides_invite_after_creator_leaves_or_demoted(
    client, db_session, messaging_env
):
    fake_engine, _ = messaging_env
    alice, alice_tok = await _make_user(db_session, name="Alice Original")
    bob, bob_tok = await _make_user(db_session, name="Bob NewManager")

    r_create = await client.post(
        "/api/messaging/groups",
        json={"name": "Private Lab", "description": "Secret", "client_key": "ck-priv-1"},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_create.status_code == 201
    cid = r_create.json()["conversation_id"]
    orig_code = r_create.json()["active_invite"]["code"]

    # Bob joins, becomes manager, Alice leaves, Bob rotates invite code
    assert (
        await client.post(
            f"/api/messaging/invites/{orig_code}/redeem",
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/messaging/groups/{cid}/members/role",
            json={"user_id": bob.id, "role": "manager"},
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
    ).status_code == 204
    fake_engine.conversations[cid]["members"].pop(f"human:{alice.id}", None)
    r_rot = await client.post(
        f"/api/messaging/groups/{cid}/invites",
        json={"max_uses": 5},
        headers={"Authorization": f"Bearer {bob_tok}"},
    )
    assert r_rot.status_code == 200

    # Alice replays POST /groups with her original client_key -> 200 MUST NOT leak active_invite!
    r_replay = await client.post(
        "/api/messaging/groups",
        json={"name": "Private Lab", "description": "Secret", "client_key": "ck-priv-1"},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_replay.status_code == 200
    assert r_replay.json()["conversation_id"] == cid
    assert r_replay.json()["active_invite"] is None


async def test_ambiguous_502_504_keeps_lease_and_max_uses_upper_bound_and_president_precedence(
    client, db_session, messaging_env, tmp_path
):
    from app.messaging.keyring import generate_keypair

    fake_engine, _ = messaging_env
    alice, alice_tok = await _make_user(db_session, name="Alice Mgr")
    bob, bob_tok = await _make_user(db_session, name="Bob Joiner")

    # 1. max_uses upper bound rejected with 422 (never int32 overflow 500)
    r_create = await client.post(
        "/api/messaging/groups",
        json={"name": "Bounded Group", "client_key": "ck-bound-1"},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    cid = r_create.json()["conversation_id"]
    r_huge = await client.post(
        f"/api/messaging/groups/{cid}/invites",
        json={"max_uses": 10**12},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_huge.status_code == 422

    # 2. Ambiguous 502 / 504 on members/add keeps reservation lease intact
    for status_code in (502, 504):
        r_inv = await client.post(
            f"/api/messaging/groups/{cid}/invites",
            json={"max_uses": 1},
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
        code = r_inv.json()["code"]
        fake_engine.fault_hook = lambda m, p, req, sc=status_code: (
            httpx.Response(sc, json={"error": "gateway"}) if p.endswith("/members/add") else None
        )
        r_gw = await client.post(
            f"/api/messaging/invites/{code}/redeem",
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
        fake_engine.fault_hook = None
        assert r_gw.status_code == 503
        inv = (
            await db_session.exec(select(MessagingGroupInvite).where(MessagingGroupInvite.code == code))
        ).one()
        assert inv.reserved_count == 1

    # 3. Active PRESIDENT precedence over VICE_PRESIDENT and MEMBER
    org_member = Organization(name="Alpha Member Org", is_active=True, created_by=alice.id)
    org_vp = Organization(name="Beta VP Org", is_active=True, created_by=alice.id)
    org_pres = Organization(name="Zeta President Org", is_active=True, created_by=alice.id)
    db_session.add_all([org_member, org_vp, org_pres])
    await db_session.flush()
    db_session.add_all(
        [
            OrganizationRole(
                student_id=bob.student.id, org_id=org_member.id, role=OrgRole.MEMBER, is_active=True
            ),
            OrganizationRole(
                student_id=bob.student.id, org_id=org_vp.id, role=OrgRole.VICE_PRESIDENT, is_active=True
            ),
            OrganizationRole(
                student_id=bob.student.id, org_id=org_pres.id, role=OrgRole.PRESIDENT, is_active=True
            ),
        ]
    )
    await db_session.flush()
    r_dir = await client.post(
        "/api/messaging/principals/resolve",
        json={"ids": [bob.id]},
        headers={"Authorization": f"Bearer {alice_tok}"},
    )
    assert r_dir.status_code == 200
    assert r_dir.json()["principals"][0]["org"] == "Zeta President Org"

    # 4. Keyring generate refuses silent overwrite unless force=True
    priv_path = tmp_path / "k.pem"
    pub_path = tmp_path / "public.json"
    generate_keypair(kid="k1", private_out=priv_path, public_json_path=pub_path)
    with pytest.raises(FileExistsError):
        generate_keypair(kid="k1", private_out=priv_path, public_json_path=pub_path)
    generate_keypair(kid="k1", private_out=priv_path, public_json_path=pub_path, force=True)


