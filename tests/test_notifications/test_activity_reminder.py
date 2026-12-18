"""
Tests for the three-hours-before activity reminder notification.

No real provider or database is used: the email provider is patched at the
`_send_email` boundary and the notification service gets a tiny fake session.
"""
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.services import email_service, notification_service


# ---------------------------------------------------------------------------
# Message builders
# ---------------------------------------------------------------------------

def test_reminder_message_states_timing_deadline_and_warning():
    message = notification_service.build_attendance_reminder_message("Hackathon 2026")

    assert "Hackathon 2026" in message
    assert "3 hours" in message
    assert "1-hour cutoff" in message
    assert "withdraw" in message
    assert "no-shows may block future registration" in message
    assert settings.FRONTEND_BASE_URL in message
    assert message.isascii()


def test_reminder_message_truncates_long_titles():
    message = notification_service.build_attendance_reminder_message("A" * 200)
    assert "A" * 200 not in message
    assert "..." in message


def test_reminder_push_respects_provider_limits():
    title, message, target_url = notification_service.build_attendance_reminder_push(
        "A" * 200
    )
    assert len(title) <= 100
    assert len(message) <= 255
    assert "..." in message
    assert target_url == settings.FRONTEND_BASE_URL


async def test_reminder_email_uses_same_notice_with_its_own_subject(monkeypatch):
    captured = []

    async def fake_send_email(to, subject, html_content):
        captured.append((to, subject, html_content))
        return True

    monkeypatch.setattr(email_service, "_send_email", fake_send_email)

    message = notification_service.build_attendance_reminder_message("<Script> Club")
    assert await email_service.send_activity_reminder_email("student@example.com", message) is True

    to, subject, html_content = captured[0]
    assert to == "student@example.com"
    assert "Activity reminder" in subject
    assert "&lt;Script&gt; Club" in html_content
    assert "<Script>" not in html_content


# ---------------------------------------------------------------------------
# notify_activity_reminder (all three channels)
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
    emails = []
    pushes = []

    async def fake_send_sms(to, message):
        sms_sent.append((to, message))
        return True

    async def fake_send_email(to, message):
        emails.append((to, message))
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
    monkeypatch.setattr(notification_service, "enqueue_activity_reminder_email", fake_send_email)
    monkeypatch.setattr(notification_service, "enqueue_push", fake_send_push)
    return sms_sent, emails, pushes


def _objects(phone="13812345678", email="student@example.com"):
    return {
        ("Student", 1): SimpleNamespace(phone=phone, user_id="user-42"),
        ("Activity", 7): SimpleNamespace(title="Hackathon 2026"),
        ("User", "user-42"): SimpleNamespace(email=email),
    }


async def test_reminder_sends_same_notice_on_all_channels(monkeypatch):
    monkeypatch.setattr(settings, "SMS_DEFAULT_COUNTRY_CODE", "+86")
    sms_sent, emails, pushes = _patch_notification_deps(monkeypatch, _objects())

    assert await notification_service.notify_activity_reminder(1, 7) is True
    assert len(sms_sent) == 1
    assert len(emails) == 1
    assert len(pushes) == 1
    assert emails[0][1] == sms_sent[0][1]
    assert emails[0][1] == notification_service.build_attendance_reminder_message(
        "Hackathon 2026"
    )
    assert pushes[0][0] == "user-42"
    assert pushes[0][3] == settings.FRONTEND_BASE_URL


@pytest.mark.parametrize("phone", [None, "", "not-a-phone"])
async def test_reminder_without_phone_still_emails_and_pushes(monkeypatch, phone):
    sms_sent, emails, pushes = _patch_notification_deps(
        monkeypatch, _objects(phone=phone)
    )

    assert await notification_service.notify_activity_reminder(1, 7) is False
    assert sms_sent == []
    assert len(emails) == 1
    assert len(pushes) == 1


async def test_reminder_without_email_still_sends_sms_and_push(monkeypatch):
    sms_sent, emails, pushes = _patch_notification_deps(
        monkeypatch, _objects(email=None)
    )

    assert await notification_service.notify_activity_reminder(1, 7) is True
    assert emails == []
    assert len(sms_sent) == 1
    assert len(pushes) == 1


async def test_reminder_email_failure_does_not_affect_sms_or_push(monkeypatch):
    monkeypatch.setattr(settings, "SMS_DEFAULT_COUNTRY_CODE", "+86")
    sms_sent, emails, pushes = _patch_notification_deps(monkeypatch, _objects())

    async def failing_send_email(to, message):
        emails.append((to, message))
        raise RuntimeError("provider down")

    monkeypatch.setattr(
        notification_service, "enqueue_activity_reminder_email", failing_send_email
    )

    assert await notification_service.notify_activity_reminder(1, 7) is True
    assert len(emails) == 1
    assert len(sms_sent) == 1
    assert len(pushes) == 1


async def test_reminder_skips_when_student_or_activity_missing(monkeypatch):
    sms_sent, emails, pushes = _patch_notification_deps(monkeypatch, {})

    assert await notification_service.notify_activity_reminder(1, 7) is False
    assert sms_sent == [] and emails == [] and pushes == []
