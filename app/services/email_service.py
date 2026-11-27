"""
Email service — transactional email provider integration.

Supports multiple providers (SendCloud, Resend) behind a single interface.
Switch providers using `EMAIL_PROVIDER` in environment settings.

Usage:
    await send_verification_email("user@example.com", "482917")
    await send_password_reset_email("user@example.com", "371024")

Notification emails (waitlist promotion and activity reminder) are queued
instead of sent inline. A single in-process worker drains the queue at
`EMAIL_SEND_INTERVAL_SEC` (default 1s), mirroring the Webpushr push queue, and
retries a provider `rate_limit` response with exponential backoff. This keeps
a burst of promotions/reminders from exceeding the email provider's send rate.
Authentication emails (verification, password reset) stay immediate: they are
user-triggered, low volume and latency-sensitive.
"""
import asyncio
import html
import logging
from dataclasses import dataclass
from enum import Enum
from typing import Coroutine

import httpx
import resend
from app.core.config import settings

logger = logging.getLogger(__name__)


class _EmailOutcome(str, Enum):
    SUCCESS = "success"
    RATE_LIMITED = "rate_limited"
    FAILURE = "failure"


@dataclass
class _EmailJob:
    to: str
    subject: str
    html_content: str
    attempts: int = 0


# Module-level queue/worker state, created lazily on first enqueue (or started
# from the app lifespan) and recreated if the event loop changes.
_email_queue: asyncio.Queue | None = None
_email_worker_task: asyncio.Task | None = None
_email_worker_loop: asyncio.AbstractEventLoop | None = None

# Sentinel telling the worker to stop after draining queued jobs.
_STOP = object()

# Strong references to background tasks so they aren't garbage-collected
# before completion. Each task removes itself from the set when done.
_background_tasks: set[asyncio.Task] = set()


def send_email_background(coro: Coroutine) -> None:
    """
    Fire-and-forget: schedule an email coroutine as a background task.

    The caller does NOT await this — it returns immediately so the
    endpoint can respond to the client without waiting for SendCloud.

    Failures are caught and logged; they never bubble up to the caller.

    Usage:
        send_email_background(send_verification_email(to, code))
    """
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_handle_email_task_done)


def _handle_email_task_done(task: asyncio.Task) -> None:
    """Callback attached to every background email task."""
    _background_tasks.discard(task)
    if task.cancelled():
        logger.warning("Background email task was cancelled")
        return
    exc = task.exception()
    if exc:
        logger.error(f"Background email task failed: {exc}", exc_info=exc)


def _looks_rate_limited(status_code: int, body: object) -> bool:
    """Classify a provider response/exception as a rate limit rather than a hard failure."""
    if status_code == 429:
        return True
    text = str(body).lower()
    return "rate limit" in text or "rate_limit" in text or "too many requests" in text


async def _send_email_detailed(to: str, subject: str, html_content: str) -> _EmailOutcome:
    """Provider dispatch that distinguishes rate limits from hard failures.

    The queue worker uses this so it can retry only rate-limited sends. Other
    callers use `_send_email`, the boolean wrapper below.
    """
    provider = settings.EMAIL_PROVIDER.lower()

    if provider == "sendcloud":
        return await _send_email_sendcloud(to, subject, html_content)

    if provider == "resend":
        return await _send_email_resend(to, subject, html_content)

    logger.error(f"Unsupported EMAIL_PROVIDER: {settings.EMAIL_PROVIDER}")
    return _EmailOutcome.FAILURE


async def _send_email(to: str, subject: str, html_content: str) -> bool:
    """Send an email using the configured provider. Never raises.

    Provider is selected via `settings.EMAIL_PROVIDER`. Kept boolean for the
    existing direct (non-queued) callers; the queue uses `_send_email_detailed`.
    """
    return await _send_email_detailed(to, subject, html_content) is _EmailOutcome.SUCCESS


async def _send_email_sendcloud(
    to: str, subject: str, html_content: str
) -> _EmailOutcome:
    """Send an email via SendCloud API and classify the outcome.

    Never raises: failures are logged so email sending cannot block the flow.
    """
    # In local/dev environment, log the email instead of sending
    if not settings.SENDCLOUD_API_USER or not settings.SENDCLOUD_API_KEY:
        logger.warning(
            "SendCloud credentials not configured. Email NOT sent.\n"
            f"  To: {to}\n"
            f"  Subject: {subject}\n"
            f"  Body: {html_content}"
        )
        # Continue in dev so flows can be tested with logs only.
        return _EmailOutcome.SUCCESS

    payload = {
        "apiUser": settings.SENDCLOUD_API_USER,
        "apiKey": settings.SENDCLOUD_API_KEY,
        "from": settings.SENDCLOUD_FROM_EMAIL,
        "fromName": settings.SENDCLOUD_FROM_NAME,
        "to": to,
        "subject": subject,
        "html": html_content,
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(settings.SENDCLOUD_API_URL, data=payload)
            result = response.json()

            send_ok = (
                response.status_code == 200
                and isinstance(result, dict)
                and result.get("result") is True
            )

            if send_ok:
                logger.info(f"Email sent successfully to {to}: {subject}")
                return _EmailOutcome.SUCCESS

            if _looks_rate_limited(response.status_code, result):
                logger.warning(
                    f"SendCloud rate limit sending to {to}: "
                    f"status={response.status_code}, body={result}"
                )
                return _EmailOutcome.RATE_LIMITED

            logger.error(
                f"SendCloud API error sending to {to}: "
                f"status={response.status_code}, body={result}"
            )
            return _EmailOutcome.FAILURE

    except httpx.TimeoutException:
        logger.error(f"Timeout sending email to {to}")
        return _EmailOutcome.FAILURE
    except ValueError:
        logger.error(
            f"Invalid JSON response from SendCloud when sending to {to}"
        )
        return _EmailOutcome.FAILURE
    except Exception as e:
        logger.error(f"Unexpected error sending email to {to}: {e}")
        return _EmailOutcome.FAILURE


async def _send_email_resend(to: str, subject: str, html_content: str) -> _EmailOutcome:
    """Send an email via Resend API and classify the outcome.

    Uses the Resend Python SDK. The SDK call is synchronous, so it runs in a
    thread to avoid blocking the event loop. Never raises.
    """
    if not settings.RESEND_API_KEY:
        logger.warning(
            "Resend API key not configured. Email NOT sent.\n"
            f"  To: {to}\n"
            f"  Subject: {subject}\n"
            f"  Body: {html_content}"
        )
        return _EmailOutcome.SUCCESS

    resend.api_key = settings.RESEND_API_KEY

    payload = {
        "from": settings.RESEND_FROM_EMAIL,
        "to": [to],
        "subject": subject,
        "html": html_content,
    }

    try:
        result = await asyncio.to_thread(resend.Emails.send, payload)
        if isinstance(result, dict) and result.get("id"):
            logger.info(f"Email sent successfully via Resend to {to}: {subject}")
            return _EmailOutcome.SUCCESS

        logger.error(f"Resend API unexpected response for {to}: {result}")
        return _EmailOutcome.FAILURE
    except Exception as e:
        # Resend SDK raises on 429; inspect status code / message so the queue
        # can back off instead of treating it as a permanent failure.
        status = getattr(e, "status_code", None) or getattr(e, "status", None)
        if status == 429 or _looks_rate_limited(0, e):
            logger.warning(f"Resend rate limit sending to {to}: {e}")
            return _EmailOutcome.RATE_LIMITED
        logger.error(f"Unexpected error sending email via Resend to {to}: {e}")
        return _EmailOutcome.FAILURE


async def send_verification_email(to: str, code: str) -> bool:
    """
    Send 6-digit email verification code to a newly registered user.
    
    Args:
        to: User's email address
        code: 6-digit verification code
    
    Returns:
        True if sent successfully
    """
    subject = f"{settings.APP_NAME} — Verify Your Email"
    html_content = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
        <h2 style="color: #2563eb;">Welcome to {settings.APP_NAME}!</h2>
        <p>Thank you for registering. Use the following code to verify your email address:</p>
        <div style="text-align: center; margin: 30px 0;">
            <div style="display: inline-block; background-color: #f3f4f6; border: 2px solid #2563eb;
                        border-radius: 8px; padding: 16px 32px; font-size: 32px; font-weight: bold;
                        letter-spacing: 8px; color: #1f2937;">
                {code}
            </div>
        </div>
        <p style="color: #6b7280; font-size: 14px;">
            Enter this code in the app to complete your registration.
            This code expires in {settings.EMAIL_VERIFICATION_EXPIRE_MINUTES} minutes.
        </p>
        <hr style="border: none; border-top: 1px solid #e5e7eb; margin: 20px 0;">
        <p style="color: #9ca3af; font-size: 12px;">
            If you didn't create an account, you can safely ignore this email.
        </p>
    </div>
    """
    return await _send_email(to, subject, html_content)


def _plain_text_html(message: str) -> str:
    """Wrap a plain-text notice in escaped HTML (activity titles are user data)."""
    return f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
        <p style="font-size: 16px; line-height: 1.5; color: #1f2937;">
            {html.escape(message)}
        </p>
    </div>
    """


async def _send_text_email(to: str, subject: str, message: str) -> bool:
    """Wrap a plain-text notice in escaped HTML and send it via the provider."""
    return await _send_email(to, subject, _plain_text_html(message))


async def send_waitlist_promoted_email(to: str, message: str) -> bool:
    """
    Email the waitlist-promotion notice to a student.

    `message` is the exact plain-text notice already used by the SMS, so every
    channel says the same thing. It is HTML-escaped here because the activity
    title is part of it and email bodies are rendered as HTML.

    Never raises; returns whether the provider accepted the message, matching
    the other email helpers.
    """
    return await _send_text_email(to, f"{settings.APP_NAME} — Registration update", message)


async def send_activity_reminder_email(to: str, message: str) -> bool:
    """
    Email the three-hours-before activity reminder to a registered student.

    Like the promotion email, this reuses the same plain-text notice as SMS so
    the channels cannot drift. Never raises.
    """
    return await _send_text_email(to, f"{settings.APP_NAME} — Activity reminder", message)


# ---------------------------------------------------------------------------
# Rate-limited notification email queue
# ---------------------------------------------------------------------------

async def enqueue_email(to: str, subject: str, html_content: str) -> bool:
    """Queue an email for rate-limited delivery. Returns True if queued."""
    if not to:
        logger.warning("Email skipped: empty recipient")
        return False
    _ensure_email_worker()
    queue = _email_queue
    assert queue is not None
    if queue.maxsize and queue.full():
        logger.error(f"Email queue full ({queue.maxsize}); dropping email to {to}")
        return False
    await queue.put(_EmailJob(to, subject, html_content))
    logger.info(f"Email queued to {to} (depth={queue.qsize()})")
    return True


async def enqueue_waitlist_promoted_email(to: str, message: str) -> bool:
    """Queue the waitlist-promotion notice for rate-limited delivery."""
    return await enqueue_email(
        to, f"{settings.APP_NAME} — Registration update", _plain_text_html(message)
    )


async def enqueue_activity_reminder_email(to: str, message: str) -> bool:
    """Queue the three-hours-before reminder for rate-limited delivery."""
    return await enqueue_email(
        to, f"{settings.APP_NAME} — Activity reminder", _plain_text_html(message)
    )


def queued_email_count() -> int:
    """Number of emails still waiting in the queue (tests/monitoring)."""
    return _email_queue.qsize() if _email_queue is not None else 0


def _ensure_email_worker() -> None:
    """Start the queue worker for the running loop if it isn't already running."""
    global _email_queue, _email_worker_task, _email_worker_loop
    loop = asyncio.get_running_loop()
    if (
        _email_queue is not None
        and _email_worker_loop is loop
        and _email_worker_task is not None
        and not _email_worker_task.done()
    ):
        return
    _email_queue = asyncio.Queue(maxsize=settings.EMAIL_QUEUE_MAXSIZE)
    _email_worker_loop = loop
    _email_worker_task = asyncio.create_task(_email_worker())
    logger.info(
        f"Email queue worker started (interval={settings.EMAIL_SEND_INTERVAL_SEC}s)"
    )


def start_email_worker() -> None:
    """Start the worker at app startup so it is ready before the first email."""
    _ensure_email_worker()


async def _deliver_email_with_retry(job: _EmailJob) -> None:
    """Send one email, retrying only rate_limit with exponential backoff."""
    while True:
        outcome = await _send_email_detailed(job.to, job.subject, job.html_content)
        if outcome is not _EmailOutcome.RATE_LIMITED:
            return
        if job.attempts >= settings.EMAIL_MAX_RETRIES:
            logger.error(
                f"Email to {job.to} exhausted {settings.EMAIL_MAX_RETRIES} "
                "rate-limit retries; dropping"
            )
            return
        job.attempts += 1
        delay = settings.EMAIL_RETRY_BASE_DELAY_SEC * (2 ** (job.attempts - 1))
        logger.warning(
            f"Email to {job.to} rate limited; "
            f"retry {job.attempts}/{settings.EMAIL_MAX_RETRIES} in {delay:.1f}s"
        )
        await asyncio.sleep(delay)


async def _email_worker() -> None:
    """Drain the queue serially, spacing sends by the configured interval."""
    queue = _email_queue
    assert queue is not None
    try:
        while True:
            job = await queue.get()
            try:
                if job is _STOP:
                    return
                await _deliver_email_with_retry(job)
            finally:
                queue.task_done()

            interval = max(0.0, settings.EMAIL_SEND_INTERVAL_SEC)
            if interval:
                await asyncio.sleep(interval)
    except asyncio.CancelledError:
        logger.info("Email queue worker cancelled")
        raise


async def stop_email_worker() -> None:
    """Let queued emails drain (up to EMAIL_SHUTDOWN_DRAIN_SEC), then stop."""
    global _email_worker_task, _email_queue, _email_worker_loop
    task = _email_worker_task
    if task is not None and not task.done() and _email_queue is not None:
        try:
            _email_queue.put_nowait(_STOP)
        except asyncio.QueueFull:
            pass  # too many pending emails; fall through to timeout/cancel
        try:
            await asyncio.wait_for(task, timeout=settings.EMAIL_SHUTDOWN_DRAIN_SEC)
        except asyncio.TimeoutError:
            logger.warning("Email queue did not drain in time; cancelling worker")
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    _email_worker_task = None
    _email_queue = None
    _email_worker_loop = None
    logger.info("Email queue worker stopped")


async def send_password_reset_email(to: str, code: str) -> bool:
    """
    Send 6-digit password reset code to a user.
    
    Args:
        to: User's email address
        code: 6-digit reset code
    
    Returns:
        True if sent successfully
    """
    subject = f"{settings.APP_NAME} — Reset Your Password"
    html_content = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
        <h2 style="color: #2563eb;">Password Reset Request</h2>
        <p>We received a request to reset your password. Use the following code:</p>
        <div style="text-align: center; margin: 30px 0;">
            <div style="display: inline-block; background-color: #fef2f2; border: 2px solid #dc2626;
                        border-radius: 8px; padding: 16px 32px; font-size: 32px; font-weight: bold;
                        letter-spacing: 8px; color: #1f2937;">
                {code}
            </div>
        </div>
        <p style="color: #6b7280; font-size: 14px;">
            Enter this code in the app along with your new password.
            This code expires in {settings.PASSWORD_RESET_EXPIRE_HOURS} hour(s).
        </p>
        <p style="color: #6b7280; font-size: 14px;">
            If you didn't request a password reset, you can safely ignore this email.
        </p>
        <hr style="border: none; border-top: 1px solid #e5e7eb; margin: 20px 0;">
        <p style="color: #9ca3af; font-size: 12px;">
            For security, this code can only be used once.
        </p>
    </div>
    """
    return await _send_email(to, subject, html_content)
