"""
Webpushr service — low-level browser push provider integration.

This module only knows HOW to send one push (provider details, payload,
response handling). It does NOT decide WHEN or WHOM — that lives in
`notification_service.py`.

A push is addressed to a CAMS user through a stable custom attribute that the
frontend tags once after login:

    webpushr('attributes', {"cams_user_id": "<cams user id>"})

Then a send is one call to `/notification/send/attribute` with that pair. The
recipient list comes from our own DB at send time, so there is no stale
targeting data to maintain.

Behaviour:
- `WEBPUSHR_ENABLED=false` (default): the payload is logged, nothing is sent.
- Enabled without credentials: an error is logged, nothing is sent.
- Failures never raise; `send_push_to_user` returns False so callers can't be
  broken by a provider outage.

Note on the provider's 1 request/second API limit: at current volume we do not
pace calls. A `rate_limit` failure is logged like any other failure and the
notification is simply not delivered — no retry/queue machinery for the MVP.
"""
import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

# Webpushr character limits (docs: "Send Push to All Subscribers").
_MAX_TITLE_LENGTH = 100
_MAX_MESSAGE_LENGTH = 255
_MAX_URL_LENGTH = 255


def _truncate(value: str, limit: int) -> str:
    """Keep payloads inside Webpushr's character limits."""
    text = str(value).strip()
    return text if len(text) <= limit else text[:limit]


async def send_push_to_user(
    user_id: str,
    title: str,
    message: str,
    target_url: str,
) -> bool:
    """
    Send one browser push notification to the CAMS user with `user_id`.

    `user_id` must be the value the frontend tagged in the Webpushr custom
    attribute (by default `cams_user_id`) — i.e. the CAMS User.id.

    Returns True only when Webpushr's JSON body says `status == "success"`.
    Returns False when disabled, unconfigured, throttled, or failed. Never
    raises.
    """
    if not user_id:
        logger.warning("Webpushr push skipped: empty user id")
        return False

    title = _truncate(title, _MAX_TITLE_LENGTH)
    message = _truncate(message, _MAX_MESSAGE_LENGTH)
    target_url = _truncate(target_url, _MAX_URL_LENGTH)

    payload = {
        "title": title,
        "message": message,
        "target_url": target_url,
        "name": "CAMS",
        settings.WEBPUSHR_USER_ID_ATTRIBUTE: str(user_id),
    }

    if not settings.WEBPUSHR_ENABLED:
        logger.info(
            "Webpushr disabled. PUSH NOT sent.\n"
            f"  User: {user_id}\n"
            f"  Title: {title}\n"
            f"  Message: {message}\n"
            f"  Target: {target_url}"
        )
        return False

    if not settings.WEBPUSHR_KEY or not settings.WEBPUSHR_AUTH_TOKEN:
        logger.error(
            "WEBPUSHR_ENABLED is true but WEBPUSHR_KEY / WEBPUSHR_AUTH_TOKEN "
            f"is empty. PUSH NOT sent to user {user_id}."
        )
        return False

    url = f"{settings.WEBPUSHR_BASE_URL.rstrip('/')}/notification/send/attribute"
    headers = {
        "webpushrKey": settings.WEBPUSHR_KEY,
        "webpushrAuthToken": settings.WEBPUSHR_AUTH_TOKEN,
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(url, json=payload, headers=headers)

        # Webpushr returns HTTP 200 with {"status": "failure", "type": ...}
        # for many errors, so the body — not just the status code — decides.
        try:
            result = response.json()
        except ValueError:
            result = None

        success = (
            response.is_success
            and isinstance(result, dict)
            and result.get("status") == "success"
        )

        if success:
            logger.info(f"Webpushr push accepted for user {user_id}")
            return True

        failure_type = result.get("type") if isinstance(result, dict) else "unknown"
        logger.error(
            f"Webpushr push failed for user {user_id}: "
            f"status={response.status_code}, type={failure_type}, "
            f"body={response.text[:500]}"
        )
        return False

    except httpx.TimeoutException:
        logger.error(f"Timeout sending Webpushr push to user {user_id}")
        return False
    except Exception as e:
        logger.error(f"Unexpected error sending Webpushr push to user {user_id}: {e}")
        return False
