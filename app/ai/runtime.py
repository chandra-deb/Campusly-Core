"""AI Engine runtime singleton management (eager lifespan startup + lazy ASGI guard)."""
from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
import threading
from typing import Any, Optional, Tuple

from app.ai.client import AIEngineClient
from app.ai.tokens import AIToCoreTokenVerifier, CoreToAITokenMinter
from app.core.config import settings
from app.exceptions import ServiceUnavailableError

_lock = threading.RLock()
_minter: Optional[CoreToAITokenMinter] = None
_client: Optional[AIEngineClient] = None
_verifier: Optional[AIToCoreTokenVerifier] = None
_config_fingerprint: Optional[Tuple[Any, ...]] = None


def _dir_signature(raw_dir: Optional[str]) -> Optional[Tuple[Tuple[str, int, int], ...]]:
    if not isinstance(raw_dir, str) or not raw_dir.strip():
        return None
    path = Path(raw_dir.strip())
    if not path.exists() or not path.is_dir():
        return ((str(path), -1, -1),)
    entries: list[Tuple[str, int, int]] = []
    for item in sorted(path.glob("*.pem")):
        try:
            st = item.stat()
            entries.append((item.name, st.st_mtime_ns, st.st_size))
        except OSError:
            entries.append((item.name, -1, -1))
    return tuple(entries)


def _compute_fingerprint(cfg: Any) -> Tuple[Any, ...]:
    key_file = getattr(cfg, "AI_CORE_SIGNING_KEY_FILE", None)
    key_pem = getattr(cfg, "AI_CORE_SIGNING_KEY_PEM", None)
    file_sig: Optional[Tuple[str, Optional[int], Optional[int]]] = None
    if isinstance(key_file, str) and key_file.strip():
        path = Path(key_file.strip())
        try:
            st = path.stat()
            file_sig = (str(path), st.st_mtime_ns, st.st_size)
        except OSError:
            file_sig = (str(path), None, None)

    pem_digest: Optional[str] = None
    pem_val = key_pem.get_secret_value() if hasattr(key_pem, "get_secret_value") else key_pem
    if isinstance(pem_val, str) and pem_val.strip():
        pem_digest = hashlib.sha256(pem_val.encode("utf-8")).hexdigest()

    pub_json = getattr(cfg, "AI_TOOLS_PUBLIC_KEYS_JSON", None)
    pub_json_digest = (
        hashlib.sha256(pub_json.encode("utf-8")).hexdigest()
        if isinstance(pub_json, str) and pub_json.strip()
        else None
    )

    return (
        bool(getattr(cfg, "AI_ENGINE_ENABLED", False)),
        bool(getattr(cfg, "MESSAGING_ENABLED", False)),
        getattr(cfg, "AI_ENGINE_HTTP_URL", ""),
        getattr(cfg, "AI_CORE_JWT_ISSUER", ""),
        getattr(cfg, "AI_CORE_SIGNING_KID", ""),
        file_sig,
        pem_digest,
        getattr(cfg, "AI_CORE_TOKEN_TTL_SECONDS", 0),
        getattr(cfg, "AI_TOOLS_JWT_ISSUER", ""),
        _dir_signature(getattr(cfg, "AI_TOOLS_PUBLIC_KEYS_DIR", None)),
        pub_json_digest,
    )


def init_ai_runtime(cfg: Any = None) -> Tuple[CoreToAITokenMinter, AIEngineClient, AIToCoreTokenVerifier]:
    """Validate AI Engine config, load Ed25519 keys, and initialize singletons (fail closed)."""
    global _minter, _client, _verifier, _config_fingerprint
    target_cfg = settings if cfg is None else cfg
    if not getattr(target_cfg, "AI_ENGINE_ENABLED", False):
        raise ValueError("init_ai_runtime called while AI_ENGINE_ENABLED=False")

    minter = CoreToAITokenMinter.from_settings(target_cfg)
    verifier = AIToCoreTokenVerifier.from_settings(target_cfg)
    client = AIEngineClient(
        base_url=target_cfg.AI_ENGINE_HTTP_URL,
        minter=minter,
    )
    fp = _compute_fingerprint(target_cfg)
    with _lock:
        old_client = _client
        _minter = minter
        _client = client
        _verifier = verifier
        _config_fingerprint = fp
    if old_client is not None and old_client is not client:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(old_client.aclose())
        except RuntimeError:
            pass
    return minter, client, verifier


async def close_ai_runtime() -> None:
    """Close shared AI Engine HTTP client and reset singletons."""
    global _minter, _client, _verifier, _config_fingerprint
    with _lock:
        client = _client
        _minter = None
        _client = None
        _verifier = None
        _config_fingerprint = None
    if client is not None:
        await client.aclose()


def reset_ai_runtime() -> None:
    """Synchronously reset AI runtime singletons (test helper)."""
    global _minter, _client, _verifier, _config_fingerprint
    with _lock:
        _minter = None
        _client = None
        _verifier = None
        _config_fingerprint = None


def require_ai_enabled() -> None:
    """Fail closed with 503 when AI_ENGINE_ENABLED=False."""
    if not settings.AI_ENGINE_ENABLED:
        raise ServiceUnavailableError("AI Engine integration is disabled")


def _ensure_initialized() -> Tuple[CoreToAITokenMinter, AIEngineClient, AIToCoreTokenVerifier]:
    require_ai_enabled()
    fp = _compute_fingerprint(settings)
    with _lock:
        if (
            _minter is not None
            and _client is not None
            and _verifier is not None
            and _config_fingerprint == fp
        ):
            return _minter, _client, _verifier
        try:
            return init_ai_runtime(settings)
        except (ValueError, OSError):
            raise ServiceUnavailableError("AI Engine integration is misconfigured") from None


def get_ai_client() -> AIEngineClient:
    """FastAPI dependency returning the shared AIEngineClient."""
    _, client, _ = _ensure_initialized()
    return client


def get_optional_ai_client() -> Optional[AIEngineClient]:
    """Return AIEngineClient when AI_ENGINE_ENABLED=True and valid, else None (non-blocking)."""
    if not settings.AI_ENGINE_ENABLED:
        return None
    try:
        _, client, _ = _ensure_initialized()
        return client
    except ServiceUnavailableError:
        return None


def get_ai_tools_verifier() -> AIToCoreTokenVerifier:
    """FastAPI dependency returning the inbound AI -> Core Ed25519 JWT verifier."""
    _, _, verifier = _ensure_initialized()
    return verifier
