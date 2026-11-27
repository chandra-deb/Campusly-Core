"""
Notification service — decides WHEN and WHAT to tell a student.

Currently supports three events:
- Waitlist promotion: a waitlisted student just became REGISTERED, notified by
  SMS, email and browser push (each channel uses the same promotion notice).
- Activity reminder: an informational notice to REGISTERED students three hours
  before the activity starts, through the same three channels.
- Activity published: broadcast to all Webpushr subscribers (one API call).

Design notes:
- Notifications are sent AFTER the database transaction commits, so a student
  is never told about a promotion that was rolled back.
- Sending is fire-and-forget (same idea as `send_email_background`): the
  withdraw/cancel request never waits for, or fails because of, an SMS/push.
- Each notification opens its own DB session, because the request session is
  closed by the time the background task runs.
- Not every student has a phone number, verified email or Webpushr tag; each
  missing destination skips only that channel.
- Email and browser push are supplementary: they never affect the SMS result.
  Both are handed to their rate-limited queues (one send per second each, with
  retry on rate_limit) rather than sent inline, so a burst of promotions
  stacks up and drains instead of being dropped by the provider.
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
from app.services.sms_service import normalize_phone, send_sms
from app.services.webpushr_service import enqueue_push, enqueue_broadcast

logger = logging.getLogger(__name__)

_MAX_TITLE_LENGTH = 40
_PUSH_TITLE = "Registration update"
_REMINDER_PUSH_TITLE = "Activity reminder"
_PUBLISH_PUSH_TITLE = "New activity"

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


async def notify_waitlist_promoted(student_id: int, activity_id: int) -> bool:
    """
    Notify a student that they were promoted from the waitlist to registered.

    Sends the same promotion notice through every applicable channel:
    - SMS to a valid phone number,
    - email to the address on the student's user account (rate-limited queue),
    - a one-by-one browser push to the CAMS user id tagged in Webpushr
      (rate-limited queue).

    Each channel is best-effort: a missing phone/email/user id skips only that
    channel, and provider failures are logged rather than raised. Email and push
    never change the return value, which stays SMS-based for compatibility.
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

        phone = normalize_phone(student.phone)
        if phone:
            sms_sent = await send_sms(phone, message)
        else:
            logger.info(
                f"Promotion SMS skipped for student {student_id}: no valid phone number"
            )
            sms_sent = False

        email = getattr(user, "email", None)
        if email:
            try:
                await enqueue_waitlist_promoted_email(str(email), message)
            except Exception as e:
                logger.error(
                    f"Failed to send promotion email (student={student_id}): {e}",
                    exc_info=True,
                )
        else:
            logger.info(
                f"Promotion email skipped for student {student_id}: no user email"
            )

        # Browser push goes to the CAMS user id the frontend tagged in Webpushr.
        # enqueue_push is fast (no network I/O here): the Webpushr worker drains
        # the queue at one send per second, retrying rate-limited sends.
        if user_id:
            title, push_message, target_url = build_waitlist_promoted_push(activity.title)
            await enqueue_push(str(user_id), title, push_message, target_url)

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

    Same three channels as a promotion, same best-effort rules: a missing phone,
    user email or Webpushr tag skips only that channel, and provider failures
    are logged rather than raised. The return value stays SMS-based.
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

        phone = normalize_phone(student.phone)
        if phone:
            sms_sent = await send_sms(phone, message)
        else:
            logger.info(
                f"Activity reminder SMS skipped for student {student_id}: no valid phone number"
            )
            sms_sent = False

        email = getattr(user, "email", None)
        if email:
            try:
                await enqueue_activity_reminder_email(str(email), message)
            except Exception as e:
                logger.error(
                    f"Failed to send activity reminder email (student={student_id}): {e}",
                    exc_info=True,
                )
        else:
            logger.info(
                f"Activity reminder email skipped for student {student_id}: no user email"
            )

        if user_id:
            title, push_message, target_url = build_attendance_reminder_push(activity.title)
            await enqueue_push(str(user_id), title, push_message, target_url)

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


async def notify_activity_published(activity_id: int, activity_title: str) -> bool:
    """
    Broadcast a browser push when an activity is published.

    Uses Webpushr's `/notification/send/all` endpoint: ONE API call reaches
    every subscriber, so there is no recipient query and no per-student
    send. Note this includes all Webpushr subscribers (not only students);
    targeting students only would require segments or per-user sends.

    Returns True if the broadcast was queued. Never raises.
    """
    if not settings.WEBPUSHR_ENABLED:
        logger.info("Webpushr disabled; skipping published-activity push broadcast")
        return False

    try:
        title, message, target_url = build_activity_published_push(activity_title)
        queued = await enqueue_broadcast(title, message, target_url)
        if queued:
            logger.info(f"Activity {activity_id} published: broadcast push queued")
        return queued
    except Exception as e:
        logger.error(
            f"Failed to queue published-activity broadcast (activity={activity_id}): {e}",
            exc_info=True,
        )
        return False


def notify_activity_published_background(activity_id: int, activity_title: str) -> None:
    """Fire-and-forget broadcast. Call AFTER the publish transaction commits."""
    _run_in_background(notify_activity_published(activity_id, activity_title))
