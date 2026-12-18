"""FCM channel integration with the existing notification events and dedupe ledger."""

from sqlmodel import select

from app.core.config import settings
from app.models.notification_delivery import NotificationDelivery
from app.models.push_device import PushDevice
from app.services import notification_service
from app.services.fcm_service import FcmSendSummary
from tests.factories import create_activity, create_admin, create_student, create_user


class _Channels:
    def __init__(self):
        self.sms = []
        self.emails = []
        self.push = []
        self.broadcast = []
        self.fcm = []


def _patch_channels(monkeypatch, *, fcm_summary=None, fcm_error=None):
    recorded = _Channels()

    async def fake_sms(to, message):
        recorded.sms.append((to, message))
        return True

    async def fake_email(to, message):
        recorded.emails.append((to, message))
        return True

    async def fake_push(user_id, title, message, target_url):
        recorded.push.append((user_id, title, message, target_url))
        return True

    async def fake_broadcast(title, message, target_url):
        recorded.broadcast.append((title, message, target_url))
        return True

    async def fake_fcm(tokens, *, title, body, data=None):
        recorded.fcm.append({"tokens": list(tokens), "title": title, "body": body, "data": data})
        if fcm_error:
            raise fcm_error
        return fcm_summary or FcmSendSummary(requested=len(tokens), sent=len(tokens))

    monkeypatch.setattr(notification_service, "send_sms", fake_sms)
    monkeypatch.setattr(notification_service, "enqueue_waitlist_promoted_email", fake_email)
    monkeypatch.setattr(notification_service, "enqueue_activity_reminder_email", fake_email)
    monkeypatch.setattr(notification_service, "enqueue_push", fake_push)
    monkeypatch.setattr(notification_service, "enqueue_broadcast", fake_broadcast)
    monkeypatch.setattr(notification_service, "send_fcm_notification", fake_fcm)
    return recorded


async def _add_token(db_session, user_id: str, token: str):
    db_session.add(PushDevice(token=token, user_id=user_id, platform="android"))
    await db_session.flush()


async def test_waitlist_promotion_sends_fcm_once_and_never_duplicates(
    db_session, monkeypatch
):
    monkeypatch.setattr(settings, "FCM_ENABLED", True)
    student = await create_student(db_session)
    student.phone = "13812345678"
    await db_session.flush()
    activity = await create_activity(db_session, title="Hackathon 2026")
    await _add_token(db_session, student.user_id, "fcm-token-promotion-0001")
    recorded = _patch_channels(monkeypatch)

    assert await notification_service.notify_waitlist_promoted(student.id, activity.id) is True
    assert len(recorded.sms) == 1
    assert len(recorded.emails) == 1
    assert len(recorded.push) == 1
    assert len(recorded.fcm) == 1
    call = recorded.fcm[0]
    assert call["tokens"] == ["fcm-token-promotion-0001"]
    assert call["data"] == {
        "type": "waitlist_promoted",
        "activity_id": str(activity.id),
    }
    assert call["title"] == "Registration update"
    assert "Hackathon 2026" in call["body"]
    assert "student@test" not in str(call["data"])
    assert "13812345678" not in str(call["data"])

    # Repeated background/scheduler runs for the same event cannot re-send.
    assert await notification_service.notify_waitlist_promoted(student.id, activity.id) is False
    assert len(recorded.sms) == 1
    assert len(recorded.emails) == 1
    assert len(recorded.push) == 1
    assert len(recorded.fcm) == 1
    deliveries = (
        await db_session.exec(
            select(NotificationDelivery).where(
                NotificationDelivery.activity_id == activity.id
            )
        )
    ).all()
    assert len(deliveries) == 4
    assert {row.channel for row in deliveries} == {"sms", "email", "webpushr", "fcm"}
    assert all(row.status == "sent" for row in deliveries)


async def test_activity_reminder_sends_fcm_and_missing_device_skips_only_fcm(
    db_session, monkeypatch
):
    monkeypatch.setattr(settings, "FCM_ENABLED", True)
    activity = await create_activity(db_session, title="Robotics Meetup")
    with_device = await create_student(db_session)
    without_device = await create_student(db_session)
    await _add_token(db_session, with_device.user_id, "fcm-token-reminder-0001")
    recorded = _patch_channels(monkeypatch)

    assert await notification_service.notify_activity_reminder(with_device.id, activity.id) is False
    assert len(recorded.fcm) == 1
    assert recorded.fcm[0]["data"] == {
        "type": "activity_reminder",
        "activity_id": str(activity.id),
    }

    assert await notification_service.notify_activity_reminder(without_device.id, activity.id) is False
    assert len(recorded.fcm) == 1  # no device token: no FCM send attempted


async def test_fcm_provider_failure_does_not_break_other_channels(
    db_session, monkeypatch
):
    monkeypatch.setattr(settings, "FCM_ENABLED", True)
    student = await create_student(db_session)
    student.phone = "13812345678"
    await db_session.flush()
    activity = await create_activity(db_session)
    await _add_token(db_session, student.user_id, "fcm-token-failure-0001")
    recorded = _patch_channels(monkeypatch, fcm_error=RuntimeError("fcm down"))

    result = await notification_service.notify_waitlist_promoted(student.id, activity.id)

    assert result is True
    assert len(recorded.sms) == 1
    assert len(recorded.emails) == 1
    assert len(recorded.push) == 1
    row = (
        await db_session.exec(
            select(NotificationDelivery).where(
                NotificationDelivery.activity_id == activity.id,
                NotificationDelivery.channel == "fcm",
            )
        )
    ).one()
    assert row.status == "failed"


async def test_invalid_fcm_token_is_removed(db_session, monkeypatch):
    monkeypatch.setattr(settings, "FCM_ENABLED", True)
    student = await create_student(db_session)
    activity = await create_activity(db_session)
    token = "fcm-token-invalid-0001"
    await _add_token(db_session, student.user_id, token)
    _patch_channels(
        monkeypatch,
        fcm_summary=FcmSendSummary(requested=1, failed=1, invalid_tokens=[token]),
    )

    await notification_service.notify_waitlist_promoted(student.id, activity.id)

    assert (
        await db_session.exec(select(PushDevice).where(PushDevice.token == token))
    ).first() is None


async def test_activity_published_fans_out_to_active_users_once_and_skips_fcm_when_webpushr_off(
    db_session, monkeypatch
):
    monkeypatch.setattr(settings, "FCM_ENABLED", True)
    monkeypatch.setattr(settings, "WEBPUSHR_ENABLED", False)
    activity = await create_activity(db_session, title="Hackathon 2026")
    student = await create_student(db_session)
    admin = await create_admin(db_session)
    inactive = await create_user(db_session, is_active=False)
    await _add_token(db_session, student.user_id, "fcm-token-published-0001")
    await _add_token(db_session, student.user_id, "fcm-token-published-0002")
    await _add_token(db_session, admin.id, "fcm-token-published-admin1")
    await _add_token(db_session, inactive.id, "fcm-token-published-no001")
    recorded = _patch_channels(monkeypatch)

    result = await notification_service.notify_activity_published(
        activity.id, "Hackathon 2026"
    )

    assert result is False  # return value stays Webpushr-based for compatibility
    assert recorded.broadcast == []
    assert len(recorded.fcm) == 2
    grouped = {tuple(call["tokens"]) for call in recorded.fcm}
    assert grouped == {
        ("fcm-token-published-0001", "fcm-token-published-0002"),
        ("fcm-token-published-admin1",),
    }
    for call in recorded.fcm:
        assert call["data"] == {
            "type": "activity_published",
            "activity_id": str(activity.id),
        }
        assert call["title"] == "New activity"
        assert "Hackathon 2026" in call["body"]

    await notification_service.notify_activity_published(activity.id, "Hackathon 2026")
    assert len(recorded.fcm) == 2  # deduped per active user


async def test_activity_published_claims_webpushr_and_fcm_independently(
    db_session, monkeypatch
):
    monkeypatch.setattr(settings, "FCM_ENABLED", True)
    monkeypatch.setattr(settings, "WEBPUSHR_ENABLED", True)
    activity = await create_activity(db_session, title="Hackathon 2026")
    student = await create_student(db_session)
    await _add_token(db_session, student.user_id, "fcm-token-published-0001")
    recorded = _patch_channels(monkeypatch)

    assert await notification_service.notify_activity_published(activity.id, "Hackathon 2026") is True
    assert len(recorded.broadcast) == 1
    assert len(recorded.fcm) == 1

    assert await notification_service.notify_activity_published(activity.id, "Hackathon 2026") is False
    assert len(recorded.broadcast) == 1
    assert len(recorded.fcm) == 1
