"""
Main FastAPI application entry point.
"""
import logging
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager

from pydantic import BaseModel

from app.core.config import settings
from app.core.database import init_db, close_db, async_session_maker
from app.core.scheduler import scheduler
from app.api.routes import api_router
from app.exceptions import (
    ValidationError,
    NotFoundError,
    AuthorizationError,
    AuthenticationError,
    ConflictError,
    ServiceUnavailableError,
    RateLimitError,
)
from app.api.exception_handlers import (
    validation_exception_handler,
    not_found_exception_handler,
    authorization_exception_handler,
    authentication_exception_handler,
    conflict_exception_handler,
    service_unavailable_exception_handler,
    rate_limit_exception_handler,
    database_error_handler
)
from sqlalchemy import exc as sa_exc
from app.api.exception_handlers import sqlalchemy_enum_lookup_handler
import sqlalchemy.exc
from app.services.scheduler_service import reschedule_all_pending_expirations
from app.services.webpushr_service import start_push_worker, stop_push_worker
from app.services.email_service import start_email_worker, stop_email_worker
from app.messaging.runtime import init_messaging_runtime, close_messaging_runtime
from app.ai.runtime import init_ai_runtime, close_ai_runtime
from app.api.endpoints.ai_tools import (
    _AIToolAuthError,
    ai_tool_auth_exception_handler,
    router as ai_tools_router,
)
from app.api.endpoints.ai_tools_v2 import router as ai_tools_v2_router
from apscheduler.triggers.interval import IntervalTrigger
from app.services.ai_assistant_service import (
    AssistantProxyHTTPError,
    sweep_unsynced_assistant_groups,
)
from app.services.personal_assistant_service import sweep_unsynced_proposal_receipts
from app.services.scheduled_action_service import (
    sweep_due_scheduled_actions,
    sweep_terminal_scheduled_actions,
    sweep_unsynced_scheduled_action_notifications,
)
import redis.asyncio as redis


# Configure logging to reduce verbosity for stress testing
logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO)
logging.getLogger("uvicorn.access").setLevel(logging.INFO)


# Global Redis client
r = None

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    Handles startup and shutdown events.
    """
    # Startup
    print("🚀 Starting CAMS application...")
    if settings.MESSAGING_ENABLED:
        init_messaging_runtime(settings)
        print("✅ Messaging Ed25519 minter validated and initialized")
    if settings.AI_ENGINE_ENABLED:
        init_ai_runtime(settings)
        print("✅ AI Engine Ed25519 auth & client validated and initialized")
    await init_db()
    print("✅ Database initialized")

    # Redis
    # STARTUP: Connect to Redis with connection pool
    global r
    r = redis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        max_connections=50
    )
    print(f"✅ Connected to Redis at {settings.REDIS_URL}")
    
    # Start APScheduler
    scheduler.start()
    print("✅ Background scheduler started")

    if settings.AI_ENGINE_ENABLED and settings.MESSAGING_ENABLED:
        scheduler.add_job(
            sweep_unsynced_assistant_groups,
            trigger=IntervalTrigger(seconds=settings.AI_GROUP_SYNC_SWEEP_INTERVAL_SECONDS),
            id="ai_group_sync_sweep",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            jitter=10,
        )
        scheduler.add_job(
            sweep_unsynced_proposal_receipts,
            trigger=IntervalTrigger(seconds=settings.AI_RECEIPT_SYNC_SWEEP_INTERVAL_SECONDS),
            id="ai_receipt_sync_sweep",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            jitter=10,
        )
        print("✅ AI group & proposal receipt sync sweeps scheduled")

    if settings.AI_SCHEDULER_SLICE1_ENABLED:
        scheduler.add_job(
            sweep_due_scheduled_actions,
            trigger=IntervalTrigger(
                seconds=settings.AI_SCHEDULED_ACTION_SWEEP_INTERVAL_SECONDS
            ),
            id="ai_scheduled_action_sweep",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            jitter=3,
        )
        scheduler.add_job(
            sweep_terminal_scheduled_actions,
            trigger=IntervalTrigger(hours=24),
            id="ai_scheduled_action_retention_sweep",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            jitter=60,
        )
        if settings.AI_ENGINE_ENABLED:
            scheduler.add_job(
                sweep_unsynced_scheduled_action_notifications,
                trigger=IntervalTrigger(
                    seconds=settings.AI_SCHEDULED_ACTION_NOTIFY_SWEEP_INTERVAL_SECONDS
                ),
                id="ai_scheduled_action_notify_sweep",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
                jitter=5,
            )
        print("✅ V3 Slice 1 scheduled action sweeps registered")
    
    # Re-schedule pending waitlist expirations
    async with async_session_maker() as session:
        await reschedule_all_pending_expirations(session)

    # Start the rate-limited Webpushr push queue worker
    start_push_worker()
    print("✅ Webpushr push queue started")

    # Start the rate-limited notification email queue worker
    start_email_worker()
    print("✅ Notification email queue started")

    yield
    
    # Shutdown
    print("👋 Shutting down CAMS application...")
    
    # Shutdown scheduler gracefully
    scheduler.shutdown(wait=False)
    print("✅ Background scheduler stopped")

    # Let queued pushes drain, then stop the worker and close its HTTP client
    await stop_push_worker()
    print("✅ Webpushr push queue stopped")

    # Let queued notification emails drain, then stop the worker
    await stop_email_worker()
    print("✅ Notification email queue stopped")

    await close_ai_runtime()
    await close_messaging_runtime()

    await close_db()
    print("✅ Database connections closed")


    # SHUTDOWN: Close connection
    await r.close()
    print("❌ Disconnected from Redis")


# Create FastAPI application
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Campus Activity Management System API",
    lifespan=lifespan,

)

# Register Exception Handlers
app.add_exception_handler(ValidationError, validation_exception_handler)
app.add_exception_handler(NotFoundError, not_found_exception_handler)
app.add_exception_handler(AuthorizationError, authorization_exception_handler)
app.add_exception_handler(AuthenticationError, authentication_exception_handler)
app.add_exception_handler(ConflictError, conflict_exception_handler)
app.add_exception_handler(ServiceUnavailableError, service_unavailable_exception_handler)
app.add_exception_handler(RateLimitError, rate_limit_exception_handler)
app.add_exception_handler(_AIToolAuthError, ai_tool_auth_exception_handler)


async def assistant_proxy_http_exception_handler(
    _request: Request, exc: Exception
) -> JSONResponse:
    assert isinstance(exc, AssistantProxyHTTPError)
    content: dict[str, object] = {"error": exc.code}
    if exc.message:
        content["message"] = exc.message
    if exc.extra:
        content.update(exc.extra)
    return JSONResponse(status_code=exc.status_code, content=content)


app.add_exception_handler(AssistantProxyHTTPError, assistant_proxy_http_exception_handler)
# Handle SQLAlchemy LookupError for Enum mismatches (e.g., DB has unexpected enum values)
app.add_exception_handler(LookupError, sqlalchemy_enum_lookup_handler)
# Handle database errors (data truncation, constraint violations, etc.)
app.add_exception_handler(sqlalchemy.exc.DBAPIError, database_error_handler)

def _is_no_store_org_team_path(path: str) -> bool:
    trimmed = path.rstrip("/")
    if trimmed == "/api/organizations/power-catalog":
        return True
    if not path.startswith("/api/organizations/"):
        return False
    parts = [p for p in path.split("/") if p]
    return len(parts) >= 4 and parts[3] in ("members", "power-audit")


def _is_no_store_messaging_path(path: str) -> bool:
    return (
        path.startswith("/api/messaging/assistant/")
        or path.startswith("/ai-tools/v2/")
        or (path.startswith("/ai-tools/v1/agents/") and path.endswith("/credential"))
        or path == "/api/messaging/token"
        or (path.startswith("/api/messaging/groups/") and path.endswith("/viewer-statuses"))
        or _is_no_store_org_team_path(path)
    )


class _NoStoreMessagingHeadersMiddleware:
    """Guarantee Cache-Control: no-store on all responses (including 4xx/5xx) for private assistant routes."""

    def __init__(self, app_asgi) -> None:
        self.app = app_asgi

    async def __call__(self, scope, receive, send) -> None:
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if scope["type"] != "http" or not _is_no_store_messaging_path(path):
            await self.app(scope, receive, send)
            return

        is_cacheable_schema_route = (
            path.rstrip("/") == "/api/messaging/assistant/action-schema"
        )

        async def send_with_no_store(message) -> None:
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 200))
                if not (is_cacheable_schema_route and status_code in (200, 304)):
                    headers = [
                        (k, v)
                        for k, v in message.get("headers", [])
                        if k.lower() != b"cache-control"
                    ]
                    headers.append((b"cache-control", b"no-store"))
                    message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_no_store)


app.add_middleware(_NoStoreMessagingHeadersMiddleware)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_origin_regex=settings.allowed_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API router
app.include_router(api_router, prefix="/api")
# Internal AI-tools routers mounted at root `/ai-tools/v1/*` and `/ai-tools/v2/*`
app.include_router(ai_tools_router)
app.include_router(ai_tools_v2_router)


@app.get("/")
async def root():
    """Root endpoint - health check."""
    return {
        "message": "Campus Activity Management System API",
        "version": settings.APP_VERSION,
        "status": "running"
    }
