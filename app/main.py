"""
Main FastAPI application entry point.
"""
import logging
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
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
    ConflictError
)
from app.api.exception_handlers import (
    validation_exception_handler,
    not_found_exception_handler,
    authorization_exception_handler,
    authentication_exception_handler,
    conflict_exception_handler,
    database_error_handler
)
from sqlalchemy import exc as sa_exc
from app.api.exception_handlers import sqlalchemy_enum_lookup_handler
import sqlalchemy.exc
from app.services.scheduler_service import reschedule_all_pending_expirations
import redis.asyncio as redis


# Configure logging to reduce verbosity for stress testing
logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO)
logging.getLogger("uvicorn.access").setLevel(logging.INFO)


# Global Redis client
r = None


openapi_tags = [
    {
        "name": "Authentication",
        "description": "Login, token refresh, and authentication endpoints.",
    },
    {
        "name": "Admin",
        "description": "University head/admin management endpoints.",
    },
    {
        "name": "President",
        "description": "Organization president member-management endpoints.",
    },
    {
        "name": "Activities",
        "description": "Activity lifecycle, sessions, publication, and stamp setup.",
    },
    {
        "name": "Activity Registration",
        "description": "Student registration, waitlist, approvals, tracks, and invite links.",
    },
    {
        "name": "Team Registration",
        "description": "Competition team registration and team workflows.",
    },
    {
        "name": "Attendance",
        "description": "Attendance windows, QR validation, and check-in operations.",
    },
    {
        "name": "Volunteers",
        "description": "Volunteer assignment and volunteer operations.",
    },
    {
        "name": "Student (Me)",
        "description": "Current student self-service endpoints.",
    },
    {
        "name": "Social",
        "description": "Social posts, feeds, likes, and activity tagging endpoints.",
    },
    {
        "name": "Chat",
        "description": "Tencent-backed group chat authorization and membership control endpoints.",
    },
]

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    Handles startup and shutdown events.
    """
    # Startup
    print("🚀 Starting CAMS application...")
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
    
    # Re-schedule pending waitlist expirations
    async with async_session_maker() as session:
        await reschedule_all_pending_expirations(session)
    
    yield
    
    # Shutdown
    print("👋 Shutting down CAMS application...")
    
    # Shutdown scheduler gracefully
    scheduler.shutdown(wait=False)
    print("✅ Background scheduler stopped")
    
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
    openapi_tags=openapi_tags,

)

# Register Exception Handlers
app.add_exception_handler(ValidationError, validation_exception_handler)
app.add_exception_handler(NotFoundError, not_found_exception_handler)
app.add_exception_handler(AuthorizationError, authorization_exception_handler)
app.add_exception_handler(AuthenticationError, authentication_exception_handler)
app.add_exception_handler(ConflictError, conflict_exception_handler)
# Handle SQLAlchemy LookupError for Enum mismatches (e.g., DB has unexpected enum values)
app.add_exception_handler(LookupError, sqlalchemy_enum_lookup_handler)
# Handle database errors (data truncation, constraint violations, etc.)
app.add_exception_handler(sqlalchemy.exc.DBAPIError, database_error_handler)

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


@app.get("/")
async def root():
    """Root endpoint - health check."""
    return {
        "message": "Campus Activity Management System API",
        "version": settings.APP_VERSION,
        "status": "running"
    }
