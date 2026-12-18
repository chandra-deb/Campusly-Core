"""
Unit tests for the Webpushr one-by-one browser push.

The HTTP call is served by httpx.MockTransport; no real provider is contacted.
"""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import settings
from app.services import notification_service, webpushr_service
from app.services.webpushr_service import send_push_to_user


# ---------------------------------------------------------------------------
# send_push_to_user (provider call)
# ---------------------------------------------------------------------------

def _patch_http(monkeypatch, handler):
    """Make webpushr_service's httpx.AsyncClient use a mock transport."""
    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(webpushr_service.httpx, "AsyncClient", factory)


@pytest.fixture(autouse=True)
async def _reset_push_worker():
    """Each test gets a fresh worker/HTTP client; no state leaks between tests."""
    await webpushr_service.stop_push_worker()
    yield
    await webpushr_service.stop_push_worker()


async def _wait_for_queue_drained(timeout=3.0):
    """Wait until no pushes remain queued, then let the in-flight send finish."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while webpushr_service.queued_push_count() > 0 and loop.time() < deadline:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)


def _enable(monkeypatch):
    monkeypatch.setattr(settings, "WEBPUSHR_ENABLED", True)
    monkeypatch.setattr(settings, "WEBPUSHR_KEY", "key-123")
    monkeypatch.setattr(settings, "WEBPUSHR_AUTH_TOKEN", "token-456")
    monkeypatch.setattr(settings, "WEBPUSHR_BASE_URL", "https://api.webpushr.com/v1/")
    monkeypatch.setattr(settings, "WEBPUSHR_USER_ID_ATTRIBUTE", "cams_user_id")


async def test_send_push_disabled_does_not_call_api(monkeypatch):
    monkeypatch.setattr(settings, "WEBPUSHR_ENABLED", False)
    called = []
    _patch_http(monkeypatch, lambda request: called.append(request) or httpx.Response(200))

    assert await send_push_to_user("user-1", "title", "message", "https://ncams.tech") is False
    assert called == []


async def test_send_push_enabled_without_credentials_does_not_call_api(monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setattr(settings, "WEBPUSHR_KEY", "")
    called = []
    _patch_http(monkeypatch, lambda request: called.append(request) or httpx.Response(200))

    assert await send_push_to_user("user-1", "title", "message", "https://ncams.tech") is False
    assert called == []


async def test_send_push_posts_expected_request(monkeypatch):
    _enable(monkeypatch)
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["key"] = request.headers.get("webpushrKey")
        captured["token"] = request.headers.get("webpushrAuthToken")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"status": "success", "description": "ok"})

    _patch_http(monkeypatch, handler)

    assert await send_push_to_user("user-1", "title", "message", "https://ncams.tech") is True
    assert captured["url"] == "https://api.webpushr.com/v1/notification/send/attribute"
    assert captured["key"] == "key-123"
    assert captured["token"] == "token-456"
    assert captured["body"] == {
        "title": "title",
        "message": "message",
        "target_url": "https://ncams.tech",
        "name": "CAMS",
        "attribute": {"cams_user_id": "user-1"},
    }


async def test_send_push_returns_false_on_body_failure(monkeypatch):
    """HTTP 200 with status=failure (e.g. rate_limit) is still a failure."""
    _enable(monkeypatch)
    _patch_http(
        monkeypatch,
        lambda request: httpx.Response(
            404, json={"status": "failure", "type": "rate_limit", "description": "Too many requests"}
        ),
    )

    assert await send_push_to_user("user-1", "title", "message", "https://ncams.tech") is False


async def test_send_push_returns_false_on_network_error(monkeypatch):
    _enable(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    _patch_http(monkeypatch, handler)

    assert await send_push_to_user("user-1", "title", "message", "https://ncams.tech") is False


async def test_send_push_skips_empty_user_id(monkeypatch):
    _enable(monkeypatch)
    called = []
    _patch_http(monkeypatch, lambda request: called.append(request) or httpx.Response(200))

    assert await send_push_to_user("", "title", "message", "https://ncams.tech") is False
    assert called == []


def test_send_push_truncates_to_provider_limits(monkeypatch):
    assert len(webpushr_service._truncate("x" * 500, 100)) == 100
    assert webpushr_service._truncate("  hi  ", 100) == "hi"


# ---------------------------------------------------------------------------
# notify_waitlist_promoted (push alongside SMS)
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


def _patch_notification_deps(monkeypatch, objects):
    sms_sent = []
    pushes = []

    async def fake_send_sms(to, message):
        sms_sent.append((to, message))
        return True

    async def fake_send_push(user_id, title, message, target_url):
        pushes.append((user_id, title, message, target_url))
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
    monkeypatch.setattr(notification_service, "enqueue_push", fake_send_push)
    return sms_sent, pushes


async def test_promotion_sends_push_with_cams_user_id(monkeypatch):
    monkeypatch.setattr(settings, "SMS_DEFAULT_COUNTRY_CODE", "+86")
    sms_sent, pushes = _patch_notification_deps(
        monkeypatch,
        {
            ("Student", 1): SimpleNamespace(phone="13812345678", user_id="user-42"),
            ("Activity", 7): SimpleNamespace(title="Hackathon 2026"),
        },
    )

    assert await notification_service.notify_waitlist_promoted(1, 7) is True
    assert len(sms_sent) == 1
    assert len(pushes) == 1
    user_id, title, message, target_url = pushes[0]
    assert user_id == "user-42"
    assert "Hackathon 2026" in message
    assert "registered" in message
    assert target_url == settings.FRONTEND_BASE_URL


async def test_promotion_still_pushes_when_student_has_no_phone(monkeypatch):
    sms_sent, pushes = _patch_notification_deps(
        monkeypatch,
        {
            ("Student", 1): SimpleNamespace(phone=None, user_id="user-42"),
            ("Activity", 7): SimpleNamespace(title="Hackathon 2026"),
        },
    )

    assert await notification_service.notify_waitlist_promoted(1, 7) is False
    assert sms_sent == []
    assert len(pushes) == 1


def test_push_message_is_short_and_links_app():
    title, message, target_url = notification_service.build_waitlist_promoted_push(
        "A" * 200
    )
    assert len(title) <= 100
    assert len(message) <= 255
    assert "..." in message
    assert target_url == settings.FRONTEND_BASE_URL


# ---------------------------------------------------------------------------
# Rate-limited queue (enqueue_push + worker)
# ---------------------------------------------------------------------------

async def test_enqueue_skips_empty_user_id(monkeypatch):
    _enable(monkeypatch)
    called = []
    _patch_http(monkeypatch, lambda request: called.append(request) or httpx.Response(200))

    assert await webpushr_service.enqueue_push("", "t", "m", "https://ncams.tech") is False
    assert webpushr_service.queued_push_count() == 0
    assert called == []


async def test_enqueued_pushes_are_drained_in_order(monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setattr(settings, "WEBPUSHR_SEND_INTERVAL_SEC", 0.01)
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content)["attribute"]["cams_user_id"])
        return httpx.Response(200, json={"status": "success"})

    _patch_http(monkeypatch, handler)

    for user_id in ("user-1", "user-2", "user-3"):
        assert await webpushr_service.enqueue_push(
            user_id, "t", "m", "https://ncams.tech"
        ) is True

    await _wait_for_queue_drained()
    assert sent == ["user-1", "user-2", "user-3"]


async def test_rate_limited_push_is_retried_then_succeeds(monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setattr(settings, "WEBPUSHR_SEND_INTERVAL_SEC", 0.0)
    monkeypatch.setattr(settings, "WEBPUSHR_RETRY_BASE_DELAY_SEC", 0.01)
    monkeypatch.setattr(settings, "WEBPUSHR_MAX_RETRIES", 2)
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) < 3:
            return httpx.Response(
                200, json={"status": "failure", "type": "rate_limit"}
            )
        return httpx.Response(200, json={"status": "success"})

    _patch_http(monkeypatch, handler)

    await webpushr_service.enqueue_push("user-1", "t", "m", "https://ncams.tech")
    await _wait_for_queue_drained()
    assert len(attempts) == 3


async def test_rate_limited_push_is_dropped_after_max_retries(monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setattr(settings, "WEBPUSHR_SEND_INTERVAL_SEC", 0.0)
    monkeypatch.setattr(settings, "WEBPUSHR_RETRY_BASE_DELAY_SEC", 0.01)
    monkeypatch.setattr(settings, "WEBPUSHR_MAX_RETRIES", 2)
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(404, json={"status": "failure", "type": "rate_limit"})

    _patch_http(monkeypatch, handler)

    await webpushr_service.enqueue_push("user-1", "t", "m", "https://ncams.tech")
    await _wait_for_queue_drained()
    # one initial attempt + MAX_RETRIES retries
    assert len(attempts) == 3
    assert webpushr_service.queued_push_count() == 0


async def test_broadcast_uses_send_all_endpoint_without_attribute(monkeypatch):
    """A broadcast is ONE request to /send/all with no targeting attribute."""
    _enable(monkeypatch)
    monkeypatch.setattr(settings, "WEBPUSHR_SEND_INTERVAL_SEC", 0.0)
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"status": "success", "ID": 1})

    _patch_http(monkeypatch, handler)

    assert await webpushr_service.enqueue_broadcast(
        "New activity", "message", "https://ncams.tech"
    ) is True
    await _wait_for_queue_drained()
    assert captured["url"] == "https://api.webpushr.com/v1/notification/send/all"
    assert "attribute" not in captured["body"]
    assert captured["body"]["title"] == "New activity"


# ---------------------------------------------------------------------------
# Activity-published broadcast
# ---------------------------------------------------------------------------

def test_published_activity_push_message_is_short():
    title, message, target_url = notification_service.build_activity_published_push(
        "A" * 200
    )
    assert title == "New activity"
    assert len(message) <= 255
    assert "..." in message
    assert "now published" in message
    assert target_url == settings.FRONTEND_BASE_URL


async def test_activity_published_enqueues_one_broadcast(monkeypatch):
    _enable(monkeypatch)
    calls = []

    async def fake_enqueue_broadcast(title, message, target_url):
        calls.append((title, message, target_url))
        return True

    async def fake_claim(*args, **kwargs):
        return True

    async def fake_mark(*args, **kwargs):
        return None

    monkeypatch.setattr(notification_service, "enqueue_broadcast", fake_enqueue_broadcast)
    monkeypatch.setattr(notification_service, "_claim_delivery", fake_claim)
    monkeypatch.setattr(notification_service, "_mark_delivery", fake_mark)

    assert await notification_service.notify_activity_published(7, "Hackathon 2026") is True
    assert len(calls) == 1
    assert calls[0][0] == "New activity"
    assert "Hackathon 2026" in calls[0][1]
    assert calls[0][2] == settings.FRONTEND_BASE_URL


async def test_activity_published_skips_broadcast_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "WEBPUSHR_ENABLED", False)
    called = []

    async def unexpected(*args, **kwargs):
        called.append(1)
        return True

    monkeypatch.setattr(notification_service, "enqueue_broadcast", unexpected)
    assert await notification_service.notify_activity_published(7, "Hackathon") is False
    assert called == []
