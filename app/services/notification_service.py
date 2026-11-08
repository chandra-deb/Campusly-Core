"""
Notification service — decides WHEN and WHAT to tell a student.

Currently supports one event:
- Waitlist promotion: a waitlisted student just became REGISTERED.

Design notes:
- Notifications are sent AFTER the database transaction commits, so a student
  is never told about a promotion that was rolled back.
- Sending is fire-and-forget (same idea as `send_email_background`): the
  withdraw/cancel request never waits for, or fails because of, an SMS.
- Each notification opens its own DB session, because the request session is
  closed by the time the background task runs.
- Not every student has a phone number; those students are silently skipped.
"""
import asyncio
import logging
from typing import Coroutine

from app.core.config import settings
from app.core.database import async_session_maker
from app.models.activity import Activity
from app.models.student import Student
from app.services.sms_service import normalize_phone, send_sms

logger = logging.getLogger(__name__)

_MAX_TITLE_LENGTH = 40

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


async def notify_waitlist_promoted(student_id: int, activity_id: int) -> bool:
    """
    SMS a student that they were promoted from the waitlist to registered.

    Returns True if an SMS was accepted by the gateway. Returns False when the
    student has no (valid) phone number or sending failed. Never raises.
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
        if not phone:
            logger.info(
                f"Promotion SMS skipped for student {student_id}: no valid phone number"
            )
            return False

        message = build_waitlist_promoted_message(activity.title)
        return await send_sms(phone, message)

    except Exception as e:
        logger.error(
            f"Failed to send promotion SMS (student={student_id}, activity={activity_id}): {e}",
            exc_info=True,
        )
        return False


def notify_waitlist_promoted_background(student_id: int, activity_id: int) -> None:
    """Fire-and-forget version of `notify_waitlist_promoted`. Call AFTER commit."""
    _run_in_background(notify_waitlist_promoted(student_id, activity_id))
