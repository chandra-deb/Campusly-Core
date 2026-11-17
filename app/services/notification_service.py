"""
Notification service — decides WHEN and WHAT to tell a student.

Currently supports one event:
- Waitlist promotion: a waitlisted student just became REGISTERED.

Design notes:
- Notifications are sent AFTER the database transaction commits, so a student
  is never told about a promotion that was rolled back.
- Sending is fire-and-forget (same idea as `send_email_background`): the
  withdraw/cancel request never waits for, or fails because of, an SMS/push.
- Each notification opens its own DB session, because the request session is
  closed by the time the background task runs.
- Not every student has a phone number; those students are silently skipped.
- Browser push is supplementary and one-by-one: students without a Webpushr
  subscription simply receive nothing. It never affects the SMS result.
"""
import asyncio
import logging
from typing import Coroutine

from app.core.config import settings
from app.core.database import async_session_maker
from app.models.activity import Activity
from app.models.student import Student
from app.services.sms_service import normalize_phone, send_sms
from app.services.webpushr_service import send_push_to_user

logger = logging.getLogger(__name__)

_MAX_TITLE_LENGTH = 40
_PUSH_TITLE = "Registration update"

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


async def notify_waitlist_promoted(student_id: int, activity_id: int) -> bool:
    """
    Notify a student that they were promoted from the waitlist to registered.

    Sends an SMS (when they have a valid phone number) and, independently, a
    one-by-one browser push to their CAMS user id (when Webpushr is enabled and
    the frontend has tagged that subscriber).

    Returns True if an SMS was accepted by the gateway. Returns False when the
    student has no (valid) phone number or SMS sending failed. Push results do
    not affect this value. Never raises.
    """
    try:
        async with async_session_maker() as session:
            student = await session.get(Student, student_id)
            activity = await session.get(Activity, activity_id)

        if not student or not activity:
            logger.warning(
                f"Promotion SMS skipped: student {student_id} or activity {activity_id} not found"
            )
            return False

        phone = normalize_phone(student.phone)
        if phone:
            message = build_waitlist_promoted_message(activity.title)
            sms_sent = await send_sms(phone, message)
        else:
            logger.info(
                f"Promotion SMS skipped for student {student_id}: no valid phone number"
            )
            sms_sent = False

        # Browser push goes to the CAMS user id the frontend tagged in Webpushr.
        # It is best-effort and independent of the SMS (a student with no phone
        # should still get the push), so it never changes the SMS-based return.
        user_id = getattr(student, "user_id", None)
        if user_id:
            title, message, target_url = build_waitlist_promoted_push(activity.title)
            await send_push_to_user(str(user_id), title, message, target_url)

        return sms_sent

    except Exception as e:
        logger.error(
            f"Failed to send promotion SMS (student={student_id}, activity={activity_id}): {e}",
            exc_info=True,
        )
        return False


def notify_waitlist_promoted_background(student_id: int, activity_id: int) -> None:
    """Fire-and-forget version of `notify_waitlist_promoted`. Call AFTER commit."""
    _run_in_background(notify_waitlist_promoted(student_id, activity_id))
