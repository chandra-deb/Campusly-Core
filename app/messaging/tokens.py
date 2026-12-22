"""Stdlib compact JWS Ed25519 credential minter for the Messaging Engine.

Mints RFC 8037 / EdDSA compact JWS credentials matching the Messaging Engine's
identity verifier (`internal/identity/identity.go`):
    - Header:  {"alg": "EdDSA", "typ": "messaging+jwt", "kid": kid}
    - Payload: {"iss", "sub", "aud": ["campusly-messaging-v1"], "app", "kind",
                "scope", "iat", "exp", "jti"}
    - JWS segments use unpadded Base64url encoding.
    - Hard invariant: human tokens NEVER carry `conversations:delete`, `provision`,
      or `members:write`.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
from typing import Any, Iterable, Optional, Sequence
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.messaging.keyring import load_ed25519_private_key

MESSAGING_AUDIENCE = "campusly-messaging-v1"
MESSAGING_TOKEN_TYP = "messaging+jwt"
MESSAGING_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

FORBIDDEN_HUMAN_SCOPES = frozenset(
    {"conversations:delete", "provision", "members:write", "events:consume"}
)
ALLOWED_ENGINE_SCOPES = frozenset(
    {
        "provision",
        "join",
        "leave",
        "members:write",
        "send",
        "history",
        "discover",
        "invites:write",
        "invites:read",
        "members:read",
        "conversations:delete",
    }
)
AGENT_SCOPES = ("events:consume", "history", "send", "members:read")

HUMAN_TTL_MIN_SECONDS = 60
HUMAN_TTL_MAX_SECONDS = 600
AGENT_TTL_MIN_SECONDS = 60
AGENT_TTL_MAX_SECONDS = 600
SERVICE_TTL_MIN_SECONDS = 10
SERVICE_TTL_MAX_SECONDS = 300


def _b64url_encode(data: bytes) -> str:
    """Encode bytes as unpadded URL-safe Base64 (RFC 7515)."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _compact_json_bytes(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def parse_and_validate_human_scopes(scopes: str | Iterable[str]) -> tuple[str, ...]:
    """Parse human scopes and enforce the hard forbidden-scope invariant."""
    if isinstance(scopes, str):
        tokens = tuple(scopes.split())
    else:
        tokens = tuple(scopes)
    if not tokens:
        raise ValueError("Human scopes must not be empty")

    seen: set[str] = set()
    ordered: list[str] = []
    for raw_token in tokens:
        if not isinstance(raw_token, str) or not raw_token or any(ch.isspace() for ch in raw_token):
            raise ValueError("Human scope tokens must be non-empty ASCII words without whitespace")
        if raw_token in FORBIDDEN_HUMAN_SCOPES:
            raise ValueError(f"Scope {raw_token!r} is forbidden on human messaging tokens")
        if raw_token not in ALLOWED_ENGINE_SCOPES:
            raise ValueError(f"Unknown messaging scope {raw_token!r}")
        if raw_token not in seen:
            seen.add(raw_token)
            ordered.append(raw_token)
    return tuple(ordered)


def validate_messaging_settings(cfg: Any) -> None:
    """Validate all MESSAGING_* configuration invariants when MESSAGING_ENABLED=True.

    Never includes secret key material in error messages.
    """
    if not getattr(cfg, "MESSAGING_ENABLED", False):
        return

    for field_name in ("MESSAGING_APP_ID", "MESSAGING_SERVICE_SUB", "MESSAGING_SIGNING_KID"):
        value = getattr(cfg, field_name, "")
        if not isinstance(value, str) or not MESSAGING_IDENTIFIER_RE.fullmatch(value):
            raise ValueError(f"{field_name} must match ^[A-Za-z0-9._-]{{1,128}}$ when MESSAGING_ENABLED=True")

    issuer = getattr(cfg, "MESSAGING_TOKEN_ISSUER", "")
    if not isinstance(issuer, str) or not issuer.strip():
        raise ValueError("MESSAGING_TOKEN_ISSUER must be non-empty when MESSAGING_ENABLED=True")

    for url_field in ("MESSAGING_ENGINE_HTTP_URL", "MESSAGING_PUBLIC_HTTP_URL", "MESSAGING_PUBLIC_WS_URL"):
        url_val = getattr(cfg, url_field, "")
        if not isinstance(url_val, str) or not url_val.strip():
            raise ValueError(f"{url_field} must be non-empty when MESSAGING_ENABLED=True")

    human_ttl = getattr(cfg, "MESSAGING_HUMAN_TOKEN_TTL_SECONDS", 0)
    if not isinstance(human_ttl, int) or isinstance(human_ttl, bool) or not (
        HUMAN_TTL_MIN_SECONDS <= human_ttl <= HUMAN_TTL_MAX_SECONDS
    ):
        raise ValueError(
            f"MESSAGING_HUMAN_TOKEN_TTL_SECONDS must be between {HUMAN_TTL_MIN_SECONDS} and {HUMAN_TTL_MAX_SECONDS}"
        )

    service_ttl = getattr(cfg, "MESSAGING_SERVICE_TOKEN_TTL_SECONDS", 0)
    if not isinstance(service_ttl, int) or isinstance(service_ttl, bool) or not (
        SERVICE_TTL_MIN_SECONDS <= service_ttl <= SERVICE_TTL_MAX_SECONDS
    ):
        raise ValueError(
            f"MESSAGING_SERVICE_TOKEN_TTL_SECONDS must be between {SERVICE_TTL_MIN_SECONDS} and {SERVICE_TTL_MAX_SECONDS}"
        )

    agent_ttl = getattr(cfg, "MESSAGING_AGENT_TOKEN_TTL_SECONDS", AGENT_TTL_MAX_SECONDS)
    if not isinstance(agent_ttl, int) or isinstance(agent_ttl, bool) or not (
        AGENT_TTL_MIN_SECONDS <= agent_ttl <= AGENT_TTL_MAX_SECONDS
    ):
        raise ValueError(
            f"MESSAGING_AGENT_TOKEN_TTL_SECONDS must be between {AGENT_TTL_MIN_SECONDS} and {AGENT_TTL_MAX_SECONDS}"
        )

    key_file = getattr(cfg, "MESSAGING_SIGNING_KEY_FILE", None)
    key_pem = getattr(cfg, "MESSAGING_SIGNING_KEY_PEM", None)
    has_file = isinstance(key_file, str) and bool(key_file.strip())
    pem_value = key_pem.get_secret_value() if hasattr(key_pem, "get_secret_value") else key_pem
    has_pem = isinstance(pem_value, str) and bool(pem_value.strip())
    if has_file == has_pem:
        raise ValueError(
            "Exactly one of MESSAGING_SIGNING_KEY_FILE or MESSAGING_SIGNING_KEY_PEM must be set when MESSAGING_ENABLED=True"
        )

    human_scopes = getattr(cfg, "MESSAGING_HUMAN_SCOPES", "")
    parse_and_validate_human_scopes(human_scopes)


@dataclass(frozen=True)
class MintedToken:
    """A freshly minted compact JWS credential (repr redacts the token string)."""

    token: str
    expires_in: int
    expires_at: datetime
    issued_at: datetime
    sub: str
    kind: str
    scope: str

    def __repr__(self) -> str:
        return (
            f"MintedToken(kind={self.kind!r}, sub={self.sub!r}, "
            f"expires_in={self.expires_in}, scope={self.scope!r})"
        )


class MessagingTokenMinter:
    """Ed25519 compact JWS minter for human and service messaging credentials."""

    def __init__(
        self,
        *,
        private_key: Ed25519PrivateKey,
        kid: str,
        app_id: str,
        issuer: str,
        service_sub: str,
        human_ttl_seconds: int = 600,
        service_ttl_seconds: int = 60,
        agent_ttl_seconds: int = 600,
        human_scopes: str | Sequence[str] = (
            "join send history leave discover invites:write invites:read members:read"
        ),
    ) -> None:
        if not isinstance(private_key, Ed25519PrivateKey):
            raise ValueError("private_key must be an Ed25519PrivateKey")
        for label, val in (("kid", kid), ("app_id", app_id), ("service_sub", service_sub)):
            if not isinstance(val, str) or not MESSAGING_IDENTIFIER_RE.fullmatch(val):
                raise ValueError(f"{label} must match ^[A-Za-z0-9._-]{{1,128}}$")
        if not isinstance(issuer, str) or not issuer.strip():
            raise ValueError("issuer must be non-empty")
        if not (HUMAN_TTL_MIN_SECONDS <= human_ttl_seconds <= HUMAN_TTL_MAX_SECONDS):
            raise ValueError(f"human_ttl_seconds must be in {HUMAN_TTL_MIN_SECONDS}..{HUMAN_TTL_MAX_SECONDS}")
        if not (SERVICE_TTL_MIN_SECONDS <= service_ttl_seconds <= SERVICE_TTL_MAX_SECONDS):
            raise ValueError(f"service_ttl_seconds must be in {SERVICE_TTL_MIN_SECONDS}..{SERVICE_TTL_MAX_SECONDS}")
        if not (AGENT_TTL_MIN_SECONDS <= agent_ttl_seconds <= AGENT_TTL_MAX_SECONDS):
            raise ValueError(f"agent_ttl_seconds must be in {AGENT_TTL_MIN_SECONDS}..{AGENT_TTL_MAX_SECONDS}")

        self._private_key = private_key
        self._kid = kid
        self._app_id = app_id
        self._issuer = issuer
        self._service_sub = service_sub
        self._human_ttl_seconds = human_ttl_seconds
        self._service_ttl_seconds = service_ttl_seconds
        self._agent_ttl_seconds = agent_ttl_seconds
        self._human_scopes = parse_and_validate_human_scopes(human_scopes)
        self._header_b64 = _b64url_encode(
            _compact_json_bytes({"alg": "EdDSA", "typ": MESSAGING_TOKEN_TYP, "kid": self._kid})
        )

    def __repr__(self) -> str:
        return (
            f"MessagingTokenMinter(kid={self._kid!r}, app_id={self._app_id!r}, "
            f"issuer={self._issuer!r}, service_sub={self._service_sub!r})"
        )

    @property
    def kid(self) -> str:
        return self._kid

    @property
    def app_id(self) -> str:
        return self._app_id

    @property
    def issuer(self) -> str:
        return self._issuer

    @property
    def service_sub(self) -> str:
        return self._service_sub

    @classmethod
    def from_settings(cls, cfg: Any) -> "MessagingTokenMinter":
        """Validate settings, load and self-test the Ed25519 private key, and build a minter."""
        validate_messaging_settings(cfg)
        if not getattr(cfg, "MESSAGING_ENABLED", False):
            raise ValueError("Cannot initialize MessagingTokenMinter while MESSAGING_ENABLED=False")

        key_file = getattr(cfg, "MESSAGING_SIGNING_KEY_FILE", None)
        key_pem = getattr(cfg, "MESSAGING_SIGNING_KEY_PEM", None)
        if isinstance(key_file, str) and key_file.strip():
            path = Path(key_file.strip())
            try:
                pem_bytes = path.read_bytes()
            except OSError as exc:
                raise ValueError(f"Unable to read MESSAGING_SIGNING_KEY_FILE at {path}") from exc
        else:
            pem_str = key_pem.get_secret_value() if hasattr(key_pem, "get_secret_value") else str(key_pem or "")
            pem_bytes = pem_str.encode("utf-8")

        private_key = load_ed25519_private_key(pem_bytes)
        return cls(
            private_key=private_key,
            kid=cfg.MESSAGING_SIGNING_KID,
            app_id=cfg.MESSAGING_APP_ID,
            issuer=cfg.MESSAGING_TOKEN_ISSUER,
            service_sub=cfg.MESSAGING_SERVICE_SUB,
            human_ttl_seconds=cfg.MESSAGING_HUMAN_TOKEN_TTL_SECONDS,
            service_ttl_seconds=cfg.MESSAGING_SERVICE_TOKEN_TTL_SECONDS,
            agent_ttl_seconds=getattr(cfg, "MESSAGING_AGENT_TOKEN_TTL_SECONDS", AGENT_TTL_MAX_SECONDS),
            human_scopes=cfg.MESSAGING_HUMAN_SCOPES,
        )

    def _sign_jws(self, *, sub: str, kind: str, scope: str, ttl_seconds: int) -> MintedToken:
        now_sec = int(time.time())
        exp_sec = now_sec + ttl_seconds
        payload = {
            "iss": self._issuer,
            "sub": sub,
            "aud": [MESSAGING_AUDIENCE],
            "app": self._app_id,
            "kind": kind,
            "scope": scope,
            "iat": now_sec,
            "exp": exp_sec,
            "jti": uuid.uuid4().hex,
        }
        payload_b64 = _b64url_encode(_compact_json_bytes(payload))
        signing_input = f"{self._header_b64}.{payload_b64}".encode("ascii")
        signature = self._private_key.sign(signing_input)
        token = f"{self._header_b64}.{payload_b64}.{_b64url_encode(signature)}"
        return MintedToken(
            token=token,
            expires_in=ttl_seconds,
            expires_at=datetime.fromtimestamp(exp_sec, tz=timezone.utc),
            issued_at=datetime.fromtimestamp(now_sec, tz=timezone.utc),
            sub=sub,
            kind=kind,
            scope=scope,
        )

    def mint_human_token(
        self,
        user_id: str,
        scopes: Optional[str | Iterable[str]] = None,
        *,
        ttl_seconds: Optional[int] = None,
    ) -> MintedToken:
        """Mint a human compact JWS token, strictly forbidding privileged service/delete scopes."""
        if not isinstance(user_id, str) or not MESSAGING_IDENTIFIER_RE.fullmatch(user_id):
            raise ValueError("user_id must match ^[A-Za-z0-9._-]{1,128}$")

        effective_ttl = self._human_ttl_seconds if ttl_seconds is None else ttl_seconds
        if not isinstance(effective_ttl, int) or isinstance(effective_ttl, bool) or not (
            0 < effective_ttl <= HUMAN_TTL_MAX_SECONDS
        ):
            raise ValueError(f"Human token TTL must satisfy 0 < ttl <= {HUMAN_TTL_MAX_SECONDS}")

        resolved_scopes = self._human_scopes if scopes is None else parse_and_validate_human_scopes(scopes)
        # Belt-and-suspenders hard check even on pre-validated defaults.
        for scope in resolved_scopes:
            if scope in FORBIDDEN_HUMAN_SCOPES:
                raise ValueError(f"Scope {scope!r} is forbidden on human messaging tokens")

        return self._sign_jws(
            sub=user_id,
            kind="human",
            scope=" ".join(resolved_scopes),
            ttl_seconds=effective_ttl,
        )

    def mint_service_token(
        self,
        scope: str,
        *,
        ttl_seconds: Optional[int] = None,
    ) -> MintedToken:
        """Mint a fresh single-scope service compact JWS token (never cached or logged)."""
        if not isinstance(scope, str) or not scope or any(ch.isspace() for ch in scope):
            raise ValueError("Service token requires a single non-empty scope without whitespace")
        if scope not in ALLOWED_ENGINE_SCOPES:
            raise ValueError(f"Unknown messaging service scope {scope!r}")

        effective_ttl = self._service_ttl_seconds if ttl_seconds is None else ttl_seconds
        if not isinstance(effective_ttl, int) or isinstance(effective_ttl, bool) or not (
            0 < effective_ttl <= HUMAN_TTL_MAX_SECONDS
        ):
            raise ValueError(f"Service token TTL must satisfy 0 < ttl <= {HUMAN_TTL_MAX_SECONDS}")

        return self._sign_jws(
            sub=self._service_sub,
            kind="service",
            scope=scope,
            ttl_seconds=effective_ttl,
        )

    def mint_agent_token(
        self,
        agent_sub: str,
        *,
        ttl_seconds: Optional[int] = None,
    ) -> MintedToken:
        """Mint a short-lived Ed25519 Messaging Schema v6 agent credential."""
        if not isinstance(agent_sub, str) or not MESSAGING_IDENTIFIER_RE.fullmatch(agent_sub):
            raise ValueError("agent_sub must match ^[A-Za-z0-9._-]{1,128}$")

        effective_ttl = self._agent_ttl_seconds if ttl_seconds is None else ttl_seconds
        if not isinstance(effective_ttl, int) or isinstance(effective_ttl, bool) or not (
            0 < effective_ttl <= AGENT_TTL_MAX_SECONDS
        ):
            raise ValueError(f"Agent token TTL must satisfy 0 < ttl <= {AGENT_TTL_MAX_SECONDS}")

        return self._sign_jws(
            sub=agent_sub,
            kind="agent",
            scope=" ".join(AGENT_SCOPES),
            ttl_seconds=effective_ttl,
        )
