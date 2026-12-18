"""
Tests for the email channel of waitlist-promotion notifications.

No real provider or database is used: the email provider is patched at the
`_send_email` boundary and the notification service gets a tiny fake session.
"""
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.services import email_service, notification_service


# ---------------------------------------------------------------------------
# send_waitlist_promoted_email (provider call)
# ---------------------------------------------------------------------------

async def test_promotion_email_uses_same_notice_and_escapes_html(monkeypatch):
    captured = []

    async def fake_send_email(to, subject, html_content):
        captured.append((to, subject, html_content))
        return True

    monkeypatch.setattr(email_service, "_send_email", fake_send_email)

    message = 'Campusly: you are registered for "<Script> Club".'
    assert await email_service.send_waitlist_promoted_email("student@example.com", message) is True

    to, subject, html_content = captured[0]
    assert to == "student@example.com"
    assert "Registration update" in subject
    assert "&lt;Script&gt; Club" in html_content
    assert "<Script>" not in html_content


# ---------------------------------------------------------------------------
# notify_waitlist_promoted (email alongside SMS and push)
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
    monkeypatch.setattr(notification_service, "enqueue_waitlist_promoted_email", fake_send_email)
    monkeypatch.setattr(notification_service, "enqueue_push", fake_send_push)
    return sms_sent, emails, pushes


def _objects(email="student@example.com", phone="13812345678"):
    return {
        ("Student", 1): SimpleNamespace(phone=phone, user_id="user-42"),
        ("Activity", 7): SimpleNamespace(title="Hackathon 2026"),
        ("User", "user-42"): SimpleNamespace(email=email),
    }


async def test_promotion_emails_user_address_with_same_notice(monkeypatch):
    monkeypatch.setattr(settings, "SMS_DEFAULT_COUNTRY_CODE", "+86")
    sms_sent, emails, pushes = _patch_notification_deps(monkeypatch, _objects())

    assert await notification_service.notify_waitlist_promoted(1, 7) is True
    assert len(sms_sent) == 1
    assert len(emails) == 1
    assert len(pushes) == 1
    to, message = emails[0]
    assert to == "student@example.com"
    # Email reuses the exact SMS text, not a separate wording.
    assert message == sms_sent[0][1]
    assert message == notification_service.build_waitlist_promoted_message("Hackathon 2026")


async def test_promotion_still_emails_when_student_has_no_phone(monkeypatch):
    sms_sent, emails, pushes = _patch_notification_deps(
        monkeypatch, _objects(phone=None)
    )

    assert await notification_service.notify_waitlist_promoted(1, 7) is False
    assert sms_sent == []
    assert len(emails) == 1
    assert len(pushes) == 1


async def test_promotion_skips_email_without_user_email(monkeypatch):
    sms_sent, emails, pushes = _patch_notification_deps(
        monkeypatch, _objects(email=None)
    )

    assert await notification_service.notify_waitlist_promoted(1, 7) is True
    assert emails == []
    assert len(sms_sent) == 1
    assert len(pushes) == 1


async def test_promotion_email_failure_does_not_affect_sms_or_push(monkeypatch):
    monkeypatch.setattr(settings, "SMS_DEFAULT_COUNTRY_CODE", "+86")
    sms_sent, emails, pushes = _patch_notification_deps(monkeypatch, _objects())

    async def failing_send_email(to, message):
        emails.append((to, message))
        raise RuntimeError("provider down")

    monkeypatch.setattr(
        notification_service, "enqueue_waitlist_promoted_email", failing_send_email
    )

    assert await notification_service.notify_waitlist_promoted(1, 7) is True
    assert len(emails) == 1
    assert len(sms_sent) == 1
    assert len(pushes) == 1


_MISSING_KEY = {
    "student": ("Student", 1),
    "activity": ("Activity", 7),
    "user": ("User", "user-42"),
}


@pytest.mark.parametrize("missing", ["student", "activity", "user"])
async def test_promotion_handles_missing_records(monkeypatch, missing):
    objects = _objects()
    del objects[_MISSING_KEY[missing]]
    sms_sent, emails, pushes = _patch_notification_deps(monkeypatch, objects)

    result = await notification_service.notify_waitlist_promoted(1, 7)

    if missing == "user":
        assert result is True  # other channels still work
        assert emails == []
    else:
        assert result is False
        assert sms_sent == []
        assert emails == []
        assert pushes == []
