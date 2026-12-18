"""
Unit tests for the waitlist-promotion SMS.

These tests avoid the real database and the real TextBee API:
- the HTTP call is served by httpx.MockTransport
- the DB session is replaced by a tiny fake
"""
import json
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import settings
from app.services import notification_service, sms_service
from app.services.sms_service import mask_phone, normalize_phone, send_sms


# ---------------------------------------------------------------------------
# normalize_phone
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "raw, expected",
    [
        ("13812345678", "+8613812345678"),          # local number -> default country code
        ("138 1234 5678", "+8613812345678"),        # spaces ignored
        ("138-1234-5678", "+8613812345678"),        # dashes ignored
        ("+8613812345678", "+8613812345678"),       # already E.164
        ("008613812345678", "+8613812345678"),      # 00 international prefix
        ("+1 (202) 555-0123", "+12025550123"),      # other country, punctuation
    ],
)
def test_normalize_phone_valid(monkeypatch, raw, expected):
    monkeypatch.setattr(settings, "SMS_DEFAULT_COUNTRY_CODE", "+86")
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "   ", "abc", "123", "+1234567890123456789", "12-ab-34"])
def test_normalize_phone_invalid(monkeypatch, raw):
    monkeypatch.setattr(settings, "SMS_DEFAULT_COUNTRY_CODE", "+86")
    assert normalize_phone(raw) is None


def test_mask_phone_hides_middle_digits():
    assert mask_phone("+8613812345678") == "+86*******5678"
    assert mask_phone("+12345") == "***"


# ---------------------------------------------------------------------------
# send_sms (provider call)
# ---------------------------------------------------------------------------

def _patch_http(monkeypatch, handler):
    """Make sms_service's httpx.AsyncClient use a mock transport."""
    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(sms_service.httpx, "AsyncClient", factory)


async def test_send_sms_disabled_does_not_call_api(monkeypatch):
    monkeypatch.setattr(settings, "SMS_ENABLED", False)
    called = []
    _patch_http(monkeypatch, lambda request: called.append(request) or httpx.Response(200))

    assert await send_sms("+8613812345678", "hi") is False
    assert called == []


async def test_send_sms_enabled_without_api_key_does_not_call_api(monkeypatch):
    monkeypatch.setattr(settings, "SMS_ENABLED", True)
    monkeypatch.setattr(settings, "TEXTBEE_API_KEY", "")
    called = []
    _patch_http(monkeypatch, lambda request: called.append(request) or httpx.Response(200))

    assert await send_sms("+8613812345678", "hi") is False
    assert called == []


async def test_send_sms_posts_expected_request(monkeypatch):
    monkeypatch.setattr(settings, "SMS_ENABLED", True)
    monkeypatch.setattr(settings, "TEXTBEE_API_KEY", "secret-key")
    monkeypatch.setattr(settings, "TEXTBEE_BASE_URL", "https://api.textbee.dev/api/v1/")
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key"] = request.headers.get("x-api-key")
        captured["body"] = json.loads(request.content)
        return httpx.Response(201, json={"success": True})

    _patch_http(monkeypatch, handler)

    assert await send_sms("+8613812345678", "hello") is True
    assert captured["url"] == "https://api.textbee.dev/api/v1/gateway/send-sms"
    assert captured["api_key"] == "secret-key"
    assert captured["body"] == {"recipients": ["+8613812345678"], "message": "hello"}


async def test_send_sms_returns_false_on_api_error(monkeypatch):
    monkeypatch.setattr(settings, "SMS_ENABLED", True)
    monkeypatch.setattr(settings, "TEXTBEE_API_KEY", "secret-key")
    _patch_http(monkeypatch, lambda request: httpx.Response(401, json={"error": "bad key"}))

    assert await send_sms("+8613812345678", "hello") is False


async def test_send_sms_returns_false_on_network_error(monkeypatch):
    monkeypatch.setattr(settings, "SMS_ENABLED", True)
    monkeypatch.setattr(settings, "TEXTBEE_API_KEY", "secret-key")

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    _patch_http(monkeypatch, handler)

    assert await send_sms("+8613812345678", "hello") is False


# ---------------------------------------------------------------------------
# notify_waitlist_promoted (decision logic)
# ---------------------------------------------------------------------------

class _FakeSession:
    def __init__(self, objects):
        self._objects = objects

    async def get(self, model, pk):
        return self._objects.get((model.__name__, pk))


class _FakeSessionContext:
    def __init__(self, objects):
        self._session = _FakeSession(objects)

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


def _patch_session_and_sms(monkeypatch, objects):
    sent = []

    async def fake_send_sms(to, message):
        sent.append((to, message))
        return True

    async def fake_claim(*args, **kwargs):
        return True

    async def fake_mark(*args, **kwargs):
        return None

    monkeypatch.setattr(notification_service, "_claim_delivery", fake_claim)
    monkeypatch.setattr(notification_service, "_mark_delivery", fake_mark)
    monkeypatch.setattr(
        notification_service, "async_session_maker", lambda: _FakeSessionContext(objects)
    )
    monkeypatch.setattr(notification_service, "send_sms", fake_send_sms)
    return sent


async def test_notify_promoted_sends_sms_to_student_with_phone(monkeypatch):
    monkeypatch.setattr(settings, "SMS_DEFAULT_COUNTRY_CODE", "+86")
    sent = _patch_session_and_sms(
        monkeypatch,
        {
            ("Student", 1): SimpleNamespace(phone="13812345678"),
            ("Activity", 7): SimpleNamespace(title="Hackathon 2026"),
        },
    )

    assert await notification_service.notify_waitlist_promoted(1, 7) is True
    assert len(sent) == 1
    to, message = sent[0]
    assert to == "+8613812345678"
    assert "Hackathon 2026" in message


@pytest.mark.parametrize("phone", [None, "", "not-a-phone"])
async def test_notify_promoted_skips_student_without_valid_phone(monkeypatch, phone):
    sent = _patch_session_and_sms(
        monkeypatch,
        {
            ("Student", 1): SimpleNamespace(phone=phone),
            ("Activity", 7): SimpleNamespace(title="Hackathon 2026"),
        },
    )

    assert await notification_service.notify_waitlist_promoted(1, 7) is False
    assert sent == []


async def test_notify_promoted_skips_when_student_or_activity_missing(monkeypatch):
    sent = _patch_session_and_sms(monkeypatch, {})

    assert await notification_service.notify_waitlist_promoted(1, 7) is False
    assert sent == []


async def test_notify_promoted_never_raises(monkeypatch):
    def exploding_session():
        raise RuntimeError("db down")

    monkeypatch.setattr(notification_service, "async_session_maker", exploding_session)

    assert await notification_service.notify_waitlist_promoted(1, 7) is False


def test_message_truncates_long_titles():
    message = notification_service.build_waitlist_promoted_message("A" * 200)
    assert "A" * 200 not in message
    assert "..." in message


def test_message_is_gsm_safe_ascii():
    """Non-ASCII forces UCS-2 and cuts the per-segment budget from 160 to 70 chars."""
    message = notification_service.build_waitlist_promoted_message("Hackathon 2026")
    assert message.isascii()


def test_message_explains_promotion_and_links_app():
    message = notification_service.build_waitlist_promoted_message("Hackathon 2026")
    # Promotion also follows president cancellations; don't claim a withdrawal.
    assert "promoted from the waitlist" in message
    assert "registered" in message
    assert "attend" in message
    assert "withdraw" in message
    assert settings.FRONTEND_BASE_URL in message
