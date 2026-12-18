"""Tests for Resend -> university SMTP quota fallback and SMTP sending."""
import smtplib

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core.config import settings
from app.services import email_service


@pytest.fixture(autouse=True)
def _reset_quota_fallback():
    email_service._reset_resend_memory_quota()
    yield
    email_service._reset_resend_memory_quota()


@pytest.fixture
def pool_settings(monkeypatch, fake_redis):
    """Configure a small Resend budget plus SMTP fallback backed by fake Redis."""
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "resend")
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_test_key")
    monkeypatch.setattr(settings, "RESEND_DAILY_LIMIT", 2)
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.exmail.qq.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 465)
    monkeypatch.setattr(settings, "SMTP_USER", "sender@nuist.edu.cn")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "smtp-secret")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "campusly@nuist.edu.cn")
    monkeypatch.setattr(settings, "SMTP_FROM_NAME", "Campusly")
    monkeypatch.setattr(email_service, "_app_redis", lambda: fake_redis)
    return fake_redis


@pytest.fixture
def smtp_settings(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "smtp")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.exmail.qq.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 465)
    monkeypatch.setattr(settings, "SMTP_USER", "sender@nuist.edu.cn")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "smtp-secret")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "campusly@nuist.edu.cn")
    monkeypatch.setattr(settings, "SMTP_FROM_NAME", "Campusly")


async def test_resend_is_used_until_daily_limit_then_smtp(
    monkeypatch, pool_settings
):
    calls = []

    async def fake_resend(to, subject, html_content):
        calls.append(("resend", to))
        return email_service._EmailOutcome.SUCCESS

    async def fake_smtp(to, subject, html_content):
        calls.append(("smtp", to))
        return email_service._EmailOutcome.SUCCESS

    monkeypatch.setattr(email_service, "_send_email_resend", fake_resend)
    monkeypatch.setattr(email_service, "_send_email_smtp", fake_smtp)

    for i in range(3):
        outcome = await email_service._send_email_detailed(
            f"u{i}@example.com", "subject", "<p>body</p>"
        )
        assert outcome is email_service._EmailOutcome.SUCCESS

    assert calls == [
        ("resend", "u0@example.com"),
        ("resend", "u1@example.com"),
        ("smtp", "u2@example.com"),
    ]
    key = email_service._resend_quota_key(email_service._resend_quota_day())
    assert await pool_settings.get(key) == "2"
    assert 0 < await pool_settings.ttl(key) <= 86400 + 60


async def test_auth_email_also_falls_back_to_smtp_after_resend_limit(
    monkeypatch, pool_settings
):
    monkeypatch.setattr(settings, "RESEND_DAILY_LIMIT", 1)
    calls = []

    async def fake_resend(to, subject, html_content):
        calls.append("resend")
        return email_service._EmailOutcome.SUCCESS

    async def fake_smtp(to, subject, html_content):
        calls.append("smtp")
        return email_service._EmailOutcome.SUCCESS

    monkeypatch.setattr(email_service, "_send_email_resend", fake_resend)
    monkeypatch.setattr(email_service, "_send_email_smtp", fake_smtp)

    assert await email_service.send_verification_email("a@example.com", "123456")
    assert await email_service.send_verification_email("b@example.com", "654321")
    assert calls == ["resend", "smtp"]


async def test_resend_rate_limit_falls_back_immediately_and_pins_day(
    monkeypatch, pool_settings
):
    monkeypatch.setattr(settings, "RESEND_DAILY_LIMIT", 5)
    calls = []

    async def fake_resend(to, subject, html_content):
        calls.append("resend")
        return email_service._EmailOutcome.RATE_LIMITED

    async def fake_smtp(to, subject, html_content):
        calls.append("smtp")
        return email_service._EmailOutcome.SUCCESS

    monkeypatch.setattr(email_service, "_send_email_resend", fake_resend)
    monkeypatch.setattr(email_service, "_send_email_smtp", fake_smtp)

    first = await email_service._send_email_detailed(
        "a@example.com", "subject", "body"
    )
    second = await email_service._send_email_detailed(
        "b@example.com", "subject", "body"
    )
    assert first is email_service._EmailOutcome.SUCCESS
    assert second is email_service._EmailOutcome.SUCCESS
    assert calls == ["resend", "smtp", "smtp"]


async def test_resend_hard_failure_is_not_retried_on_smtp(
    monkeypatch, pool_settings
):
    calls = []

    async def fake_resend(to, subject, html_content):
        calls.append("resend")
        return email_service._EmailOutcome.FAILURE

    async def fake_smtp(to, subject, html_content):
        calls.append("smtp")
        return email_service._EmailOutcome.SUCCESS

    monkeypatch.setattr(email_service, "_send_email_resend", fake_resend)
    monkeypatch.setattr(email_service, "_send_email_smtp", fake_smtp)

    outcome = await email_service._send_email_detailed(
        "a@example.com", "subject", "body"
    )
    assert outcome is email_service._EmailOutcome.FAILURE
    assert calls == ["resend"]


async def test_quota_store_failure_routes_to_smtp(monkeypatch, pool_settings):
    class BrokenRedis:
        async def eval(self, *args, **kwargs):
            raise RedisConnectionError("redis down")

    async def fake_smtp(to, subject, html_content):
        return email_service._EmailOutcome.SUCCESS

    async def fake_resend(to, subject, html_content):
        raise AssertionError("Resend must not be called when quota store is down")

    monkeypatch.setattr(email_service, "_app_redis", lambda: BrokenRedis())
    monkeypatch.setattr(email_service, "_send_email_smtp", fake_smtp)
    monkeypatch.setattr(email_service, "_send_email_resend", fake_resend)

    outcome = await email_service._send_email_detailed(
        "a@example.com", "subject", "body"
    )
    assert outcome is email_service._EmailOutcome.SUCCESS


async def test_resend_without_api_key_routes_to_smtp(monkeypatch, pool_settings):
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    calls = []

    async def fake_resend(to, subject, html_content):
        raise AssertionError("Resend must not be called without an API key")

    async def fake_smtp(to, subject, html_content):
        calls.append("smtp")
        return email_service._EmailOutcome.SUCCESS

    monkeypatch.setattr(email_service, "_send_email_resend", fake_resend)
    monkeypatch.setattr(email_service, "_send_email_smtp", fake_smtp)

    outcome = await email_service._send_email_detailed(
        "a@example.com", "subject", "body"
    )
    assert outcome is email_service._EmailOutcome.SUCCESS
    assert calls == ["smtp"]
    key = email_service._resend_quota_key(email_service._resend_quota_day())
    assert await pool_settings.get(key) is None


async def test_memory_quota_fallback_without_redis(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "resend")
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_test_key")
    monkeypatch.setattr(settings, "RESEND_DAILY_LIMIT", 1)
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.exmail.qq.com")
    monkeypatch.setattr(settings, "SMTP_USER", "sender@nuist.edu.cn")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "smtp-secret")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "")
    monkeypatch.setattr(email_service, "_app_redis", lambda: None)
    calls = []

    async def fake_resend(to, subject, html_content):
        calls.append("resend")
        return email_service._EmailOutcome.SUCCESS

    async def fake_smtp(to, subject, html_content):
        calls.append("smtp")
        return email_service._EmailOutcome.SUCCESS

    monkeypatch.setattr(email_service, "_send_email_resend", fake_resend)
    monkeypatch.setattr(email_service, "_send_email_smtp", fake_smtp)

    await email_service._send_email_detailed("a@example.com", "s", "b")
    await email_service._send_email_detailed("b@example.com", "s", "b")
    assert calls == ["resend", "smtp"]


async def test_smtp_provider_builds_and_sends_html_message(
    monkeypatch, smtp_settings
):
    instances = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            self.host = host
            self.port = port
            self.timeout = timeout
            self.logged_in = None
            self.message = None
            instances.append(self)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def login(self, user, password):
            self.logged_in = (user, password)

        def send_message(self, message):
            self.message = message

    monkeypatch.setattr(email_service.smtplib, "SMTP_SSL", FakeSMTP)

    outcome = await email_service._send_email_smtp(
        "student@example.com", "Campusly — Verify", "<p>123456</p>"
    )
    assert outcome is email_service._EmailOutcome.SUCCESS
    assert len(instances) == 1
    smtp = instances[0]
    assert (smtp.host, smtp.port, smtp.timeout) == (
        "smtp.exmail.qq.com",
        465,
        email_service.SMTP_TIMEOUT_SECONDS,
    )
    assert smtp.logged_in == ("sender@nuist.edu.cn", "smtp-secret")
    assert smtp.message["From"] == "Campusly <campusly@nuist.edu.cn>"
    assert smtp.message["To"] == "student@example.com"
    assert smtp.message["Subject"] == "Campusly — Verify"
    assert smtp.message["Date"]
    assert smtp.message["Message-ID"].endswith("@nuist.edu.cn>")
    assert smtp.message.get_content_type() == "text/html"
    assert "123456" in smtp.message.get_content()


async def test_smtp_provider_dispatch_uses_smtp(monkeypatch, smtp_settings):
    captured = []

    async def fake_smtp(to, subject, html_content):
        captured.append((to, subject))
        return email_service._EmailOutcome.SUCCESS

    monkeypatch.setattr(email_service, "_send_email_smtp", fake_smtp)

    outcome = await email_service._send_email_detailed(
        "student@example.com", "subject", "body"
    )
    assert outcome is email_service._EmailOutcome.SUCCESS
    assert captured == [("student@example.com", "subject")]


async def test_smtp_recipients_refused_4xx_is_rate_limited(
    monkeypatch, smtp_settings
):
    class RefusedSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def login(self, user, password):
            pass

        def send_message(self, message):
            raise smtplib.SMTPRecipientsRefused(
                {"student@example.com": (450, b"mailbox busy")}
            )

    monkeypatch.setattr(email_service.smtplib, "SMTP_SSL", RefusedSMTP)

    outcome = await email_service._send_email_smtp(
        "student@example.com", "subject", "<p>body</p>"
    )
    assert outcome is email_service._EmailOutcome.RATE_LIMITED


async def test_smtp_recipients_refused_5xx_is_failure(
    monkeypatch, smtp_settings
):
    class RefusedSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def login(self, user, password):
            pass

        def send_message(self, message):
            raise smtplib.SMTPRecipientsRefused(
                {"student@example.com": (550, b"no such user")}
            )

    monkeypatch.setattr(email_service.smtplib, "SMTP_SSL", RefusedSMTP)

    outcome = await email_service._send_email_smtp(
        "student@example.com", "subject", "<p>body</p>"
    )
    assert outcome is email_service._EmailOutcome.FAILURE


async def test_smtp_transient_response_is_rate_limited(
    monkeypatch, smtp_settings
):
    class TransientSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def login(self, user, password):
            pass

        def send_message(self, message):
            raise smtplib.SMTPDataError(421, b"try again later")

    monkeypatch.setattr(email_service.smtplib, "SMTP_SSL", TransientSMTP)

    outcome = await email_service._send_email_smtp(
        "student@example.com", "subject", "<p>body</p>"
    )
    assert outcome is email_service._EmailOutcome.RATE_LIMITED


async def test_smtp_auth_failure_is_hard_failure(monkeypatch, smtp_settings):
    class AuthFailSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def login(self, user, password):
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    monkeypatch.setattr(email_service.smtplib, "SMTP_SSL", AuthFailSMTP)

    outcome = await email_service._send_email_smtp(
        "student@example.com", "subject", "<p>body</p>"
    )
    assert outcome is email_service._EmailOutcome.FAILURE


async def test_smtp_missing_credentials_logs_and_returns_success(monkeypatch):
    warnings = []
    monkeypatch.setattr(
        email_service.logger,
        "warning",
        lambda message, *args, **kwargs: warnings.append(str(message)),
    )
    monkeypatch.setattr(settings, "SMTP_USER", "")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "")

    outcome = await email_service._send_email_smtp(
        "student@example.com", "subject", "<p>body</p>"
    )
    assert outcome is email_service._EmailOutcome.SUCCESS
    assert any("SMTP credentials not configured" in message for message in warnings)
