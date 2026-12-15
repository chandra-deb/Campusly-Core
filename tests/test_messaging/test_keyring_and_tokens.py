"""Tests for Ed25519 keyring CLI, stdlib compact JWS minter, and fail-closed settings."""
from __future__ import annotations

import base64
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from pydantic import SecretStr
import pytest

from app.core.config import Settings, settings
from app.messaging.keyring import (
    export_public_json,
    generate_keypair,
    load_ed25519_private_key,
    public_key_standard_b64,
    serialize_private_key_pkcs8_pem,
)
from app.messaging.runtime import init_messaging_runtime, reset_messaging_runtime
from app.messaging.tokens import (
    FORBIDDEN_HUMAN_SCOPES,
    MESSAGING_AUDIENCE,
    MessagingTokenMinter,
    validate_messaging_settings,
)

ROOT = Path(__file__).resolve().parents[2]


def _b64url_decode(segment: str) -> bytes:
    assert "=" not in segment
    assert "+" not in segment
    assert "/" not in segment
    pad = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def test_keyring_cli_generate_merge_and_retire(tmp_path: Path):
    priv1 = tmp_path / "keys" / "k1.pem"
    priv2 = tmp_path / "keys" / "k2.pem"
    pub_json = tmp_path / "keys" / "public.json"

    # Generate kid-1 via CLI
    res1 = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.messaging.keyring",
            "generate",
            "--kid",
            "cams-k1",
            "--private-out",
            str(priv1),
            "--public-json",
            str(pub_json),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "cams-k1" in res1.stdout
    assert stat.S_IMODE(os.stat(priv1).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(pub_json).st_mode) == 0o644

    data1 = json.loads(pub_json.read_text(encoding="utf-8"))
    assert list(data1.keys()) == ["cams-k1"]
    # Standard Base64 (matching Go base64.StdEncoding) -> 32-byte raw key (44 chars with '=' padding)
    assert len(data1["cams-k1"]) == 44 and data1["cams-k1"].endswith("=")
    raw1 = base64.b64decode(data1["cams-k1"].encode("ascii"), validate=True)
    assert len(raw1) == 32

    # Generate kid-2 into the SAME public.json -> merges instead of overwriting!
    subprocess.run(
        [
            sys.executable,
            "-m",
            "app.messaging.keyring",
            "generate",
            "--kid",
            "cams-k2",
            "--private-out",
            str(priv2),
            "--public-json",
            str(pub_json),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    data2 = json.loads(pub_json.read_text(encoding="utf-8"))
    assert set(data2.keys()) == {"cams-k1", "cams-k2"}
    assert data2["cams-k1"] == data1["cams-k1"]
    assert stat.S_IMODE(os.stat(priv2).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(pub_json).st_mode) == 0o644

    # Retire kid-1 while re-exporting kid-2 via public-json subcommand
    subprocess.run(
        [
            sys.executable,
            "-m",
            "app.messaging.keyring",
            "public-json",
            "--kid",
            "cams-k2",
            "--private-in",
            str(priv2),
            "--public-json",
            str(pub_json),
            "--retire-kid",
            "cams-k1",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    data3 = json.loads(pub_json.read_text(encoding="utf-8"))
    assert list(data3.keys()) == ["cams-k2"]
    assert data3["cams-k2"] == data2["cams-k2"]

    # Retiring the active kid being exported must fail
    with pytest.raises(ValueError, match="Cannot retire active kid"):
        export_public_json(
            kid="cams-k2",
            private_in=priv2,
            public_json_path=pub_json,
            retire_kids=["cams-k2"],
        )


def test_compact_jws_signature_jti_uniqueness_and_scope_invariants(tmp_path: Path):
    priv_path = tmp_path / "k1.pem"
    pub_json = tmp_path / "public.json"
    keyring = generate_keypair(kid="k-test-1", private_out=priv_path, public_json_path=pub_json)

    private_key = load_ed25519_private_key(priv_path.read_bytes())
    pub_raw = base64.b64decode(keyring["k-test-1"].encode("ascii"), validate=True)
    public_key = Ed25519PublicKey.from_public_bytes(pub_raw)

    minter = MessagingTokenMinter(
        private_key=private_key,
        kid="k-test-1",
        app_id="campusly",
        issuer="campusly-core-local",
        service_sub="cams-core",
        human_ttl_seconds=600,
        service_ttl_seconds=60,
    )

    # Sub-second refresh collision guard: two tokens minted back-to-back must differ via jti.
    t1 = minter.mint_human_token(user_id="11111111-1111-1111-1111-111111111111")
    t2 = minter.mint_human_token(user_id="11111111-1111-1111-1111-111111111111")
    assert t1.token != t2.token

    h1_b64, p1_b64, s1_b64 = t1.token.split(".")
    header = json.loads(_b64url_decode(h1_b64))
    payload1 = json.loads(_b64url_decode(p1_b64))
    payload2 = json.loads(_b64url_decode(t2.token.split(".")[1]))

    assert header == {"alg": "EdDSA", "typ": "messaging+jwt", "kid": "k-test-1"}
    assert payload1["iss"] == "campusly-core-local"
    assert payload1["sub"] == "11111111-1111-1111-1111-111111111111"
    assert payload1["aud"] == [MESSAGING_AUDIENCE]
    assert payload1["app"] == "campusly"
    assert payload1["kind"] == "human"
    assert payload1["exp"] - payload1["iat"] == 600
    assert payload1["jti"] != payload2["jti"]

    # Verify Ed25519 signature over ASCII "<header>.<payload>"
    public_key.verify(_b64url_decode(s1_b64), f"{h1_b64}.{p1_b64}".encode("ascii"))

    # Human tokens NEVER carry forbidden scopes
    for forbidden in FORBIDDEN_HUMAN_SCOPES:
        with pytest.raises(ValueError, match="forbidden"):
            minter.mint_human_token(user_id="user-1", scopes=f"send {forbidden}")

    # TTL guard on human token
    with pytest.raises(ValueError, match="TTL"):
        minter.mint_human_token(user_id="user-1", ttl_seconds=601)
    with pytest.raises(ValueError, match="TTL"):
        minter.mint_human_token(user_id="user-1", ttl_seconds=0)

    # Service token: fresh, single-scope, kind="service", sub=service_sub
    svc = minter.mint_service_token("provision")
    sh_b64, sp_b64, ss_b64 = svc.token.split(".")
    svc_payload = json.loads(_b64url_decode(sp_b64))
    assert svc_payload["kind"] == "service"
    assert svc_payload["sub"] == "cams-core"
    assert svc_payload["scope"] == "provision"
    assert svc_payload["exp"] - svc_payload["iat"] == 60
    public_key.verify(_b64url_decode(ss_b64), f"{sh_b64}.{sp_b64}".encode("ascii"))

    # Service token rejects multiple scopes
    with pytest.raises(ValueError, match="single non-empty scope"):
        minter.mint_service_token("provision members:write")

    # Never leak key material or raw tokens in __repr__
    pem_text = priv_path.read_text(encoding="utf-8")
    assert "PRIVATE KEY" not in repr(minter)
    assert pem_text[:20] not in repr(minter)
    assert t1.token not in repr(t1)
    assert svc.token not in repr(svc)


def test_fail_closed_settings_validation_and_non_ed25519_rejection(tmp_path: Path):
    priv = Ed25519PrivateKey.generate()
    pem_str = serialize_private_key_pkcs8_pem(priv).decode("utf-8")
    key_file = tmp_path / "ed25519.pem"
    key_file.write_text(pem_str, encoding="utf-8")

    base_kwargs = {
        "MESSAGING_ENABLED": True,
        "MESSAGING_APP_ID": "campusly",
        "MESSAGING_TOKEN_ISSUER": "campusly-core-local",
        "MESSAGING_SERVICE_SUB": "cams-core",
        "MESSAGING_SIGNING_KID": "k1",
        "MESSAGING_SIGNING_KEY_FILE": str(key_file),
        "MESSAGING_SIGNING_KEY_PEM": None,
        "MESSAGING_HUMAN_TOKEN_TTL_SECONDS": 600,
        "MESSAGING_SERVICE_TOKEN_TTL_SECONDS": 60,
    }

    # Valid config passes
    cfg = Settings(**base_kwargs)
    validate_messaging_settings(cfg)
    minter = MessagingTokenMinter.from_settings(cfg)
    assert minter.kid == "k1"

    # Exclusive key source: neither set -> fails
    with pytest.raises(ValueError, match="Exactly one"):
        Settings(**{**base_kwargs, "MESSAGING_SIGNING_KEY_FILE": None, "MESSAGING_SIGNING_KEY_PEM": None})

    # Exclusive key source: both set -> fails
    with pytest.raises(ValueError, match="Exactly one"):
        Settings(**{**base_kwargs, "MESSAGING_SIGNING_KEY_PEM": SecretStr(pem_str)})

    # Bad regex on APP_ID / SERVICE_SUB / SIGNING_KID
    for field in ("MESSAGING_APP_ID", "MESSAGING_SERVICE_SUB", "MESSAGING_SIGNING_KID"):
        with pytest.raises(ValueError, match=field):
            Settings(**{**base_kwargs, field: "invalid space!"})

    # Blank issuer
    with pytest.raises(ValueError, match="MESSAGING_TOKEN_ISSUER"):
        Settings(**{**base_kwargs, "MESSAGING_TOKEN_ISSUER": "   "})

    # TTL bounds
    with pytest.raises(ValueError, match="MESSAGING_HUMAN_TOKEN_TTL_SECONDS"):
        Settings(**{**base_kwargs, "MESSAGING_HUMAN_TOKEN_TTL_SECONDS": 59})
    with pytest.raises(ValueError, match="MESSAGING_HUMAN_TOKEN_TTL_SECONDS"):
        Settings(**{**base_kwargs, "MESSAGING_HUMAN_TOKEN_TTL_SECONDS": 601})
    with pytest.raises(ValueError, match="MESSAGING_SERVICE_TOKEN_TTL_SECONDS"):
        Settings(**{**base_kwargs, "MESSAGING_SERVICE_TOKEN_TTL_SECONDS": 9})
    with pytest.raises(ValueError, match="MESSAGING_SERVICE_TOKEN_TTL_SECONDS"):
        Settings(**{**base_kwargs, "MESSAGING_SERVICE_TOKEN_TTL_SECONDS": 301})

    # Forbidden human scopes rejected at config validation
    for forbidden in FORBIDDEN_HUMAN_SCOPES:
        with pytest.raises(ValueError, match="forbidden"):
            Settings(**{**base_kwargs, "MESSAGING_HUMAN_SCOPES": f"send history {forbidden}"})

    # RSA key rejected cleanly without echoing PEM contents
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    rsa_pem = rsa_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    with pytest.raises(ValueError, match="must be Ed25519") as exc_info:
        load_ed25519_private_key(rsa_pem)
    assert "BEGIN PRIVATE KEY" not in str(exc_info.value)

    # Bad PEM in SecretStr fails closed on init_messaging_runtime without leaking secret
    bad_cfg = Settings(
        **{
            **base_kwargs,
            "MESSAGING_SIGNING_KEY_FILE": None,
            "MESSAGING_SIGNING_KEY_PEM": SecretStr("SUPER-SECRET-GARBAGE-PEM"),
        }
    )
    try:
        with pytest.raises(ValueError) as exc_info2:
            init_messaging_runtime(bad_cfg)
        assert "SUPER-SECRET-GARBAGE-PEM" not in str(exc_info2.value)
    finally:
        reset_messaging_runtime()


async def test_all_messaging_endpoints_fail_closed_when_disabled(client, student_token, monkeypatch):
    monkeypatch.setattr(settings, "MESSAGING_ENABLED", False)
    reset_messaging_runtime()
    headers = {"Authorization": f"Bearer {student_token}"}

    checks = [
        ("POST", "/api/messaging/token", None),
        ("POST", "/api/messaging/dms", {"peer_user_id": "some-id"}),
        ("POST", "/api/messaging/groups", {"name": "Test"}),
        ("POST", "/api/messaging/groups/resolve", {"conversation_ids": []}),
        ("GET", "/api/messaging/groups/11111111-1111-1111-1111-111111111111", None),
        ("DELETE", "/api/messaging/groups/11111111-1111-1111-1111-111111111111", None),
        (
            "POST",
            "/api/messaging/groups/11111111-1111-1111-1111-111111111111/members/role",
            {"user_id": "u", "role": "manager"},
        ),
        ("POST", "/api/messaging/groups/11111111-1111-1111-1111-111111111111/invites", {}),
        ("POST", "/api/messaging/groups/11111111-1111-1111-1111-111111111111/invites/revoke", None),
        ("GET", "/api/messaging/invites/ABCDEFGHJKMN", None),
        ("POST", "/api/messaging/invites/ABCDEFGHJKMN/redeem", None),
        ("POST", "/api/messaging/principals/resolve", {"ids": []}),
        ("GET", "/api/messaging/principals/search?q=test", None),
    ]
    for method, path, payload in checks:
        kwargs = {"headers": headers}
        if payload is not None:
            kwargs["json"] = payload
        resp = await client.request(method, path, **kwargs)
        assert resp.status_code == 503, f"{method} {path} returned {resp.status_code}: {resp.text}"
        assert resp.json()["message"] == "Messaging is disabled"


async def test_lifespan_fails_closed_when_messaging_enabled_with_invalid_config(monkeypatch):
    from app.main import app, lifespan

    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KID", "bad kid with spaces")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KEY_FILE", None)
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KEY_PEM", None)
    reset_messaging_runtime()

    try:
        with pytest.raises(ValueError, match="MESSAGING_SIGNING_KID"):
            async with lifespan(app):
                pass
    finally:
        reset_messaging_runtime()

