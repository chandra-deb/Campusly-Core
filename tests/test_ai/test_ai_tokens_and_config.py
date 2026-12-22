"""Tests for Core <-> AI Ed25519 JWT signing/verification, agent token minting, and fail-closed config."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from pydantic import SecretStr
import pytest

from app.ai.keyring import generate_pem_keypair, serialize_public_key_spki_pem
from app.ai.runtime import init_ai_runtime, reset_ai_runtime
from app.ai.tokens import (
    AI_TO_CORE_AUDIENCE,
    CORE_TO_AI_AUDIENCE,
    AIToCoreTokenVerifier,
    CoreToAITokenMinter,
    InvalidAIToken,
    format_org_agent_sub,
    format_org_id,
    parse_org_agent_sub,
    validate_ai_settings,
)
from app.core.config import Settings, settings
from app.messaging.keyring import serialize_private_key_pkcs8_pem
from app.messaging.runtime import reset_messaging_runtime
from app.messaging.tokens import (
    AGENT_SCOPES,
    FORBIDDEN_HUMAN_SCOPES,
    MESSAGING_AUDIENCE,
    MessagingTokenMinter,
)

ROOT = Path(__file__).resolve().parents[2]


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    assert "=" not in segment
    pad = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def _sign_ai_to_core_jws(
    private_key: Ed25519PrivateKey,
    *,
    kid: str = "ai-k1",
    alg: str = "EdDSA",
    iss: str = "campusly-ai",
    aud: object = AI_TO_CORE_AUDIENCE,
    scope: object = "groups:read",
    iat: object = None,
    exp: object = None,
    now: datetime | None = None,
) -> str:
    base_now = now or datetime.now(timezone.utc)
    iat_val = int(base_now.timestamp()) if iat is None else iat
    exp_val = (int(base_now.timestamp()) + 120) if exp is None else exp
    header = {"alg": alg, "typ": "JWT", "kid": kid}
    payload = {
        "iss": iss,
        "aud": aud,
        "iat": iat_val,
        "exp": exp_val,
        "jti": "test-jti-1",
        "scope": scope,
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = private_key.sign(f"{h_b64}.{p_b64}".encode("ascii"))
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def test_org_identifier_helpers():
    assert format_org_id(12) == "org-12"
    assert format_org_agent_sub(12) == "org-12-assistant"
    assert parse_org_agent_sub("org-12-assistant") == 12
    assert parse_org_agent_sub("org-1-assistant") == 1

    for bad in ("", "org-0-assistant", "org--1-assistant", "agent:org-12", "org-abc-assistant", "org-12"):
        assert parse_org_agent_sub(bad) is None

    for bad_id in (0, -5, True):
        with pytest.raises(ValueError):
            format_org_id(bad_id)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            format_org_agent_sub(bad_id)  # type: ignore[arg-type]


def test_ai_keyring_cli_generates_0600_private_and_0644_public(tmp_path: Path):
    priv = tmp_path / "keys" / "core-private.pem"
    pub_dir = tmp_path / "keys" / "core-pub"

    res = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.ai.keyring",
            "generate",
            "--kid",
            "core-local-k1",
            "--private-out",
            str(priv),
            "--public-dir",
            str(pub_dir),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "core-local-k1" in res.stdout
    pub_file = pub_dir / "core-local-k1.pem"
    assert priv.exists() and pub_file.exists()
    assert stat.S_IMODE(os.stat(priv).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(pub_file).st_mode) == 0o644

    loaded_pub = serialization.load_pem_public_key(pub_file.read_bytes())
    assert isinstance(loaded_pub, Ed25519PublicKey)

    with pytest.raises(FileExistsError):
        generate_pem_keypair(kid="core-local-k1", private_out=priv, public_dir=pub_dir)


def test_messaging_minter_agent_token_and_forbidden_human_events_consume():
    assert "events:consume" in FORBIDDEN_HUMAN_SCOPES

    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    minter = MessagingTokenMinter(
        private_key=priv,
        kid="msg-k1",
        app_id="campusly",
        issuer="campusly-core-local",
        service_sub="cams-core",
    )

    with pytest.raises(ValueError, match="forbidden"):
        minter.mint_human_token("user-1", scopes="send events:consume")
    with pytest.raises(ValueError, match="Unknown messaging service scope"):
        minter.mint_service_token("events:consume")

    agent_tok = minter.mint_agent_token("org-7-assistant")
    h_b64, p_b64, s_b64 = agent_tok.token.split(".")
    header = json.loads(_b64url_decode(h_b64))
    payload = json.loads(_b64url_decode(p_b64))
    assert header == {"alg": "EdDSA", "typ": "messaging+jwt", "kid": "msg-k1"}
    assert payload["kind"] == "agent"
    assert payload["sub"] == "org-7-assistant"
    assert payload["aud"] == [MESSAGING_AUDIENCE]
    assert payload["scope"] == " ".join(AGENT_SCOPES)
    assert payload["exp"] - payload["iat"] == 600
    pub.verify(_b64url_decode(s_b64), f"{h_b64}.{p_b64}".encode("ascii"))

    # Disallow colon and invalid characters in agent_sub
    with pytest.raises(ValueError, match="agent_sub"):
        minter.mint_agent_token("agent:org-7")
    with pytest.raises(ValueError, match="TTL"):
        minter.mint_agent_token("org-7-assistant", ttl_seconds=601)


def test_core_to_ai_minter_and_ai_to_core_verifier_strict_checks(tmp_path: Path):
    core_priv = Ed25519PrivateKey.generate()
    core_pub = core_priv.public_key()
    core_minter = CoreToAITokenMinter(
        private_key=core_priv,
        kid="core-k1",
        issuer="campusly-core",
        ttl_seconds=120,
    )
    tok1 = core_minter.sign("groups:write", actor_id="u-123")
    tok2 = core_minter.sign("groups:write", actor_id="u-123")
    assert tok1 != tok2  # unique jti
    assert "PRIVATE KEY" not in repr(core_minter)

    h_b64, p_b64, s_b64 = tok1.split(".")
    header = json.loads(_b64url_decode(h_b64))
    payload = json.loads(_b64url_decode(p_b64))
    assert header == {"alg": "EdDSA", "typ": "JWT", "kid": "core-k1"}
    assert payload["iss"] == "campusly-core"
    assert payload["aud"] == CORE_TO_AI_AUDIENCE
    assert payload["scope"] == "groups:write"
    assert payload["actor_id"] == "u-123"
    assert payload["exp"] - payload["iat"] == 120
    core_pub.verify(_b64url_decode(s_b64), f"{h_b64}.{p_b64}".encode("ascii"))

    # Inbound AI -> Core verifier
    ai_priv = Ed25519PrivateKey.generate()
    other_priv = Ed25519PrivateKey.generate()
    verifier = AIToCoreTokenVerifier(
        keys={"ai-k1": ai_priv.public_key()},
        issuer="campusly-ai",
    )
    now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
    good = _sign_ai_to_core_jws(ai_priv, scope="groups:read activities:read", now=now)
    claims = verifier.verify(good, now=now)
    assert claims.scopes == frozenset({"groups:read", "activities:read"})
    assert claims.issuer == "campusly-ai"

    # List audience also accepted (RFC 7519)
    good_list_aud = _sign_ai_to_core_jws(ai_priv, aud=[AI_TO_CORE_AUDIENCE], now=now)
    assert verifier.verify(good_list_aud, now=now).issuer == "campusly-ai"

    # Clock skew +/-5s tolerated; >5s rejected
    assert verifier.verify(good, now=now - timedelta(seconds=5))
    with pytest.raises(InvalidAIToken, match="future"):
        verifier.verify(good, now=now - timedelta(seconds=6))
    with pytest.raises(InvalidAIToken, match="expired"):
        verifier.verify(good, now=now + timedelta(seconds=126))

    # Reject wrong alg, unknown kid, wrong sig, wrong issuer, wrong aud, lifetime > 300s, bool iat
    bad_cases = [
        _sign_ai_to_core_jws(ai_priv, alg="HS256", now=now),
        _sign_ai_to_core_jws(ai_priv, kid="unknown-kid", now=now),
        _sign_ai_to_core_jws(other_priv, kid="ai-k1", now=now),
        _sign_ai_to_core_jws(ai_priv, iss="wrong-issuer", now=now),
        _sign_ai_to_core_jws(ai_priv, aud="campusly-ai-v1", now=now),
        _sign_ai_to_core_jws(
            ai_priv,
            iat=int(now.timestamp()),
            exp=int(now.timestamp()) + 301,
            now=now,
        ),
        _sign_ai_to_core_jws(ai_priv, iat=True, exp=int(now.timestamp()) + 60, now=now),
        "not.a.valid.jwt.token",
    ]
    for bad_token in bad_cases:
        with pytest.raises(InvalidAIToken):
            verifier.verify(bad_token, now=now)


def test_ai_settings_fail_closed_and_never_leak_secrets(tmp_path: Path):
    msg_priv = Ed25519PrivateKey.generate()
    core_priv = Ed25519PrivateKey.generate()
    ai_priv = Ed25519PrivateKey.generate()

    msg_pem = serialize_private_key_pkcs8_pem(msg_priv).decode("utf-8")
    core_pem = serialize_private_key_pkcs8_pem(core_priv).decode("utf-8")
    ai_pub_dir = tmp_path / "ai-pub"
    ai_pub_dir.mkdir()
    (ai_pub_dir / "ai-k1.pem").write_bytes(serialize_public_key_spki_pem(ai_priv))

    base = {
        "MESSAGING_ENABLED": True,
        "MESSAGING_SIGNING_KID": "msg-k1",
        "MESSAGING_SIGNING_KEY_PEM": SecretStr(msg_pem),
        "AI_ENGINE_ENABLED": True,
        "AI_ENGINE_HTTP_URL": "http://127.0.0.1:8095",
        "AI_CORE_JWT_ISSUER": "campusly-core",
        "AI_CORE_SIGNING_KID": "core-k1",
        "AI_CORE_SIGNING_KEY_PEM": SecretStr(core_pem),
        "AI_CORE_TOKEN_TTL_SECONDS": 120,
        "AI_TOOLS_JWT_ISSUER": "campusly-ai",
        "AI_TOOLS_PUBLIC_KEYS_DIR": str(ai_pub_dir),
    }

    cfg = Settings(**base)
    validate_ai_settings(cfg)
    minter, _, verifier = init_ai_runtime(cfg)
    assert minter.kid == "core-k1"
    assert "ai-k1" in repr(verifier)
    reset_ai_runtime()

    # Requires MESSAGING_ENABLED=True
    with pytest.raises(ValueError, match="MESSAGING_ENABLED"):
        Settings(**{**base, "MESSAGING_ENABLED": False})

    # Missing public key source
    with pytest.raises(ValueError, match="AI_TOOLS_PUBLIC_KEYS"):
        Settings(**{**base, "AI_TOOLS_PUBLIC_KEYS_DIR": None, "AI_TOOLS_PUBLIC_KEYS_JSON": None})

    # Bad TTL
    with pytest.raises(ValueError, match="AI_CORE_TOKEN_TTL_SECONDS"):
        Settings(**{**base, "AI_CORE_TOKEN_TTL_SECONDS": 601})

    # RSA key rejected cleanly without echoing secret
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    rsa_pem = rsa_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    bad_cfg = Settings(**{**base, "AI_CORE_SIGNING_KEY_PEM": SecretStr(rsa_pem)})
    try:
        with pytest.raises(ValueError, match="Ed25519") as exc_info:
            init_ai_runtime(bad_cfg)
        assert "BEGIN PRIVATE KEY" not in str(exc_info.value)
    finally:
        reset_ai_runtime()


async def test_ai_tools_endpoints_fail_closed_when_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "AI_ENGINE_ENABLED", False)
    reset_ai_runtime()
    reset_messaging_runtime()

    checks = [
        ("GET", "/ai-tools/v1/groups/11111111-1111-1111-1111-111111111111", None),
        ("POST", "/ai-tools/v1/agents/org-1-assistant/credential", None),
        ("GET", "/ai-tools/v1/activities/1/public", None),
        ("GET", "/ai-tools/v1/activities/search?q=code", None),
        ("POST", "/ai-tools/v1/users/names", {"subs": ["u-1"]}),
        (
            "POST",
            "/ai-tools/v1/groups/11111111-1111-1111-1111-111111111111/notify-leaders",
            {
                "kind": "escalation",
                "message_id": "11111111-1111-1111-1111-111111111112",
                "summary": "test",
                "idempotency_key": "esc-1",
            },
        ),
    ]
    for method, path, body in checks:
        kwargs = {"json": body} if body is not None else {}
        resp = await client.request(method, path, **kwargs)
        assert resp.status_code == 503, f"{method} {path} returned {resp.status_code}: {resp.text}"
