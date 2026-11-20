"""
Webpushr service — low-level browser push provider integration.

This module knows HOW to send a push (provider details, payload, response
handling). It does NOT decide WHEN or WHOM — that lives in
`notification_service.py`.

Two delivery modes:

- Per-user push: addressed by the custom attribute the frontend tags once
  after login (`webpushr('attributes', {"cams_user_id": "<CAMS User.id>"})`).
  Uses `POST /notification/send/attribute` with the target nested under an
  `attribute` object, as required by Webpushr's API.
- Broadcast: one request to `POST /notification/send/all`, which reaches
  **every Webpushr subscriber** (not only students). Used for activity-publication
  announcements because it is a single API call.

Both go through a single in-process queue that drains at
`WEBPUSHR_SEND_INTERVAL_SEC` (default 1s), respecting Webpushr's 1
request/second limit. A `rate_limit` response is retried with exponential
backoff up to `WEBPUSHR_MAX_RETRIES`, then dropped and logged.

Caveats:
- The queue is in-memory and per-process. A hard restart loses queued pushes,
  and multiple API worker processes each have their own 1/sec queue.
- `/send/all` targets every subscriber, including admins and stale browsers;
  it cannot be filtered by our own database.
- `WEBPUSHR_ENABLED=false` (default): the payload is logged, nothing is sent.
"""
import asyncio
import logging
from dataclasses import dataclass
from enum import Enum

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

# Webpushr character limits (provider docs: "Send Push to All Subscribers").
_MAX_TITLE_LENGTH = 100
_MAX_MESSAGE_LENGTH = 255
_MAX_URL_LENGTH = 255


def _truncate(value: str, limit: int) -> str:
    """Keep payloads inside Webpushr's character limits."""
    text = str(value).strip()
    return text if len(text) <= limit else text[:limit]


class _SendOutcome(str, Enum):
    SUCCESS = "success"
    RATE_LIMITED = "rate_limited"
    FAILURE = "failure"


@dataclass
class _PushJob:
    title: str
    message: str
    target_url: str
    user_id: str | None = None
    broadcast: bool = False
    attempts: int = 0


# Module-level queue/worker state. Created lazily on first enqueue (or started
# explicitly from the app lifespan) and recreated if the event loop changes.
_queue: asyncio.Queue | None = None
_worker_task: asyncio.Task | None = None
_worker_loop: asyncio.AbstractEventLoop | None = None

# One shared HTTP client for connection pooling. Recreated when the client
# factory or event loop changes (tests swap in a MockTransport factory).
_client: httpx.AsyncClient | None = None
_client_factory = None
_client_loop: asyncio.AbstractEventLoop | None = None

# Sentinel used to tell the worker to stop after draining queued jobs.
_STOP = object()


async def _get_client() -> httpx.AsyncClient:
    """Return a pooled httpx client, recreating it if the factory/loop changed."""
    global _client, _client_factory, _client_loop
    loop = asyncio.get_running_loop()
    factory = httpx.AsyncClient
    if (
        _client is None
        or _client.is_closed
        or _client_factory is not factory
        or _client_loop is not loop
    ):
        _client = factory(timeout=10.0)
        _client_factory = factory
        _client_loop = loop
    return _client


async def _post_push(url: str, payload: dict, label: str) -> _SendOutcome:
    """POST one payload to Webpushr and classify the response. Never raises."""
    headers = {
        "webpushrKey": settings.WEBPUSHR_KEY,
        "webpushrAuthToken": settings.WEBPUSHR_AUTH_TOKEN,
        "Content-Type": "application/json",
    }
    try:
        client = await _get_client()
        response = await client.post(url, json=payload, headers=headers)

        # Webpushr returns HTTP 200 with {"status": "failure", "type": ...}
        # for many errors, so the body — not just the status code — decides.
        try:
            result = response.json()
        except ValueError:
            result = None

        success = (
            response.is_success
            and isinstance(result, dict)
            and result.get("status") == "success"
        )
        if success:
            logger.info(f"Webpushr push accepted for {label}")
            return _SendOutcome.SUCCESS

        failure_type = result.get("type") if isinstance(result, dict) else "unknown"
        if response.status_code == 429 or failure_type == "rate_limit":
            logger.warning(
                f"Webpushr rate limit for {label}: "
                f"status={response.status_code}, body={response.text[:500]}"
            )
            return _SendOutcome.RATE_LIMITED

        logger.error(
            f"Webpushr push failed for {label}: "
            f"status={response.status_code}, type={failure_type}, "
            f"body={response.text[:500]}"
        )
        return _SendOutcome.FAILURE

    except httpx.TimeoutException:
        logger.error(f"Timeout sending Webpushr push to {label}")
        return _SendOutcome.FAILURE
    except Exception as e:
        logger.error(f"Unexpected error sending Webpushr push to {label}: {e}")
        return _SendOutcome.FAILURE


def _base_payload(job: _PushJob) -> dict:
    return {
        "title": _truncate(job.title, _MAX_TITLE_LENGTH),
        "message": _truncate(job.message, _MAX_MESSAGE_LENGTH),
        "target_url": _truncate(job.target_url, _MAX_URL_LENGTH),
        "name": "CAMS",
    }


async def _send_push_once(job: _PushJob) -> _SendOutcome:
    """Send one per-user push via the custom-attribute endpoint."""
    user_id = job.user_id
    payload = _base_payload(job)
    # Webpushr requires the target under an `attribute` object:
    #   {"attribute": {"cams_user_id": "<user id>"}}
    payload["attribute"] = {settings.WEBPUSHR_USER_ID_ATTRIBUTE: str(user_id)}

    if not settings.WEBPUSHR_ENABLED:
        logger.info(
            "Webpushr disabled. PUSH NOT sent.\n"
            f"  User: {user_id}\n"
            f"  Title: {payload['title']}\n"
            f"  Message: {payload['message']}\n"
            f"  Target: {payload['target_url']}"
        )
        return _SendOutcome.FAILURE

    if not settings.WEBPUSHR_KEY or not settings.WEBPUSHR_AUTH_TOKEN:
        logger.error(
            "WEBPUSHR_ENABLED is true but WEBPUSHR_KEY / WEBPUSHR_AUTH_TOKEN "
            f"is empty. PUSH NOT sent to user {user_id}."
        )
        return _SendOutcome.FAILURE

    url = f"{settings.WEBPUSHR_BASE_URL.rstrip('/')}/notification/send/attribute"
    return await _post_push(url, payload, f"user {user_id}")


async def _send_broadcast_once(job: _PushJob) -> _SendOutcome:
    """Send one broadcast to ALL Webpushr subscribers (single API call)."""
    payload = _base_payload(job)

    if not settings.WEBPUSHR_ENABLED:
        logger.info(
            "Webpushr disabled. BROADCAST NOT sent.\n"
            f"  Title: {payload['title']}\n"
            f"  Message: {payload['message']}\n"
            f"  Target: {payload['target_url']}"
        )
        return _SendOutcome.FAILURE

    if not settings.WEBPUSHR_KEY or not settings.WEBPUSHR_AUTH_TOKEN:
        logger.error(
            "WEBPUSHR_ENABLED is true but WEBPUSHR_KEY / WEBPUSHR_AUTH_TOKEN "
            "is empty. BROADCAST NOT sent."
        )
        return _SendOutcome.FAILURE

    url = f"{settings.WEBPUSHR_BASE_URL.rstrip('/')}/notification/send/all"
    return await _post_push(url, payload, "broadcast")


def _push_configured() -> bool:
    """True when pushes are enabled and credentials are present."""
    if not settings.WEBPUSHR_ENABLED:
        logger.info("Webpushr disabled; push not queued")
        return False
    if not settings.WEBPUSHR_KEY or not settings.WEBPUSHR_AUTH_TOKEN:
        logger.error(
            "WEBPUSHR_ENABLED is true but WEBPUSHR_KEY / WEBPUSHR_AUTH_TOKEN is empty; "
            "push not queued"
        )
        return False
    return True


async def send_push_to_user(
    user_id: str,
    title: str,
    message: str,
    target_url: str,
) -> bool:
    """
    Send ONE per-user push immediately (no queue, no retry).

    Returns True only when Webpushr's JSON body says `status == "success"`.
    Never raises. Callers that want rate-limited delivery should use
    `enqueue_push` instead.
    """
    if not user_id:
        logger.warning("Webpushr push skipped: empty user id")
        return False
    return (
        await _send_push_once(_PushJob(title, message, target_url, user_id=user_id))
        is _SendOutcome.SUCCESS
    )


async def enqueue_push(
    user_id: str,
    title: str,
    message: str,
    target_url: str,
) -> bool:
    """Queue a per-user push for rate-limited delivery. Returns True if queued."""
    if not user_id:
        logger.warning("Webpushr push skipped: empty user id")
        return False
    if not _push_configured():
        return False
    return await _enqueue(_PushJob(title, message, target_url, user_id=user_id))


async def enqueue_broadcast(title: str, message: str, target_url: str) -> bool:
    """
    Queue one broadcast to all Webpushr subscribers (`/notification/send/all`).

    One API call regardless of subscriber count. Returns True if queued.
    """
    if not _push_configured():
        return False
    return await _enqueue(
        _PushJob(title, message, target_url, broadcast=True)
    )


async def _enqueue(job: _PushJob) -> bool:
    """Put a job on the shared queue, dropping it (with a log) if full."""
    _ensure_worker()
    queue = _queue
    assert queue is not None
    if queue.maxsize and queue.full():
        logger.error(f"Webpushr push queue full ({queue.maxsize}); dropping push")
        return False
    await queue.put(job)
    logger.info(f"Webpushr push queued (depth={queue.qsize()}, broadcast={job.broadcast})")
    return True


def queued_push_count() -> int:
    """Number of pushes still waiting in the queue (mainly for tests/monitoring)."""
    return _queue.qsize() if _queue is not None else 0


def _ensure_worker() -> None:
    """Start the queue worker for the running loop if it isn't already running."""
    global _queue, _worker_task, _worker_loop
    loop = asyncio.get_running_loop()
    if (
        _queue is not None
        and _worker_loop is loop
        and _worker_task is not None
        and not _worker_task.done()
    ):
        return
    _queue = asyncio.Queue(maxsize=settings.WEBPUSHR_QUEUE_MAXSIZE)
    _worker_loop = loop
    _worker_task = asyncio.create_task(_push_worker())
    logger.info(
        f"Webpushr push worker started (interval={settings.WEBPUSHR_SEND_INTERVAL_SEC}s)"
    )


def start_push_worker() -> None:
    """Start the worker at app startup so it is ready before the first push."""
    _ensure_worker()


async def _deliver_with_retry(job: _PushJob) -> None:
    """Send one job, retrying only on rate_limit with exponential backoff."""
    label = "broadcast" if job.broadcast else f"user {job.user_id}"
    send = _send_broadcast_once if job.broadcast else _send_push_once
    while True:
        outcome = await send(job)
        if outcome is not _SendOutcome.RATE_LIMITED:
            return
        if job.attempts >= settings.WEBPUSHR_MAX_RETRIES:
            logger.error(
                f"Webpushr push for {label} exhausted "
                f"{settings.WEBPUSHR_MAX_RETRIES} rate-limit retries; dropping"
            )
            return
        job.attempts += 1
        delay = settings.WEBPUSHR_RETRY_BASE_DELAY_SEC * (2 ** (job.attempts - 1))
        logger.warning(
            f"Webpushr rate limit for {label}; "
            f"retry {job.attempts}/{settings.WEBPUSHR_MAX_RETRIES} in {delay:.1f}s"
        )
        await asyncio.sleep(delay)


async def _push_worker() -> None:
    """Drain the queue serially, spacing sends by the configured interval."""
    queue = _queue
    assert queue is not None
    try:
        while True:
            job = await queue.get()
            try:
                if job is _STOP:
                    return
                await _deliver_with_retry(job)
            finally:
                queue.task_done()

            interval = max(0.0, settings.WEBPUSHR_SEND_INTERVAL_SEC)
            if interval:
                await asyncio.sleep(interval)
    except asyncio.CancelledError:
        logger.info("Webpushr push worker cancelled")
        raise


async def close_push_client() -> None:
    """Close the pooled HTTP client (called on app shutdown)."""
    global _client, _client_factory, _client_loop
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None
    _client_factory = None
    _client_loop = None


async def stop_push_worker() -> None:
    """
    Stop the worker gracefully: let queued pushes drain (up to
    `WEBPUSHR_SHUTDOWN_DRAIN_SEC`), then cancel and close the HTTP client.
    """
    global _worker_task, _queue, _worker_loop
    task = _worker_task
    if task is not None and not task.done() and _queue is not None:
        try:
            _queue.put_nowait(_STOP)
        except asyncio.QueueFull:
            pass  # too many pending pushes; fall through to timeout/cancel
        try:
            await asyncio.wait_for(task, timeout=settings.WEBPUSHR_SHUTDOWN_DRAIN_SEC)
        except asyncio.TimeoutError:
            logger.warning("Webpushr push queue did not drain in time; cancelling worker")
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    _worker_task = None
    _queue = None
    _worker_loop = None
    await close_push_client()
    logger.info("Webpushr push worker stopped")
