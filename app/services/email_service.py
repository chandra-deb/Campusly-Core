"""
Email service — transactional email provider integration.

Supports multiple providers (SendCloud, Resend) behind a single interface.
Switch providers using `EMAIL_PROVIDER` in environment settings.

Usage:
    await send_verification_email("user@example.com", "482917")
    await send_password_reset_email("user@example.com", "371024")
"""
import asyncio
import html
import logging
from typing import Coroutine

import httpx
import resend
from app.core.config import settings

logger = logging.getLogger(__name__)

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


async def _send_email(to: str, subject: str, html_content: str) -> bool:
    """
    Send an email using the configured provider.

    Provider is selected via `settings.EMAIL_PROVIDER`.
    """
    provider = settings.EMAIL_PROVIDER.lower()

    if provider == "sendcloud":
        return await _send_email_sendcloud(to, subject, html_content)

    if provider == "resend":
        return await _send_email_resend(to, subject, html_content)

    logger.error(f"Unsupported EMAIL_PROVIDER: {settings.EMAIL_PROVIDER}")
    return False


async def _send_email_sendcloud(to: str, subject: str, html_content: str) -> bool:
    """
    Send an email via SendCloud API.
    
    This is the low-level function that actually calls the SendCloud HTTP API.
    All other email functions should use this.
    
    Args:
        to: Recipient email address
        subject: Email subject line
        html_content: HTML body of the email
    
    Returns:
        True if email was sent successfully, False otherwise
    
    Note:
        We don't raise exceptions on failure — email sending should not
        block the main flow. The caller decides how to handle False.
    """
    # In local/dev environment, log the email instead of sending
    if not settings.SENDCLOUD_API_USER or not settings.SENDCLOUD_API_KEY:
        logger.warning(
            "SendCloud credentials not configured. Email NOT sent.\n"
            f"  To: {to}\n"
            f"  Subject: {subject}\n"
            f"  Body: {html_content}"
        )
        # Return True in dev so the flow continues (you can test with logs)
        return True
    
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
                return True
            else:
                logger.error(
                    f"SendCloud API error sending to {to}: "
                    f"status={response.status_code}, body={result}"
                )
                return False
                
    except httpx.TimeoutException:
        logger.error(f"Timeout sending email to {to}")
        return False
    except ValueError:
        logger.error(
            f"Invalid JSON response from SendCloud when sending to {to}: "
            f"status={response.status_code}, body={response.text[:500]}"
        )
        return False
    except Exception as e:
        logger.error(f"Unexpected error sending email to {to}: {e}")
        return False


async def _send_email_resend(to: str, subject: str, html_content: str) -> bool:
    """
    Send an email via Resend API.

    Uses Resend Python SDK. The SDK call is synchronous, so we run it in a
    thread to avoid blocking the event loop.
    """
    if not settings.RESEND_API_KEY:
        logger.warning(
            "Resend API key not configured. Email NOT sent.\n"
            f"  To: {to}\n"
            f"  Subject: {subject}\n"
            f"  Body: {html_content}"
        )
        return True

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
            return True

        logger.error(f"Resend API unexpected response for {to}: {result}")
        return False
    except Exception as e:
        logger.error(f"Unexpected error sending email via Resend to {to}: {e}")
        return False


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


async def _send_text_email(to: str, subject: str, message: str) -> bool:
    """Wrap a plain-text notice in escaped HTML and send it via the provider."""
    html_content = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
        <p style="font-size: 16px; line-height: 1.5; color: #1f2937;">
            {html.escape(message)}
        </p>
    </div>
    """
    return await _send_email(to, subject, html_content)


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
