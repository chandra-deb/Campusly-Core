"""Messaging runtime singleton management (eager lifespan startup + lazy ASGI guard)."""
from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Any, Optional, Tuple

from app.core.config import settings
from app.exceptions import ServiceUnavailableError
from app.messaging.engine_client import MessagingEngineClient
from app.messaging.tokens import MessagingTokenMinter

_minter: Optional[MessagingTokenMinter] = None
_engine_client: Optional[MessagingEngineClient] = None
_config_fingerprint: Optional[Tuple[Any, ...]] = None


def _compute_fingerprint(cfg: Any) -> Tuple[Any, ...]:
    """Compute a secret-safe configuration fingerprint to detect test monkeypatching."""
    key_file = getattr(cfg, "MESSAGING_SIGNING_KEY_FILE", None)
    key_pem = getattr(cfg, "MESSAGING_SIGNING_KEY_PEM", None)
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

    return (
        bool(getattr(cfg, "MESSAGING_ENABLED", False)),
        getattr(cfg, "MESSAGING_APP_ID", ""),
        getattr(cfg, "MESSAGING_TOKEN_ISSUER", ""),
        getattr(cfg, "MESSAGING_SERVICE_SUB", ""),
        getattr(cfg, "MESSAGING_ENGINE_HTTP_URL", ""),
        getattr(cfg, "MESSAGING_PUBLIC_HTTP_URL", ""),
        getattr(cfg, "MESSAGING_PUBLIC_WS_URL", ""),
        getattr(cfg, "MESSAGING_SIGNING_KID", ""),
        file_sig,
        pem_digest,
        getattr(cfg, "MESSAGING_HUMAN_TOKEN_TTL_SECONDS", 0),
        getattr(cfg, "MESSAGING_SERVICE_TOKEN_TTL_SECONDS", 0),
        getattr(cfg, "MESSAGING_AGENT_TOKEN_TTL_SECONDS", 0),
        getattr(cfg, "MESSAGING_HUMAN_SCOPES", ""),
    )


def init_messaging_runtime(cfg: Any = None) -> Tuple[MessagingTokenMinter, MessagingEngineClient]:
    """Eagerly validate messaging config, load & self-test signing key, and initialize singletons.

    Called during FastAPI lifespan startup when MESSAGING_ENABLED=True (fail closed).
    """
    global _minter, _engine_client, _config_fingerprint
    target_cfg = settings if cfg is None else cfg
    if not getattr(target_cfg, "MESSAGING_ENABLED", False):
        raise ValueError("init_messaging_runtime called while MESSAGING_ENABLED=False")

    minter = MessagingTokenMinter.from_settings(target_cfg)
    client = MessagingEngineClient(
        base_url=target_cfg.MESSAGING_ENGINE_HTTP_URL,
        minter=minter,
    )
    old_client = _engine_client
    _minter = minter
    _engine_client = client
    _config_fingerprint = _compute_fingerprint(target_cfg)
    if old_client is not None and old_client is not client:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(old_client.aclose())
        except RuntimeError:
            pass
    return minter, client


async def close_messaging_runtime() -> None:
    """Close shared Engine HTTP client and reset runtime singletons."""
    global _minter, _engine_client, _config_fingerprint
    client = _engine_client
    _minter = None
    _engine_client = None
    _config_fingerprint = None
    if client is not None:
        await client.aclose()


def reset_messaging_runtime() -> None:
    """Synchronously reset runtime singletons (convenience helper for tests)."""
    global _minter, _engine_client, _config_fingerprint
    _minter = None
    _engine_client = None
    _config_fingerprint = None


def require_messaging_enabled() -> None:
    """Fail closed with 503 ServiceUnavailableError when MESSAGING_ENABLED=False."""
    if not settings.MESSAGING_ENABLED:
        raise ServiceUnavailableError("Messaging is disabled")


def _ensure_initialized() -> Tuple[MessagingTokenMinter, MessagingEngineClient]:
    """Lazy fail-closed singleton guard for requests when lifespan is bypassed (e.g. ASGI tests)."""
    require_messaging_enabled()
    fp = _compute_fingerprint(settings)
    if _minter is not None and _engine_client is not None and _config_fingerprint == fp:
        return _minter, _engine_client
    try:
        return init_messaging_runtime(settings)
    except (ValueError, OSError):
        raise ServiceUnavailableError("Messaging service is misconfigured") from None


def get_messaging_minter() -> MessagingTokenMinter:
    """FastAPI dependency returning the validated Ed25519 token minter."""
    minter, _ = _ensure_initialized()
    return minter


def get_engine_client() -> MessagingEngineClient:
    """FastAPI dependency returning the shared MessagingEngineClient."""
    _, client = _ensure_initialized()
    return client
