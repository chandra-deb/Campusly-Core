"""
SMS service — low-level TextBee gateway integration.

TextBee turns an Android phone into an SMS gateway: messages are sent through
the SIM card of the phone linked to your TextBee account.

This module only knows HOW to send an SMS (provider details, phone
normalization). It does NOT know WHEN or WHAT to send — that lives in
`notification_service.py`.

Behaviour:
- `SMS_ENABLED=false` (default): the message is logged, nothing is sent.
- `SMS_ENABLED=true` without `TEXTBEE_API_KEY`: error logged, nothing is sent.
- Failures never raise; `send_sms` returns False so callers can't be broken
  by an SMS outage.
"""
import logging
import re
from typing import Optional

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

# E.164 allows at most 15 digits; anything under 8 is not a real phone number.
_MIN_DIGITS = 8
_MAX_DIGITS = 15


def normalize_phone(raw: Optional[str]) -> Optional[str]:
    """
    Convert a user-entered phone number into E.164 format (e.g. +8613812345678).

    Rules:
    - Spaces, dashes, dots and parentheses are ignored.
    - "+<digits>"  -> kept as-is.
    - "00<digits>" -> treated as "+<digits>" (international dialing prefix).
    - Anything else is a local number: leading zeros are stripped and
      `SMS_DEFAULT_COUNTRY_CODE` is prepended.

    Returns None when the number is missing or invalid, so callers can simply
    skip sending (not every student has a usable phone number).
    """
    if not raw:
        return None

    cleaned = re.sub(r"[\s\-().]", "", raw.strip())
    if not cleaned:
        return None

    if cleaned.startswith("+"):
        digits = cleaned[1:]
    elif cleaned.startswith("00"):
        digits = cleaned[2:]
    else:
        country_digits = re.sub(r"\D", "", settings.SMS_DEFAULT_COUNTRY_CODE)
        digits = country_digits + cleaned.lstrip("0")

    if not digits.isdigit() or not (_MIN_DIGITS <= len(digits) <= _MAX_DIGITS):
        return None

    return f"+{digits}"


def mask_phone(phone: str) -> str:
    """Mask a phone number for logs, e.g. +8613812345678 -> +86*******5678."""
    if len(phone) <= 7:
        return "***"
    return f"{phone[:3]}{'*' * (len(phone) - 7)}{phone[-4:]}"


async def send_sms(to: str, message: str) -> bool:
    """
    Send a single SMS through TextBee.

    Args:
        to: Recipient phone number in E.164 format (use `normalize_phone`)
        message: Plain-text message body

    Returns:
        True if TextBee accepted the message, False otherwise.

    Note:
        "Accepted" means TextBee queued it for the gateway phone; it does not
        guarantee delivery to the recipient's handset.
    """
    masked = mask_phone(to)

    if not settings.SMS_ENABLED:
        logger.info(f"SMS disabled. NOT sent.\n  To: {masked}\n  Message: {message}")
        return False

    if not settings.TEXTBEE_API_KEY:
        logger.error(f"SMS_ENABLED is true but TEXTBEE_API_KEY is empty. NOT sent to {masked}.")
        return False

    url = f"{settings.TEXTBEE_BASE_URL.rstrip('/')}/gateway/send-sms"
    headers = {"x-api-key": settings.TEXTBEE_API_KEY}
    payload = {"recipients": [to], "message": message}

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(url, json=payload, headers=headers)

        if response.is_success:
            logger.info(f"SMS accepted by TextBee for {masked}")
            return True

        logger.error(
            f"TextBee API error sending to {masked}: "
            f"status={response.status_code}, body={response.text[:500]}"
        )
        return False

    except httpx.TimeoutException:
        logger.error(f"Timeout sending SMS to {masked}")
        return False
    except Exception as e:
        logger.error(f"Unexpected error sending SMS to {masked}: {e}")
        return False
