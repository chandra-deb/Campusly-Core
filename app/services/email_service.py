"""
Email service — transactional email provider integration.

Supports multiple providers (SendCloud, Resend, SMTP) behind a single
interface. Switch providers using `EMAIL_PROVIDER` in environment settings.
When EMAIL_PROVIDER=resend and SMTP credentials are configured, Resend is used
until the shared daily counter reaches RESEND_DAILY_LIMIT (UTC day), then SMTP
takes over for the rest of the day (both auth and notification email). No SMTP
quota is tracked.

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
import smtplib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from enum import Enum
from typing import Coroutine

import httpx
import resend
from redis.exceptions import RedisError
from app.core.config import settings
from app.services.email_templates import render_code_email, render_notice_email

logger = logging.getLogger(__name__)

# Timeout for university SMTP connections, matching the outreach tool.
SMTP_TIMEOUT_SECONDS = 45.0

# Atomically reserve one Resend send for today's key, setting an expiry if the
# key is new. Returns 1 when allowed, 0 when today's limit is already reached.
_RESEND_QUOTA_SCRIPT = """
local count = tonumber(redis.call('GET', KEYS[1]) or '0')
local limit = tonumber(ARGV[1])
if count >= limit then
    return 0
end
redis.call('INCR', KEYS[1])
if redis.call('TTL', KEYS[1]) < 0 then
    redis.call('EXPIRE', KEYS[1], ARGV[2])
end
return 1
"""

# Process-local fallback used only when the app Redis client is unavailable
# (for example the standalone connectivity script or tests).
_memory_quota_day: str | None = None
_memory_quota_count: int = 0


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


def _app_redis():
    """Return the app-wide Redis client, if the app lifespan started one."""
    try:
        from app.main import r
    except Exception:
        return None
    return r


def _resend_quota_day() -> str:
    """UTC calendar day used for Resend's daily counter."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _resend_quota_key(day: str) -> str:
    return f"email:resend:daily:{day}"


def _seconds_until_utc_midnight() -> int:
    now = datetime.now(timezone.utc)
    tomorrow = (now + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return max(60, int((tomorrow - now).total_seconds()) + 60)


def _reset_resend_memory_quota() -> None:
    """Reset the process-local quota fallback (tests)."""
    global _memory_quota_day, _memory_quota_count
    _memory_quota_day = None
    _memory_quota_count = 0


async def _reserve_resend_daily_send() -> bool:
    """Atomically reserve one Resend send for today's UTC counter.

    Returns False when the configured daily limit is reached or the quota
    store is unavailable, so the caller can route the email to SMTP instead.
    """
    limit = max(0, int(settings.RESEND_DAILY_LIMIT))
    if limit <= 0:
        return False

    day = _resend_quota_day()
    ttl = _seconds_until_utc_midnight()
    client = _app_redis()
    if client is not None:
        try:
            allowed = await client.eval(
                _RESEND_QUOTA_SCRIPT, 1, _resend_quota_key(day), limit, ttl
            )
            return bool(int(allowed))
        except (RedisError, OSError, ValueError, TypeError):
            logger.warning(
                "Resend daily quota store unavailable; routing to SMTP fallback",
                exc_info=True,
            )
            return False

    global _memory_quota_day, _memory_quota_count
    if _memory_quota_day != day:
        _memory_quota_day = day
        _memory_quota_count = 0
    if _memory_quota_count >= limit:
        return False
    _memory_quota_count += 1
    return True


async def _mark_resend_daily_exhausted() -> None:
    """Pin today's counter to the limit after a provider rate-limit response."""
    limit = max(0, int(settings.RESEND_DAILY_LIMIT))
    if limit <= 0:
        return

    day = _resend_quota_day()
    ttl = _seconds_until_utc_midnight()
    client = _app_redis()
    if client is not None:
        try:
            await client.set(_resend_quota_key(day), limit, ex=ttl)
            return
        except (RedisError, OSError, ValueError, TypeError):
            logger.warning(
                "Could not mark Resend daily quota exhausted in Redis",
                exc_info=True,
            )

    global _memory_quota_day, _memory_quota_count
    _memory_quota_day = day
    _memory_quota_count = limit


def _smtp_from_email() -> str:
    return (settings.SMTP_FROM_EMAIL or settings.SMTP_USER or "").strip()


def _smtp_configured() -> bool:
    return bool(
        settings.SMTP_HOST
        and settings.SMTP_USER
        and settings.SMTP_PASSWORD
        and _smtp_from_email()
    )


async def _send_email_resend_with_smtp_fallback(
    to: str, subject: str, html_content: str
) -> _EmailOutcome:
    """Use Resend while today's budget allows, then university SMTP.

    Called only when SMTP fallback is configured. The SMTP path is
    intentionally uncapped here. If Resend returns a rate limit, mark the rest
    of the UTC day exhausted and try SMTP for this email.
    """
    if not settings.RESEND_API_KEY:
        logger.warning(
            "Resend API key not configured; routing email to SMTP fallback"
        )
        return await _send_email_smtp(to, subject, html_content)

    if await _reserve_resend_daily_send():
        outcome = await _send_email_resend(to, subject, html_content)
        if outcome is not _EmailOutcome.RATE_LIMITED:
            return outcome
        await _mark_resend_daily_exhausted()
        logger.warning(
            f"Resend rate limit reached; falling back to SMTP for {to}"
        )
        return await _send_email_smtp(to, subject, html_content)

    return await _send_email_smtp(to, subject, html_content)


async def _send_email_detailed(to: str, subject: str, html_content: str) -> _EmailOutcome:
    """Provider dispatch that distinguishes rate limits from hard failures.

    The queue worker uses this so it can retry only rate-limited sends. Other
    callers use `_send_email`, the boolean wrapper below.
    """
    provider = settings.EMAIL_PROVIDER.lower()

    if provider == "sendcloud":
        return await _send_email_sendcloud(to, subject, html_content)

    if provider == "resend":
        if _smtp_configured():
            return await _send_email_resend_with_smtp_fallback(
                to, subject, html_content
            )
        return await _send_email_resend(to, subject, html_content)

    if provider == "smtp":
        return await _send_email_smtp(to, subject, html_content)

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


def _send_email_smtp_sync(
    to: str, subject: str, html_content: str, from_email: str
) -> None:
    """Blocking SMTP_SSL delivery, run in a worker thread."""
    msg = EmailMessage()
    if settings.SMTP_FROM_NAME:
        msg["From"] = formataddr((settings.SMTP_FROM_NAME, from_email))
    else:
        msg["From"] = from_email
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    msg_id_domain = from_email.rsplit("@", 1)[-1] if "@" in from_email else None
    msg["Message-ID"] = make_msgid(domain=msg_id_domain)
    msg.set_content(html_content, subtype="html")

    with smtplib.SMTP_SSL(
        settings.SMTP_HOST,
        settings.SMTP_PORT,
        timeout=SMTP_TIMEOUT_SECONDS,
    ) as smtp:
        smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        smtp.send_message(msg)


async def _send_email_smtp(to: str, subject: str, html_content: str) -> _EmailOutcome:
    """Send an email via the configured SMTP_SSL mailbox.

    Uses the same "log instead of send" behavior as the other providers when
    credentials are missing. 4xx SMTP responses are classified as transient
    rate limits so the notification queue can retry them; everything else is a
    hard failure. Never raises.
    """
    from_email = _smtp_from_email()
    if not _smtp_configured():
        logger.warning(
            "SMTP credentials not configured. Email NOT sent.\n"
            f"  To: {to}\n"
            f"  Subject: {subject}\n"
            f"  Body: {html_content}"
        )
        return _EmailOutcome.SUCCESS

    try:
        await asyncio.to_thread(
            _send_email_smtp_sync, to, subject, html_content, from_email
        )
        logger.info(f"Email sent successfully via SMTP to {to}: {subject}")
        return _EmailOutcome.SUCCESS
    except smtplib.SMTPResponseException as e:
        try:
            code = int(getattr(e, "smtp_code", 0) or 0)
        except (TypeError, ValueError):
            code = 0
        if 400 <= code < 500:
            logger.warning(
                f"SMTP transient error sending to {to}: "
                f"code={code}, error={getattr(e, 'smtp_error', e)}"
            )
            return _EmailOutcome.RATE_LIMITED
        logger.error(
            f"SMTP error sending to {to}: "
            f"code={code}, error={getattr(e, 'smtp_error', e)}"
        )
        return _EmailOutcome.FAILURE
    except smtplib.SMTPRecipientsRefused as e:
        recipients = getattr(e, "recipients", {}) or {}
        codes = []
        for result in recipients.values():
            try:
                codes.append(int(result[0]))
            except (IndexError, TypeError, ValueError):
                continue
        if codes and all(400 <= code < 500 for code in codes):
            logger.warning(
                f"SMTP transient recipient error sending to {to}: {recipients}"
            )
            return _EmailOutcome.RATE_LIMITED
        logger.error(f"SMTP recipient error sending to {to}: {recipients}")
        return _EmailOutcome.FAILURE
    except smtplib.SMTPException as e:
        logger.error(f"SMTP error sending to {to}: {e}")
        return _EmailOutcome.FAILURE
    except (OSError, TimeoutError) as e:
        logger.error(f"SMTP connection error sending to {to}: {e}")
        return _EmailOutcome.FAILURE
    except Exception as e:
        logger.error(f"Unexpected error sending email via SMTP to {to}: {e}")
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
    brand = settings.APP_NAME
    escaped_brand = html.escape(brand)
    subject = f"{brand} — Verify Your Email"
    html_content = render_code_email(
        heading="Verify your email address",
        preheader=f"Your {brand} verification code is ready.",
        intro_html=(
            f"Welcome to <strong>{escaped_brand}</strong>! Thank you for registering. "
            "Use the following code to verify your email address:"
        ),
        code=code,
        details_html=(
            '<p style="margin:0 0 14px;font-size:14px;line-height:1.65;color:#666666;">'
            "Enter this code in the app to complete your registration. "
            f"This code expires in {settings.EMAIL_VERIFICATION_EXPIRE_MINUTES} minutes.</p>"
            '<p style="margin:0;font-size:13px;line-height:1.6;color:#999999;">'
            "If you didn't create an account, you can safely ignore this email.</p>"
        ),
        footer_note=(
            f"You received this email because this address was used to sign up for {brand}."
        ),
    )
    return await _send_email(to, subject, html_content)


def _email_heading(subject: str) -> str:
    """Strip the '<brand> — ' prefix so the email <h1> shows just the topic."""
    prefix = f"{settings.APP_NAME} — "
    return subject[len(prefix):] if subject.startswith(prefix) else subject


def _email_notice_text(message: str) -> str:
    """Format a shared notice for email: no brand prefix, trailing URL or missing period."""
    text = message.strip()
    for prefix in (f"{settings.APP_NAME}: ", "Campusly: "):
        if text.startswith(prefix):
            text = text[len(prefix):]
            break

    url = (settings.FRONTEND_BASE_URL or "").strip()
    if url:
        stripped = text.rstrip()
        if stripped.endswith(url):
            text = stripped[: -len(url)].rstrip(" :\n\t")

    if text and not text.endswith((".", "!", "?")):
        text += "."
    return text


def _plain_text_html(message: str, heading: str = "Notification") -> str:
    """Wrap a plain-text notice in the branded HTML layout (escapes user data)."""
    return render_notice_email(
        heading=heading,
        message=_email_notice_text(message),
        cta_url=settings.FRONTEND_BASE_URL,
        footer_note=(
            "You received this email because of activity on your "
            f"{settings.APP_NAME} account."
        ),
    )


async def _send_text_email(to: str, subject: str, message: str) -> bool:
    """Wrap a plain-text notice in branded HTML and send it via the provider."""
    return await _send_email(
        to, subject, _plain_text_html(message, _email_heading(subject))
    )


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
        to,
        f"{settings.APP_NAME} — Registration update",
        _plain_text_html(message, "Registration update"),
    )


async def enqueue_activity_reminder_email(to: str, message: str) -> bool:
    """Queue the three-hours-before reminder for rate-limited delivery."""
    return await enqueue_email(
        to,
        f"{settings.APP_NAME} — Activity reminder",
        _plain_text_html(message, "Activity reminder"),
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
    brand = settings.APP_NAME
    subject = f"{brand} — Reset Your Password"
    html_content = render_code_email(
        heading="Reset your password",
        preheader=f"Your {brand} password reset code is ready.",
        intro_html="We received a request to reset your password. Use the following code:",
        code=code,
        details_html=(
            '<p style="margin:0 0 14px;font-size:14px;line-height:1.65;color:#666666;">'
            "Enter this code in the app along with your new password. "
            f"This code expires in {settings.PASSWORD_RESET_EXPIRE_HOURS} hour(s).</p>"
            '<p style="margin:0 0 14px;font-size:14px;line-height:1.65;color:#666666;">'
            "If you didn't request a password reset, you can safely ignore this email.</p>"
            '<p style="margin:0;font-size:13px;line-height:1.6;color:#999999;">'
            "For security, this code can only be used once.</p>"
        ),
        footer_note=(
            "You received this email because a password reset was requested for "
            f"your {brand} account."
        ),
    )
    return await _send_email(to, subject, html_content)
