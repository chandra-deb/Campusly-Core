"""Tests for the shared Campusly branded HTML email layout."""
from app.core.config import settings
from app.services import email_service


def _capture_send(monkeypatch):
    captured = []

    async def fake_send(to, subject, html_content):
        captured.append((to, subject, html_content))
        return True

    monkeypatch.setattr(email_service, "_send_email", fake_send)
    return captured


async def test_verification_email_uses_campusly_branding(monkeypatch):
    monkeypatch.setattr(settings, "APP_NAME", "Campusly")
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "https://example.test")
    monkeypatch.setattr(settings, "EMAIL_LOGO_URL", "")
    captured = _capture_send(monkeypatch)

    assert await email_service.send_verification_email(
        "student@example.com", "123456"
    )
    to, subject, html_content = captured[0]

    assert to == "student@example.com"
    assert subject == "Campusly — Verify Your Email"
    assert "CAMS" not in subject
    assert "CAMS" not in html_content
    assert "Campusly" in html_content
    assert "Your campus life, one tap away" in html_content
    assert "https://example.test/static/icon-192.png" in html_content
    assert "linear-gradient(135deg,#E63946 0%,#FF8C42 100%)" in html_content
    assert "Verify your email address" in html_content
    assert "123456" in html_content
    assert "#2563eb" not in html_content
    assert "#F5F5F5" not in html_content


async def test_password_reset_email_uses_branded_code_layout(monkeypatch):
    monkeypatch.setattr(settings, "APP_NAME", "Campusly")
    monkeypatch.setattr(settings, "EMAIL_LOGO_URL", "https://cdn.example.test/logo.png")
    captured = _capture_send(monkeypatch)

    assert await email_service.send_password_reset_email(
        "student@example.com", "654321"
    )
    _, subject, html_content = captured[0]

    assert subject == "Campusly — Reset Your Password"
    assert "CAMS" not in html_content
    assert "https://cdn.example.test/logo.png" in html_content
    assert "Reset your password" in html_content
    assert "654321" in html_content
    assert "linear-gradient(135deg,#E63946 0%,#FF8C42 100%)" in html_content


async def test_notification_email_keeps_escaped_notice_and_adds_branding(monkeypatch):
    monkeypatch.setattr(settings, "APP_NAME", "Campusly")
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "https://example.test")
    monkeypatch.setattr(settings, "EMAIL_LOGO_URL", "")
    captured = _capture_send(monkeypatch)

    message = 'Campusly: you are registered for "<Script> Club".'
    assert await email_service.send_activity_reminder_email(
        "student@example.com", message
    )
    _, subject, html_content = captured[0]

    assert subject == "Campusly — Activity reminder"
    assert "CAMS" not in subject
    assert "CAMS" not in html_content
    assert "&lt;Script&gt; Club" in html_content
    assert "<Script>" not in html_content
    assert "Campusly: " not in html_content
    assert "you are registered for" in html_content
    assert "Activity reminder" in html_content
    assert "https://example.test/static/icon-192.png" in html_content
    assert "Open Campusly" in html_content
    assert 'href="https://example.test"' in html_content


async def test_queued_promotion_email_uses_branded_layout(monkeypatch):
    monkeypatch.setattr(settings, "APP_NAME", "Campusly")
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "https://example.test")
    monkeypatch.setattr(settings, "EMAIL_LOGO_URL", "")
    captured = []

    async def fake_enqueue_email(to, subject, html_content):
        captured.append((to, subject, html_content))
        return True

    monkeypatch.setattr(email_service, "enqueue_email", fake_enqueue_email)

    assert await email_service.enqueue_waitlist_promoted_email(
        "student@example.com", "Campusly: you were promoted."
    )
    to, subject, html_content = captured[0]

    assert to == "student@example.com"
    assert subject == "Campusly — Registration update"
    assert "Registration update" in html_content
    assert "Campusly" in html_content
    assert "https://example.test/static/icon-192.png" in html_content
    assert "linear-gradient(90deg,#E63946 0%,#FF8C42 100%)" in html_content
    assert "CAMS" not in html_content


async def test_notification_email_removes_inline_frontend_url(monkeypatch):
    monkeypatch.setattr(settings, "APP_NAME", "Campusly")
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "https://example.test")
    monkeypatch.setattr(settings, "EMAIL_LOGO_URL", "")
    captured = _capture_send(monkeypatch)

    message = (
        "Campusly: You were promoted for "
        '"https://example.test/events/1 Hackathon". '
        "Please attend if you can: https://example.test"
    )
    assert await email_service.send_waitlist_promoted_email(
        "student@example.com", message
    )
    _, _, html_content = captured[0]

    # Only the trailing URL is stripped; URLs inside user-controlled titles remain.
    assert "https://example.test/events/1 Hackathon" in html_content
    assert 'href="https://example.test"' in html_content
    assert html_content.count("https://example.test</p>") == 0
    assert "Campusly: " not in html_content
    assert "Please attend if you can.</p>" in html_content
    assert "Please attend if you can:" not in html_content


async def test_notification_email_adds_final_period_without_url(monkeypatch):
    monkeypatch.setattr(settings, "APP_NAME", "Campusly")
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "https://example.test")
    monkeypatch.setattr(settings, "EMAIL_LOGO_URL", "")
    captured = _capture_send(monkeypatch)

    assert await email_service.send_activity_reminder_email(
        "student@example.com", "Campusly: Please withdraw in the app now"
    )
    _, _, html_content = captured[0]

    assert "Campusly: " not in html_content
    assert "Please withdraw in the app now.</p>" in html_content


async def test_brand_name_with_special_characters_is_escaped_once(monkeypatch):
    monkeypatch.setattr(settings, "APP_NAME", "Campus & Co")
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "https://example.test")
    monkeypatch.setattr(settings, "EMAIL_LOGO_URL", "")
    captured = _capture_send(monkeypatch)

    assert await email_service.send_verification_email(
        "student@example.com", "123456"
    )
    _, subject, html_content = captured[0]

    assert subject == "Campus & Co — Verify Your Email"
    assert "Campus &amp; Co" in html_content
    assert "&amp;amp;" not in html_content
