"""Stdlib + cryptography Ed25519 JWT signing (Core -> AI) and verification (AI -> Core).

Wire compatibility with `campusly-ai-engine`:
    - Core -> AI (`src/campusly_ai/auth/core_tokens.py`):
        Header:  {"alg": "EdDSA", "typ": "JWT", "kid": <kid>}
        Payload: {"iss", "aud": "campusly-ai-v1", "iat", "exp", "jti", "scope", ["actor_id"]}
        Max TTL: 600s, clock skew: +/-5s.
    - AI -> Core (`src/campusly_ai/auth/ai_tokens.py`):
        Header:  {"alg": "EdDSA", "typ": "JWT", "kid": <kid>}
        Payload: {"iss", "aud": "campusly-core-ai-tools-v1", "iat", "exp", "jti", "scope"}
        Max TTL: 300s, clock skew: +/-5s.
"""
from __future__ import annotations

import base64
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
from typing import Any, Optional
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from app.messaging.keyring import KID_RE, load_ed25519_private_key

CORE_TO_AI_AUDIENCE = "campusly-ai-v1"
AI_TO_CORE_AUDIENCE = "campusly-core-ai-tools-v1"

CORE_TO_AI_TTL_MIN_SECONDS = 10
CORE_TO_AI_TTL_MAX_SECONDS = 600
AI_TO_CORE_TTL_MAX_SECONDS = 300
CLOCK_SKEW_LEEWAY_SECONDS = 5

ORG_AGENT_SUB_RE = re.compile(r"^org-([1-9][0-9]*)-assistant$")
PA_AGENT_SUB_RE = re.compile(r"^pa-([A-Za-z0-9._-]{1,124})$")
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def format_org_id(org_id: int) -> str:
    """Format an integer CAMS organization ID for AI Engine (`org-<id>`)."""
    if isinstance(org_id, bool) or not isinstance(org_id, int) or org_id < 1:
        raise ValueError("org_id must be a positive integer")
    return f"org-{org_id}"


def format_org_agent_sub(org_id: int) -> str:
    """Format the canonical multi-room Messaging agent subject for an organization."""
    if isinstance(org_id, bool) or not isinstance(org_id, int) or org_id < 1:
        raise ValueError("org_id must be a positive integer")
    return f"org-{org_id}-assistant"


def parse_org_agent_sub(agent_sub: str) -> Optional[int]:
    """Parse `org-<id>-assistant` into its positive integer organization ID, or None."""
    if not isinstance(agent_sub, str):
        return None
    match = ORG_AGENT_SUB_RE.fullmatch(agent_sub)
    if match is None:
        return None
    return int(match.group(1))


def format_personal_agent_sub(user_id: str) -> str:
    """Format the canonical per-organizer Personal Assistant Messaging agent subject (`pa-<user_id>`)."""
    if not isinstance(user_id, str) or not user_id:
        raise ValueError("user_id must be a non-empty string")
    candidate = f"pa-{user_id}"
    if PA_AGENT_SUB_RE.fullmatch(candidate) is None:
        raise ValueError("user_id cannot form a valid pa-<user_id> agent_sub")
    return candidate


def parse_personal_agent_sub(agent_sub: str) -> Optional[str]:
    """Parse `pa-<user_id>` into its user_id, or None if it does not match."""
    if not isinstance(agent_sub, str):
        return None
    match = PA_AGENT_SUB_RE.fullmatch(agent_sub)
    if match is None:
        return None
    return match.group(1)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    if not segment or not _B64URL_RE.fullmatch(segment):
        raise ValueError("Invalid base64url segment")
    pad = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def _compact_json_bytes(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _load_ed25519_public_key(pem_bytes: bytes) -> Ed25519PublicKey:
    try:
        loaded = serialization.load_pem_public_key(bytes(pem_bytes))
    except Exception as exc:
        raise ValueError("Failed to parse Ed25519 public key PEM") from exc
    if not isinstance(loaded, Ed25519PublicKey):
        raise ValueError(f"Expected Ed25519 public key, got {type(loaded).__name__}")
    return loaded


def load_ai_tools_public_keys(
    *,
    keys_dir: Optional[str] = None,
    keys_json: Optional[str] = None,
) -> dict[str, Ed25519PublicKey]:
    """Load `<kid>.pem` public keys from directory and/or JSON map `{kid: pem}`."""
    keys: dict[str, Ed25519PublicKey] = {}

    if isinstance(keys_dir, str) and keys_dir.strip():
        directory = Path(keys_dir.strip())
        if not directory.exists() or not directory.is_dir():
            raise ValueError(f"AI_TOOLS_PUBLIC_KEYS_DIR does not exist or is not a directory: {directory}")
        for path in sorted(directory.glob("*.pem")):
            kid = path.stem
            if not KID_RE.fullmatch(kid):
                raise ValueError(f"Invalid key identifier filename {path.name!r} in AI_TOOLS_PUBLIC_KEYS_DIR")
            keys[kid] = _load_ed25519_public_key(path.read_bytes())

    if isinstance(keys_json, str) and keys_json.strip():
        try:
            parsed = json.loads(keys_json)
        except Exception as exc:
            raise ValueError("AI_TOOLS_PUBLIC_KEYS_JSON must be valid JSON") from exc
        if not isinstance(parsed, dict):
            raise ValueError("AI_TOOLS_PUBLIC_KEYS_JSON must be a JSON object mapping kid -> PEM")
        for kid, pem_text in parsed.items():
            if not isinstance(kid, str) or not KID_RE.fullmatch(kid):
                raise ValueError(f"Invalid key identifier {kid!r} in AI_TOOLS_PUBLIC_KEYS_JSON")
            if not isinstance(pem_text, str) or not pem_text.strip():
                raise ValueError(f"Empty PEM for kid {kid!r} in AI_TOOLS_PUBLIC_KEYS_JSON")
            keys[kid] = _load_ed25519_public_key(pem_text.encode("utf-8"))

    if not keys:
        raise ValueError("At least one valid Ed25519 public key must be configured for AI_TOOLS verification")
    return keys


def validate_ai_settings(cfg: Any) -> None:
    """Validate all AI_ENGINE_* configuration invariants when AI_ENGINE_ENABLED=True.

    Never echoes secret key material in raised exceptions.
    """
    if not getattr(cfg, "AI_ENGINE_ENABLED", False):
        return

    if not getattr(cfg, "MESSAGING_ENABLED", False):
        raise ValueError("MESSAGING_ENABLED must be True when AI_ENGINE_ENABLED=True")

    http_url = getattr(cfg, "AI_ENGINE_HTTP_URL", "")
    if not isinstance(http_url, str) or not http_url.strip():
        raise ValueError("AI_ENGINE_HTTP_URL must be non-empty when AI_ENGINE_ENABLED=True")

    for field_name in ("AI_CORE_JWT_ISSUER", "AI_TOOLS_JWT_ISSUER"):
        val = getattr(cfg, field_name, "")
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"{field_name} must be non-empty when AI_ENGINE_ENABLED=True")

    kid = getattr(cfg, "AI_CORE_SIGNING_KID", "")
    if not isinstance(kid, str) or not KID_RE.fullmatch(kid):
        raise ValueError("AI_CORE_SIGNING_KID must match ^[A-Za-z0-9._-]{1,128}$ when AI_ENGINE_ENABLED=True")

    ttl = getattr(cfg, "AI_CORE_TOKEN_TTL_SECONDS", 0)
    if not isinstance(ttl, int) or isinstance(ttl, bool) or not (
        CORE_TO_AI_TTL_MIN_SECONDS <= ttl <= CORE_TO_AI_TTL_MAX_SECONDS
    ):
        raise ValueError(
            f"AI_CORE_TOKEN_TTL_SECONDS must be between {CORE_TO_AI_TTL_MIN_SECONDS} and {CORE_TO_AI_TTL_MAX_SECONDS}"
        )

    key_file = getattr(cfg, "AI_CORE_SIGNING_KEY_FILE", None)
    key_pem = getattr(cfg, "AI_CORE_SIGNING_KEY_PEM", None)
    has_file = isinstance(key_file, str) and bool(key_file.strip())
    pem_val = key_pem.get_secret_value() if hasattr(key_pem, "get_secret_value") else key_pem
    has_pem = isinstance(pem_val, str) and bool(pem_val.strip())
    if has_file == has_pem:
        raise ValueError(
            "Exactly one of AI_CORE_SIGNING_KEY_FILE or AI_CORE_SIGNING_KEY_PEM must be set when AI_ENGINE_ENABLED=True"
        )

    pub_dir = getattr(cfg, "AI_TOOLS_PUBLIC_KEYS_DIR", None)
    pub_json = getattr(cfg, "AI_TOOLS_PUBLIC_KEYS_JSON", None)
    has_pub_dir = isinstance(pub_dir, str) and bool(pub_dir.strip())
    has_pub_json = isinstance(pub_json, str) and bool(pub_json.strip())
    if not has_pub_dir and not has_pub_json:
        raise ValueError(
            "At least one of AI_TOOLS_PUBLIC_KEYS_DIR or AI_TOOLS_PUBLIC_KEYS_JSON must be set when AI_ENGINE_ENABLED=True"
        )


class InvalidAIToken(Exception):
    """Raised when an AI -> Core Ed25519 JWT fails verification."""


@dataclass(frozen=True)
class AIToolClaims:
    """Verified claims from an inbound AI -> Core JWT."""

    issuer: str
    scopes: frozenset[str]
    jti: Optional[str] = None


class CoreToAITokenMinter:
    """Ed25519 compact JWS minter for outbound Core -> AI Engine calls (`aud: campusly-ai-v1`)."""

    def __init__(
        self,
        *,
        private_key: Ed25519PrivateKey,
        kid: str,
        issuer: str,
        ttl_seconds: int = 120,
    ) -> None:
        if not isinstance(private_key, Ed25519PrivateKey):
            raise ValueError("private_key must be an Ed25519PrivateKey")
        if not isinstance(kid, str) or not KID_RE.fullmatch(kid):
            raise ValueError("kid must match ^[A-Za-z0-9._-]{1,128}$")
        if not isinstance(issuer, str) or not issuer.strip():
            raise ValueError("issuer must be non-empty")
        if not (CORE_TO_AI_TTL_MIN_SECONDS <= ttl_seconds <= CORE_TO_AI_TTL_MAX_SECONDS):
            raise ValueError(
                f"ttl_seconds must be in {CORE_TO_AI_TTL_MIN_SECONDS}..{CORE_TO_AI_TTL_MAX_SECONDS}"
            )
        self._private_key = private_key
        self._kid = kid
        self._issuer = issuer
        self._ttl_seconds = ttl_seconds
        self._header_b64 = _b64url_encode(
            _compact_json_bytes({"alg": "EdDSA", "typ": "JWT", "kid": self._kid})
        )

    def __repr__(self) -> str:
        return f"CoreToAITokenMinter(kid={self._kid!r}, issuer={self._issuer!r})"

    @property
    def kid(self) -> str:
        return self._kid

    @property
    def issuer(self) -> str:
        return self._issuer

    @classmethod
    def from_settings(cls, cfg: Any) -> "CoreToAITokenMinter":
        validate_ai_settings(cfg)
        if not getattr(cfg, "AI_ENGINE_ENABLED", False):
            raise ValueError("Cannot initialize CoreToAITokenMinter while AI_ENGINE_ENABLED=False")

        key_file = getattr(cfg, "AI_CORE_SIGNING_KEY_FILE", None)
        key_pem = getattr(cfg, "AI_CORE_SIGNING_KEY_PEM", None)
        if isinstance(key_file, str) and key_file.strip():
            path = Path(key_file.strip())
            try:
                pem_bytes = path.read_bytes()
            except OSError as exc:
                raise ValueError(f"Unable to read AI_CORE_SIGNING_KEY_FILE at {path}") from exc
        else:
            pem_str = key_pem.get_secret_value() if hasattr(key_pem, "get_secret_value") else str(key_pem or "")
            pem_bytes = pem_str.encode("utf-8")

        private_key = load_ed25519_private_key(pem_bytes)
        return cls(
            private_key=private_key,
            kid=cfg.AI_CORE_SIGNING_KID,
            issuer=cfg.AI_CORE_JWT_ISSUER,
            ttl_seconds=cfg.AI_CORE_TOKEN_TTL_SECONDS,
        )

    def sign(
        self,
        scopes: str | Iterable[str],
        *,
        actor_id: Optional[str] = None,
        ttl_seconds: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> str:
        """Sign a short-lived Ed25519 JWT for Core -> AI Engine requests."""
        raw_scopes = scopes.split() if isinstance(scopes, str) else list(scopes)
        ordered: list[str] = []
        seen: set[str] = set()
        for tok in raw_scopes:
            if not isinstance(tok, str) or not tok or any(ch.isspace() for ch in tok):
                raise ValueError("Invalid scope token")
            if tok not in seen:
                seen.add(tok)
                ordered.append(tok)
        if not ordered:
            raise ValueError("At least one scope is required")

        effective_ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        if not isinstance(effective_ttl, int) or isinstance(effective_ttl, bool) or not (
            0 < effective_ttl <= CORE_TO_AI_TTL_MAX_SECONDS
        ):
            raise ValueError(f"ttl_seconds must be in 1..{CORE_TO_AI_TTL_MAX_SECONDS}")

        now_sec = int(now.timestamp()) if now is not None else int(time.time())
        payload: dict[str, Any] = {
            "iss": self._issuer,
            "aud": CORE_TO_AI_AUDIENCE,
            "iat": now_sec,
            "exp": now_sec + effective_ttl,
            "jti": uuid.uuid4().hex,
            "scope": " ".join(ordered),
        }
        if actor_id is not None:
            payload["actor_id"] = actor_id

        payload_b64 = _b64url_encode(_compact_json_bytes(payload))
        signing_input = f"{self._header_b64}.{payload_b64}".encode("ascii")
        signature = self._private_key.sign(signing_input)
        return f"{self._header_b64}.{payload_b64}.{_b64url_encode(signature)}"


class AIToCoreTokenVerifier:
    """Ed25519 compact JWS verifier for inbound AI -> Core `/ai-tools/v1/*` requests."""

    def __init__(
        self,
        *,
        keys: Mapping[str, Ed25519PublicKey],
        issuer: str,
    ) -> None:
        if not keys:
            raise ValueError("AIToCoreTokenVerifier requires at least one public key")
        if not isinstance(issuer, str) or not issuer.strip():
            raise ValueError("issuer must be non-empty")
        self._keys = dict(keys)
        self._issuer = issuer

    def __repr__(self) -> str:
        return f"AIToCoreTokenVerifier(issuer={self._issuer!r}, kids={sorted(self._keys)!r})"

    @classmethod
    def from_settings(cls, cfg: Any) -> "AIToCoreTokenVerifier":
        validate_ai_settings(cfg)
        keys = load_ai_tools_public_keys(
            keys_dir=getattr(cfg, "AI_TOOLS_PUBLIC_KEYS_DIR", None),
            keys_json=getattr(cfg, "AI_TOOLS_PUBLIC_KEYS_JSON", None),
        )
        return cls(keys=keys, issuer=cfg.AI_TOOLS_JWT_ISSUER)

    def verify(self, token: str, *, now: Optional[datetime] = None) -> AIToolClaims:
        """Verify an EdDSA AI -> Core JWT; raise InvalidAIToken on any violation."""
        if not isinstance(token, str) or not token:
            raise InvalidAIToken("missing token")

        parts = token.split(".")
        if len(parts) != 3:
            raise InvalidAIToken("malformed token")
        h_b64, p_b64, s_b64 = parts

        try:
            header = json.loads(_b64url_decode(h_b64))
            payload = json.loads(_b64url_decode(p_b64))
            signature = _b64url_decode(s_b64)
        except Exception as exc:
            raise InvalidAIToken("malformed token encoding") from exc

        if not isinstance(header, dict) or not isinstance(payload, dict):
            raise InvalidAIToken("malformed token JSON")

        if header.get("alg") != "EdDSA":
            raise InvalidAIToken("unsupported algorithm")

        kid = header.get("kid")
        if not isinstance(kid, str) or kid not in self._keys:
            raise InvalidAIToken("unknown key id")

        public_key = self._keys[kid]
        try:
            public_key.verify(signature, f"{h_b64}.{p_b64}".encode("ascii"))
        except InvalidSignature as exc:
            raise InvalidAIToken("invalid signature") from exc

        if payload.get("iss") != self._issuer:
            raise InvalidAIToken("invalid issuer")

        aud = payload.get("aud")
        aud_ok = aud == AI_TO_CORE_AUDIENCE or (
            isinstance(aud, list)
            and all(isinstance(item, str) for item in aud)
            and AI_TO_CORE_AUDIENCE in aud
        )
        if not aud_ok:
            raise InvalidAIToken("invalid audience")

        iat = payload.get("iat")
        exp = payload.get("exp")
        if isinstance(iat, bool) or not isinstance(iat, int):
            raise InvalidAIToken("invalid iat")
        if isinstance(exp, bool) or not isinstance(exp, int):
            raise InvalidAIToken("invalid exp")
        if exp <= iat or (exp - iat) > AI_TO_CORE_TTL_MAX_SECONDS:
            raise InvalidAIToken("token lifetime out of bounds")

        now_ts = int(now.timestamp()) if now is not None else int(datetime.now(timezone.utc).timestamp())
        if iat > now_ts + CLOCK_SKEW_LEEWAY_SECONDS:
            raise InvalidAIToken("token issued in the future")
        if exp + CLOCK_SKEW_LEEWAY_SECONDS < now_ts:
            raise InvalidAIToken("token expired")

        raw_scope = payload.get("scope", "")
        if not isinstance(raw_scope, str):
            raise InvalidAIToken("invalid scope claim")
        scopes = frozenset(part for part in raw_scope.split(" ") if part)

        raw_jti = payload.get("jti")
        if raw_jti is not None and not isinstance(raw_jti, str):
            raise InvalidAIToken("invalid jti claim")

        return AIToolClaims(issuer=self._issuer, scopes=scopes, jti=raw_jti)
