"""
Notification service — decides WHEN and WHAT to tell a student.

Currently supports three events:
- Waitlist promotion: a waitlisted student just became REGISTERED, notified by
  SMS, email, browser push and Android FCM push (each channel uses the same
  promotion notice where provider limits allow).
- Activity reminder: an informational notice to REGISTERED students three hours
  before the activity starts, through the same four channels.
- Activity published: broadcast to all Webpushr subscribers (one API call) and
  to active users with registered Android FCM devices.

Design notes:
- Notifications are sent AFTER the database transaction commits, so a student
  is never told about a promotion that was rolled back.
- Sending is fire-and-forget (same idea as `send_email_background`): the
  withdraw/cancel request never waits for, or fails because of, an SMS/push.
- Each notification opens its own DB session, because the request session is
  closed by the time the background task runs.
- Not every student has a phone number, verified email, Webpushr tag or FCM
  device; each missing destination skips only that channel.
- Email and browser push are supplementary: they never affect the SMS result.
  Both are handed to their rate-limited queues (one send per second each, with
  retry on rate_limit) rather than sent inline, so a burst of promotions
  stacks up and drains instead of being dropped by the provider.
- FCM sending uses data-only payloads with internal IDs only (never one-time
  codes, email addresses or phone numbers) and is isolated from request paths.
- A persistent delivery ledger claims each (event, recipient, channel) once so
  multiple Gunicorn workers or repeated scheduler runs cannot duplicate a send.
"""
import asyncio
import logging
from typing import Coroutine

from app.core.config import settings
from app.core.database import async_session_maker
from app.models.activity import Activity
from app.models.student import Student
from app.models.user import User
from app.services.email_service import (
    enqueue_activity_reminder_email,
    enqueue_waitlist_promoted_email,
)
from app.services.fcm_service import send_fcm_notification
from app.services.notification_delivery_service import (
    build_delivery_key,
    claim_notification_delivery,
    mark_notification_delivery,
)
from app.services.push_device_service import (
    list_tokens_for_active_users,
    list_tokens_for_user,
    remove_push_tokens,
)
from app.services.sms_service import normalize_phone, send_sms
from app.services.webpushr_service import enqueue_push, enqueue_broadcast

logger = logging.getLogger(__name__)

_MAX_TITLE_LENGTH = 40
_PUSH_TITLE = "Registration update"
_REMINDER_PUSH_TITLE = "Activity reminder"
_PUBLISH_PUSH_TITLE = "New activity"

_EVENT_WAITLIST_PROMOTED = "waitlist_promoted"
_EVENT_ACTIVITY_REMINDER = "activity_reminder"
_EVENT_ACTIVITY_PUBLISHED = "activity_published"

_CHANNEL_SMS = "sms"
_CHANNEL_EMAIL = "email"
_CHANNEL_WEBPUSHR = "webpushr"
_CHANNEL_FCM = "fcm"

# Strong references so background tasks aren't garbage-collected mid-flight.
_background_tasks: set[asyncio.Task] = set()


def _run_in_background(coro: Coroutine) -> None:
    """Schedule a coroutine without awaiting it. Failures are logged, never raised."""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_on_task_done)


def _on_task_done(task: asyncio.Task) -> None:
    _background_tasks.discard(task)
    if task.cancelled():
        logger.warning("Background notification task was cancelled")
        return
    exc = task.exception()
    if exc:
        logger.error(f"Background notification task failed: {exc}", exc_info=exc)


def build_waitlist_promoted_message(activity_title: str) -> str:
    """
    Build the SMS text for a waitlist promotion.

    The student did not ask to be registered, so the message has to explain the
    cause (someone withdrew), the new state (you are registered), what to do
    (attend), and the escape hatch (withdraw in the app) without sounding like
    an error. Plain ASCII only: non-GSM characters such as curly quotes or a
    real ellipsis force the whole message into UCS-2 and cut each segment from
    160 to 70 characters.
    """
    title = activity_title.strip()
    if len(title) > _MAX_TITLE_LENGTH:
        title = title[: _MAX_TITLE_LENGTH - 3].rstrip() + "..."

    return (
        f'Campusly: You were promoted from the waitlist and are now registered '
        f'for "{title}". Please attend if you can. If not, open the app and withdraw '
        f"so the next student gets the spot: {settings.FRONTEND_BASE_URL}"
    )


def build_waitlist_promoted_push(activity_title: str) -> tuple[str, str, str]:
    """
    Build (title, message, target_url) for the browser push companion to the
    promotion SMS. Webpushr enforces 100/255/255 character limits; the service
    truncates defensively, but this stays short on purpose.
    """
    title = activity_title.strip()
    if len(title) > _MAX_TITLE_LENGTH:
        title = title[: _MAX_TITLE_LENGTH - 3].rstrip() + "..."

    return (
        _PUSH_TITLE,
        f'You were promoted from the waitlist and are now registered for "{title}". '
        "Open the app if you can attend.",
        settings.FRONTEND_BASE_URL,
    )


def build_attendance_reminder_message(activity_title: str) -> str:
    """
    Build the informational three-hours-before notice sent to registered students.

    Plain ASCII only (same GSM-friendly reason as the promotion SMS): non-GSM
    characters halve the per-segment budget. The notice says when it is, how to
    release the spot, when withdrawal locks, and warns that repeated no-shows
    may affect future registration. It never claims a block has been applied.
    """
    title = activity_title.strip()
    if len(title) > _MAX_TITLE_LENGTH:
        title = title[: _MAX_TITLE_LENGTH - 3].rstrip() + "..."

    return (
        f'Campusly: You are registered for "{title}", starting in about 3 hours. '
        "If you cannot attend, withdraw in the app before the 1-hour cutoff so "
        "someone else can take the spot. Repeated no-shows may block future "
        f"registration: {settings.FRONTEND_BASE_URL}"
    )


def build_attendance_reminder_push(activity_title: str) -> tuple[str, str, str]:
    """Build the short browser-push companion to the reminder notice."""
    title = activity_title.strip()
    if len(title) > _MAX_TITLE_LENGTH:
        title = title[: _MAX_TITLE_LENGTH - 3].rstrip() + "..."

    return (
        _REMINDER_PUSH_TITLE,
        f'Registered for "{title}" in about 3 hours. Cannot attend? Withdraw '
        "before the 1-hour cutoff. No-shows may block future registration.",
        settings.FRONTEND_BASE_URL,
    )


def build_activity_published_push(activity_title: str) -> tuple[str, str, str]:
    """
    Build (title, message, target_url) for the broadcast sent when a new
    activity goes live. Kept short for Webpushr's 100/255/255 limits.
    """
    title = activity_title.strip()
    if len(title) > _MAX_TITLE_LENGTH:
        title = title[: _MAX_TITLE_LENGTH - 3].rstrip() + "..."

    return (
        _PUBLISH_PUSH_TITLE,
        f'New activity: "{title}" is now published. Open the app to check details.',
        settings.FRONTEND_BASE_URL,
    )


def build_fcm_data(event_type: str, activity_id: int) -> dict[str, str]:
    """Generic FCM routing data: internal numeric activity id and event type only."""
    return {
        "type": event_type,
        "activity_id": str(int(activity_id)),
    }


async def _claim_delivery(
    event_type: str,
    activity_id: int,
    recipient_key: str,
    channel: str,
) -> bool:
    """Claim one channel delivery; False means another worker already sent it."""
    dedupe_key = build_delivery_key(event_type, activity_id, recipient_key, channel)
    return await claim_notification_delivery(
        dedupe_key=dedupe_key,
        event_type=event_type,
        activity_id=activity_id,
        recipient_key=recipient_key,
        channel=channel,
    )


async def _mark_delivery(
    event_type: str,
    activity_id: int,
    recipient_key: str,
    channel: str,
    status: str,
) -> None:
    await mark_notification_delivery(
        build_delivery_key(event_type, activity_id, recipient_key, channel),
        status,
    )


async def _deliver_fcm_for_user(
    user_id: str,
    *,
    event_type: str,
    activity_id: int,
    title: str,
    body: str,
    tokens: list[str] | None = None,
) -> bool:
    """Claim and send an FCM event to one user's registered Android tokens."""
    if not settings.FCM_ENABLED:
        return False

    recipient_key = f"user:{user_id}"
    if not await _claim_delivery(event_type, activity_id, recipient_key, _CHANNEL_FCM):
        logger.info(
            "FCM push skipped for user %s (%s/%s): already claimed",
            user_id,
            event_type,
            activity_id,
        )
        return False

    status = "failed"
    try:
        if tokens is None:
            async with async_session_maker() as session:
                tokens = await list_tokens_for_user(session, user_id)
        if not tokens:
            status = "skipped"
            logger.info("FCM push skipped for user %s: no registered device", user_id)
            return False

        summary = await send_fcm_notification(
            tokens,
            title=title,
            body=body,
            data=build_fcm_data(event_type, activity_id),
        )
        if summary.invalid_tokens:
            async with async_session_maker() as session:
                removed = await remove_push_tokens(session, summary.invalid_tokens)
            logger.info("Removed %s invalid FCM token(s)", removed)

        if summary.sent > 0:
            status = "sent"
            return True
        if summary.skipped and summary.failed == 0 and summary.sent == 0:
            status = "skipped"
        return False
    except Exception as exc:
        logger.error(
            "Failed to send FCM push (user=%s, event=%s, activity=%s): %s",
            user_id,
            event_type,
            activity_id,
            exc,
            exc_info=True,
        )
        return False
    finally:
        await _mark_delivery(
            event_type, activity_id, recipient_key, _CHANNEL_FCM, status
        )


async def notify_waitlist_promoted(student_id: int, activity_id: int) -> bool:
    """
    Notify a student that they were promoted from the waitlist to registered.

    Sends the same promotion notice through every applicable channel:
    - SMS to a valid phone number,
    - email to the address on the student's user account (rate-limited queue),
    - a one-by-one browser push to the CAMS user id tagged in Webpushr
      (rate-limited queue),
    - Android FCM push to registered devices.

    Each channel is best-effort: a missing phone/email/user id skips only that
    channel, and provider failures are logged rather than raised. Email, push
    and FCM never change the return value, which stays SMS-based for
    compatibility. A persistent delivery claim prevents duplicate sends per
    event/channel/recipient across workers.
    """
    try:
        async with async_session_maker() as session:
            student = await session.get(Student, student_id)
            activity = await session.get(Activity, activity_id)
            user_id = getattr(student, "user_id", None)
            user = await session.get(User, user_id) if user_id else None

        if not student or not activity:
            logger.warning(
                f"Promotion notification skipped: student {student_id} or activity {activity_id} not found"
            )
            return False

        # One notice for all channels, so SMS, email and push say the same thing.
        message = build_waitlist_promoted_message(activity.title)
        recipient_key = f"student:{student_id}"

        phone = normalize_phone(student.phone)
        sms_sent = False
        if phone:
            if await _claim_delivery(
                _EVENT_WAITLIST_PROMOTED, activity_id, recipient_key, _CHANNEL_SMS
            ):
                try:
                    sms_sent = await send_sms(phone, message)
                except Exception as exc:
                    logger.error(
                        f"Failed to send promotion SMS (student={student_id}): {exc}",
                        exc_info=True,
                    )
                    sms_sent = False
                await _mark_delivery(
                    _EVENT_WAITLIST_PROMOTED,
                    activity_id,
                    recipient_key,
                    _CHANNEL_SMS,
                    "sent" if sms_sent else "failed",
                )
            else:
                logger.info(
                    f"Promotion SMS skipped for student {student_id}: duplicate delivery"
                )
        else:
            logger.info(
                f"Promotion SMS skipped for student {student_id}: no valid phone number"
            )

        email = getattr(user, "email", None)
        if email:
            if await _claim_delivery(
                _EVENT_WAITLIST_PROMOTED, activity_id, recipient_key, _CHANNEL_EMAIL
            ):
                try:
                    queued = await enqueue_waitlist_promoted_email(str(email), message)
                    await _mark_delivery(
                        _EVENT_WAITLIST_PROMOTED,
                        activity_id,
                        recipient_key,
                        _CHANNEL_EMAIL,
                        "sent" if queued else "failed",
                    )
                except Exception as e:
                    logger.error(
                        f"Failed to send promotion email (student={student_id}): {e}",
                        exc_info=True,
                    )
                    await _mark_delivery(
                        _EVENT_WAITLIST_PROMOTED,
                        activity_id,
                        recipient_key,
                        _CHANNEL_EMAIL,
                        "failed",
                    )
            else:
                logger.info(
                    f"Promotion email skipped for student {student_id}: duplicate delivery"
                )
        else:
            logger.info(
                f"Promotion email skipped for student {student_id}: no user email"
            )

        # Browser push goes to the CAMS user id the frontend tagged in Webpushr.
        # enqueue_push is fast (no network I/O here): the Webpushr worker drains
        # the queue at one send per second, retrying rate-limited sends.
        if user_id:
            user_recipient_key = f"user:{user_id}"
            title, push_message, target_url = build_waitlist_promoted_push(activity.title)
            if await _claim_delivery(
                _EVENT_WAITLIST_PROMOTED,
                activity_id,
                user_recipient_key,
                _CHANNEL_WEBPUSHR,
            ):
                try:
                    queued = await enqueue_push(str(user_id), title, push_message, target_url)
                    await _mark_delivery(
                        _EVENT_WAITLIST_PROMOTED,
                        activity_id,
                        user_recipient_key,
                        _CHANNEL_WEBPUSHR,
                        "sent" if queued else "failed",
                    )
                except Exception as exc:
                    logger.error(
                        f"Failed to queue promotion browser push (student={student_id}): {exc}",
                        exc_info=True,
                    )
                    await _mark_delivery(
                        _EVENT_WAITLIST_PROMOTED,
                        activity_id,
                        user_recipient_key,
                        _CHANNEL_WEBPUSHR,
                        "failed",
                    )
            else:
                logger.info(
                    f"Promotion browser push skipped for student {student_id}: duplicate delivery"
                )

            await _deliver_fcm_for_user(
                str(user_id),
                event_type=_EVENT_WAITLIST_PROMOTED,
                activity_id=activity_id,
                title=title,
                body=push_message,
            )

        return sms_sent

    except Exception as e:
        logger.error(
            f"Failed to send promotion notification (student={student_id}, activity={activity_id}): {e}",
            exc_info=True,
        )
        return False


def notify_waitlist_promoted_background(student_id: int, activity_id: int) -> None:
    """Fire-and-forget version of `notify_waitlist_promoted`. Call AFTER commit."""
    _run_in_background(notify_waitlist_promoted(student_id, activity_id))


async def notify_activity_reminder(student_id: int, activity_id: int) -> bool:
    """
    Send the informational three-hours-before reminder to one registered student.

    Same four channels as a promotion, same best-effort rules: a missing phone,
    user email, Webpushr tag or FCM device skips only that channel, and provider
    failures are logged rather than raised. The return value stays SMS-based.
    """
    try:
        async with async_session_maker() as session:
            student = await session.get(Student, student_id)
            activity = await session.get(Activity, activity_id)
            user_id = getattr(student, "user_id", None)
            user = await session.get(User, user_id) if user_id else None

        if not student or not activity:
            logger.warning(
                f"Activity reminder skipped: student {student_id} or activity {activity_id} not found"
            )
            return False

        message = build_attendance_reminder_message(activity.title)
        recipient_key = f"student:{student_id}"

        phone = normalize_phone(student.phone)
        sms_sent = False
        if phone:
            if await _claim_delivery(
                _EVENT_ACTIVITY_REMINDER, activity_id, recipient_key, _CHANNEL_SMS
            ):
                try:
                    sms_sent = await send_sms(phone, message)
                except Exception as exc:
                    logger.error(
                        f"Failed to send activity reminder SMS (student={student_id}): {exc}",
                        exc_info=True,
                    )
                    sms_sent = False
                await _mark_delivery(
                    _EVENT_ACTIVITY_REMINDER,
                    activity_id,
                    recipient_key,
                    _CHANNEL_SMS,
                    "sent" if sms_sent else "failed",
                )
            else:
                logger.info(
                    f"Activity reminder SMS skipped for student {student_id}: duplicate delivery"
                )
        else:
            logger.info(
                f"Activity reminder SMS skipped for student {student_id}: no valid phone number"
            )

        email = getattr(user, "email", None)
        if email:
            if await _claim_delivery(
                _EVENT_ACTIVITY_REMINDER, activity_id, recipient_key, _CHANNEL_EMAIL
            ):
                try:
                    queued = await enqueue_activity_reminder_email(str(email), message)
                    await _mark_delivery(
                        _EVENT_ACTIVITY_REMINDER,
                        activity_id,
                        recipient_key,
                        _CHANNEL_EMAIL,
                        "sent" if queued else "failed",
                    )
                except Exception as e:
                    logger.error(
                        f"Failed to send activity reminder email (student={student_id}): {e}",
                        exc_info=True,
                    )
                    await _mark_delivery(
                        _EVENT_ACTIVITY_REMINDER,
                        activity_id,
                        recipient_key,
                        _CHANNEL_EMAIL,
                        "failed",
                    )
            else:
                logger.info(
                    f"Activity reminder email skipped for student {student_id}: duplicate delivery"
                )
        else:
            logger.info(
                f"Activity reminder email skipped for student {student_id}: no user email"
            )

        if user_id:
            user_recipient_key = f"user:{user_id}"
            title, push_message, target_url = build_attendance_reminder_push(activity.title)
            if await _claim_delivery(
                _EVENT_ACTIVITY_REMINDER,
                activity_id,
                user_recipient_key,
                _CHANNEL_WEBPUSHR,
            ):
                try:
                    queued = await enqueue_push(str(user_id), title, push_message, target_url)
                    await _mark_delivery(
                        _EVENT_ACTIVITY_REMINDER,
                        activity_id,
                        user_recipient_key,
                        _CHANNEL_WEBPUSHR,
                        "sent" if queued else "failed",
                    )
                except Exception as exc:
                    logger.error(
                        f"Failed to queue activity reminder browser push (student={student_id}): {exc}",
                        exc_info=True,
                    )
                    await _mark_delivery(
                        _EVENT_ACTIVITY_REMINDER,
                        activity_id,
                        user_recipient_key,
                        _CHANNEL_WEBPUSHR,
                        "failed",
                    )
            else:
                logger.info(
                    f"Activity reminder browser push skipped for student {student_id}: duplicate delivery"
                )

            await _deliver_fcm_for_user(
                str(user_id),
                event_type=_EVENT_ACTIVITY_REMINDER,
                activity_id=activity_id,
                title=title,
                body=push_message,
            )

        return sms_sent

    except Exception as e:
        logger.error(
            f"Failed to send activity reminder (student={student_id}, activity={activity_id}): {e}",
            exc_info=True,
        )
        return False


def notify_activity_reminder_background(student_id: int, activity_id: int) -> None:
    """Fire-and-forget version of `notify_activity_reminder`. Call AFTER commit."""
    _run_in_background(notify_activity_reminder(student_id, activity_id))


async def _notify_activity_published_fcm(activity_id: int, activity_title: str) -> int:
    """Fan out a published-activity FCM push to active users with devices."""
    if not settings.FCM_ENABLED:
        return 0
    try:
        async with async_session_maker() as session:
            tokens_by_user = await list_tokens_for_active_users(session)
    except Exception as exc:
        logger.error(
            f"Failed to load FCM recipients for published activity {activity_id}: {exc}",
            exc_info=True,
        )
        return 0

    if not tokens_by_user:
        logger.info(
            f"Published-activity FCM skipped (activity={activity_id}): no registered active devices"
        )
        return 0

    title, message, _ = build_activity_published_push(activity_title)
    sent = 0
    for user_id, tokens in tokens_by_user.items():
        delivered = await _deliver_fcm_for_user(
            str(user_id),
            event_type=_EVENT_ACTIVITY_PUBLISHED,
            activity_id=activity_id,
            title=title,
            body=message,
            tokens=tokens,
        )
        if delivered:
            sent += 1
    return sent


async def notify_activity_published(activity_id: int, activity_title: str) -> bool:
    """
    Announce a newly published activity.

    Browser push uses Webpushr's `/notification/send/all` endpoint: ONE API call
    reaches every subscriber. Android FCM fan-out goes to all active users with
    a registered device token. Both channels are claimed independently so a
    duplicate worker run cannot repeat a broadcast.

    Returns True if the Webpushr broadcast was queued (backwards-compatible).
    Never raises.
    """
    webpushr_queued = False
    if not settings.WEBPUSHR_ENABLED:
        logger.info("Webpushr disabled; skipping published-activity push broadcast")
    else:
        title, message, target_url = build_activity_published_push(activity_title)
        if await _claim_delivery(
            _EVENT_ACTIVITY_PUBLISHED, activity_id, "broadcast", _CHANNEL_WEBPUSHR
        ):
            try:
                webpushr_queued = await enqueue_broadcast(title, message, target_url)
                if webpushr_queued:
                    logger.info(f"Activity {activity_id} published: broadcast push queued")
                await _mark_delivery(
                    _EVENT_ACTIVITY_PUBLISHED,
                    activity_id,
                    "broadcast",
                    _CHANNEL_WEBPUSHR,
                    "sent" if webpushr_queued else "failed",
                )
            except Exception as e:
                logger.error(
                    f"Failed to queue published-activity broadcast (activity={activity_id}): {e}",
                    exc_info=True,
                )
                await _mark_delivery(
                    _EVENT_ACTIVITY_PUBLISHED,
                    activity_id,
                    "broadcast",
                    _CHANNEL_WEBPUSHR,
                    "failed",
                )
        else:
            logger.info(
                f"Published-activity Webpushr broadcast skipped (activity={activity_id}): duplicate delivery"
            )

    try:
        await _notify_activity_published_fcm(activity_id, activity_title)
    except Exception as exc:
        logger.error(
            f"Failed to send published-activity FCM fan-out (activity={activity_id}): {exc}",
            exc_info=True,
        )
    return webpushr_queued


def notify_activity_published_background(activity_id: int, activity_title: str) -> None:
    """Fire-and-forget broadcast. Call AFTER the publish transaction commits."""
    _run_in_background(notify_activity_published(activity_id, activity_title))
