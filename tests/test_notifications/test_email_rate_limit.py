"""
Unit tests for the rate-limited notification email queue.

No real provider is contacted: the provider dispatch is patched at the
`_send_email_detailed` boundary (or served by httpx.MockTransport where the
rate-limit classification itself is under test).
"""
import asyncio

import httpx
import pytest

from app.core.config import settings
from app.services import email_service


@pytest.fixture(autouse=True)
async def _reset_email_worker():
    """Each test gets a fresh worker; no queue state leaks between tests."""
    await email_service.stop_email_worker()
    yield
    await email_service.stop_email_worker()


async def _wait_for_queue_drained(timeout=3.0):
    """Wait until no emails remain queued, then let the in-flight send finish."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while email_service.queued_email_count() > 0 and loop.time() < deadline:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)


async def test_enqueued_emails_are_drained_in_order(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_SEND_INTERVAL_SEC", 0.01)
    sent = []

    async def fake_send(to, subject, html_content):
        sent.append(to)
        return email_service._EmailOutcome.SUCCESS

    monkeypatch.setattr(email_service, "_send_email_detailed", fake_send)

    for to in ("a@example.com", "b@example.com", "c@example.com"):
        assert await email_service.enqueue_email(to, "subject", "body") is True

    await _wait_for_queue_drained()
    assert sent == ["a@example.com", "b@example.com", "c@example.com"]


async def test_rate_limited_email_is_retried_then_succeeds(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_SEND_INTERVAL_SEC", 0.0)
    monkeypatch.setattr(settings, "EMAIL_RETRY_BASE_DELAY_SEC", 0.01)
    monkeypatch.setattr(settings, "EMAIL_MAX_RETRIES", 2)
    attempts = []

    async def fake_send(to, subject, html_content):
        attempts.append(1)
        if len(attempts) < 3:
            return email_service._EmailOutcome.RATE_LIMITED
        return email_service._EmailOutcome.SUCCESS

    monkeypatch.setattr(email_service, "_send_email_detailed", fake_send)

    await email_service.enqueue_email("a@example.com", "subject", "body")
    await _wait_for_queue_drained()
    assert len(attempts) == 3


async def test_rate_limited_email_is_dropped_after_max_retries(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_SEND_INTERVAL_SEC", 0.0)
    monkeypatch.setattr(settings, "EMAIL_RETRY_BASE_DELAY_SEC", 0.01)
    monkeypatch.setattr(settings, "EMAIL_MAX_RETRIES", 2)
    attempts = []

    async def fake_send(to, subject, html_content):
        attempts.append(1)
        return email_service._EmailOutcome.RATE_LIMITED

    monkeypatch.setattr(email_service, "_send_email_detailed", fake_send)

    await email_service.enqueue_email("a@example.com", "subject", "body")
    await _wait_for_queue_drained()
    # one initial attempt + MAX_RETRIES retries, then the job is dropped
    assert len(attempts) == 3
    assert email_service.queued_email_count() == 0


async def test_full_queue_drops_new_email(monkeypatch):
    """A bounded queue drops (rather than blocks) once it is full."""
    monkeypatch.setattr(settings, "EMAIL_QUEUE_MAXSIZE", 1)
    # Keep the queue in place but prevent a worker from draining it, so the
    # "full" condition is deterministic.
    monkeypatch.setattr(email_service, "_ensure_email_worker", lambda: None)
    email_service._email_queue = asyncio.Queue(maxsize=1)

    assert await email_service.enqueue_email("a@example.com", "s", "b") is True
    assert await email_service.enqueue_email("b@example.com", "s", "b") is False


async def test_sendcloud_rate_limit_response_is_classified(monkeypatch):
    """HTTP 429 (or a rate-limit body) is retriable, not a hard failure."""
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "sendcloud")
    monkeypatch.setattr(settings, "SENDCLOUD_API_USER", "user")
    monkeypatch.setattr(settings, "SENDCLOUD_API_KEY", "key")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"result": False, "message": "Too many requests"})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        email_service.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_client(
            transport=httpx.MockTransport(handler), **kwargs
        ),
    )

    outcome = await email_service._send_email_detailed("a@example.com", "s", "b")
    assert outcome is email_service._EmailOutcome.RATE_LIMITED


async def test_boolean_wrapper_still_returns_true_on_success(monkeypatch):
    """Direct (non-queued) callers keep the old boolean contract."""

    async def fake_send(to, subject, html_content):
        return email_service._EmailOutcome.SUCCESS

    monkeypatch.setattr(email_service, "_send_email_detailed", fake_send)
    assert await email_service._send_email("a@example.com", "s", "b") is True
