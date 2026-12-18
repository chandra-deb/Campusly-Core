"""Firebase Cloud Messaging (FCM HTTP v1) sender.

Credentials come from a Google service-account JSON file referenced by
``settings.FCM_SERVICE_ACCOUNT_FILE``; no private keys live in this repository.
Sending is disabled by default (``FCM_ENABLED=false``). Every failure is logged
and returned as a result object; this module never raises to callers.

Android delivery uses data-only FCM messages so the native service displays the
notification exactly once and can route taps itself (including cold start).
"""

from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import time
from typing import Any, Sequence

import httpx
from jose import jwt

from app.core.config import settings

logger = logging.getLogger(__name__)

FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_ACCESS_TOKEN_MARGIN_SEC = 60
_MAX_TITLE_LENGTH = 100
_MAX_BODY_LENGTH = 500

_credentials_cache: dict[str, dict[str, Any]] = {}
_oauth_token_cache: dict[tuple[str, str], tuple[str, float]] = {}


@dataclass
class FcmSendSummary:
    requested: int
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    invalid_tokens: list[str] = field(default_factory=list)


def reset_fcm_cache() -> None:
    """Clear cached credentials/access tokens (used by tests)."""
    _credentials_cache.clear()
    _oauth_token_cache.clear()


def _truncate(value: str, limit: int) -> str:
    text = str(value).strip()
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _mask_token(token: str) -> str:
    if len(token) <= 12:
        return "***"
    return f"{token[:6]}...{token[-4:]}"


def _load_service_account() -> dict[str, Any]:
    path_value = (settings.FCM_SERVICE_ACCOUNT_FILE or "").strip()
    if not path_value:
        raise ValueError("FCM_SERVICE_ACCOUNT_FILE is not configured")
    if path_value in _credentials_cache:
        return _credentials_cache[path_value]

    path = Path(path_value)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError("FCM service-account file was not found") from exc
    except (OSError, ValueError) as exc:
        raise ValueError("FCM service-account file is unreadable or invalid JSON") from exc

    if not isinstance(data, dict) or data.get("type") != "service_account":
        raise ValueError("FCM credentials must be a service_account JSON object")
    for field_name in ("client_email", "private_key", "project_id"):
        if not isinstance(data.get(field_name), str) or not data[field_name].strip():
            raise ValueError(f"FCM service account is missing {field_name}")

    _credentials_cache[path_value] = data
    return data


def _build_assertion(credentials: dict[str, Any], audience: str) -> str:
    now = int(time.time())
    claims = {
        "iss": credentials["client_email"],
        "scope": FCM_SCOPE,
        "aud": audience,
        "iat": now,
        "exp": now + 3600,
    }
    headers: dict[str, str] = {}
    if credentials.get("private_key_id"):
        headers["kid"] = str(credentials["private_key_id"])
    return jwt.encode(
        claims,
        credentials["private_key"],
        algorithm="RS256",
        headers=headers,
    )


def _token_url() -> str:
    return (
        (settings.FCM_OAUTH_TOKEN_URL or "").strip()
        or "https://oauth2.googleapis.com/token"
    )


async def _get_access_token(
    client: httpx.AsyncClient,
    credentials: dict[str, Any],
) -> str | None:
    token_url = _token_url()
    cache_key = (settings.FCM_SERVICE_ACCOUNT_FILE.strip(), token_url)
    now = time.time()
    cached = _oauth_token_cache.get(cache_key)
    if cached and cached[1] > now:
        return cached[0]

    try:
        assertion = _build_assertion(credentials, token_url)
    except Exception as exc:
        logger.error("Failed to sign FCM service-account assertion: %s", exc)
        return None

    try:
        response = await client.post(
            token_url,
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    except httpx.TimeoutException:
        logger.error("Timeout requesting FCM OAuth access token")
        return None
    except Exception as exc:
        logger.error("Failed to request FCM OAuth access token: %s", exc)
        return None

    if not response.is_success:
        logger.error(
            "FCM OAuth token request failed: status=%s body=%s",
            response.status_code,
            response.text[:500],
        )
        return None

    try:
        payload = response.json()
        access_token = str(payload["access_token"])
        expires_in = int(payload.get("expires_in", 3600))
    except (ValueError, KeyError, TypeError):
        logger.error("FCM OAuth token response was malformed")
        return None

    expiry = now + max(0, expires_in - _ACCESS_TOKEN_MARGIN_SEC)
    _oauth_token_cache[cache_key] = (access_token, expiry)
    return access_token


def _is_invalid_token_response(response: httpx.Response) -> bool:
    """Classify FCM errors that mean this registration token is dead/mismatched."""
    try:
        payload = response.json()
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return False

    details = error.get("details")
    error_codes: set[str] = set()
    if isinstance(details, list):
        for detail in details:
            if isinstance(detail, dict) and detail.get("errorCode"):
                error_codes.add(str(detail["errorCode"]).upper())

    status = str(error.get("status") or "").upper()
    message = str(error.get("message") or "").lower()

    if error_codes & {"UNREGISTERED", "SENDER_ID_MISMATCH"}:
        return True
    if status in {"UNREGISTERED", "SENDER_ID_MISMATCH"}:
        return True
    if response.status_code == 400 and (
        "registration token" in message
        or "not a valid fcm registration token" in message
    ):
        return True
    if response.status_code == 404 and "unregistered" in message:
        return True
    return False


def _build_message_data(
    *,
    title: str,
    body: str,
    data: dict[str, Any] | None,
) -> dict[str, str]:
    payload_data = {
        str(key): str(value)
        for key, value in (data or {}).items()
        if value is not None
    }
    payload_data["title"] = _truncate(title, _MAX_TITLE_LENGTH)
    payload_data["body"] = _truncate(body, _MAX_BODY_LENGTH)
    return payload_data


async def send_fcm_notification(
    tokens: Sequence[str],
    *,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> FcmSendSummary:
    """Send one data-only FCM HTTP v1 message to each registration token.

    Returns counts and the list of tokens FCM reported as invalid/unregistered
    so callers can clean them from storage. Never raises.
    """
    token_list = [str(token).strip() for token in tokens if str(token).strip()]
    summary = FcmSendSummary(requested=len(token_list))
    if not token_list:
        return summary

    if not settings.FCM_ENABLED:
        logger.info("FCM disabled; push not sent to %s device(s)", len(token_list))
        summary.skipped = len(token_list)
        return summary

    try:
        credentials = _load_service_account()
    except ValueError as exc:
        logger.error("FCM credentials unavailable: %s", exc)
        summary.failed = len(token_list)
        return summary

    project_id = (
        (settings.FCM_PROJECT_ID or "").strip()
        or str(credentials.get("project_id") or "").strip()
    )
    if not project_id:
        logger.error("FCM project id is not configured")
        summary.failed = len(token_list)
        return summary

    payload_data = _build_message_data(title=title, body=body, data=data)
    url = f"{settings.FCM_API_BASE_URL.rstrip('/')}/v1/projects/{project_id}/messages:send"

    try:
        async with httpx.AsyncClient(timeout=settings.FCM_REQUEST_TIMEOUT_SEC) as client:
            access_token = await _get_access_token(client, credentials)
            if not access_token:
                summary.failed = len(token_list)
                return summary

            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            }
            for token in token_list:
                message = {
                    "message": {
                        "token": token,
                        "data": payload_data,
                        "android": {"priority": "HIGH"},
                    }
                }
                try:
                    response = await client.post(url, json=message, headers=headers)
                except httpx.TimeoutException:
                    summary.failed += 1
                    logger.error(
                        "Timeout sending FCM push to %s", _mask_token(token)
                    )
                    continue
                except Exception as exc:
                    summary.failed += 1
                    logger.error(
                        "Unexpected error sending FCM push to %s: %s",
                        _mask_token(token),
                        exc,
                    )
                    continue

                if response.is_success:
                    summary.sent += 1
                    logger.info("FCM push accepted for %s", _mask_token(token))
                    continue
                if _is_invalid_token_response(response):
                    summary.invalid_tokens.append(token)
                    summary.failed += 1
                    logger.warning(
                        "FCM token invalid/unregistered for %s: status=%s",
                        _mask_token(token),
                        response.status_code,
                    )
                    continue

                summary.failed += 1
                logger.error(
                    "FCM push failed for %s: status=%s body=%s",
                    _mask_token(token),
                    response.status_code,
                    response.text[:500],
                )
    except Exception as exc:
        logger.error("Unexpected FCM sender error: %s", exc)
        summary.failed = max(summary.failed, summary.requested - summary.sent)

    return summary
