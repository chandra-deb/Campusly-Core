"""
API Router - Aggregates all endpoint routers.
"""
from fastapi import APIRouter
from app.api.endpoints import auth, admin, activities, attendance, student, volunteer, competition, blocks
from app.api.endpoints import special_checks, teams, activity_chat, personal_assistant
from app.api.endpoints.writing import collections as writing_collections
from app.api.endpoints.writing.comments import router as writing_comments_router
from app.api.endpoints.writing.moderation import router as writing_reports_router, admin_router as writing_admin_router
from app.api.endpoints.writing.posts import router as writing_posts_router, config_router as writing_config_router

# Create main API router
api_router = APIRouter()
api_router.include_router(activity_chat.router)
api_router.include_router(personal_assistant.router)
api_router.include_router(writing_collections.router)
api_router.include_router(writing_comments_router)
api_router.include_router(writing_reports_router)
api_router.include_router(writing_admin_router)
api_router.include_router(writing_posts_router)
api_router.include_router(writing_config_router)

# Import endpoint routers
# from app.api.endpoints import users, organizations

# Include routers
api_router.include_router(auth.router)  # No prefix here, auth router has its own
api_router.include_router(admin.router, prefix="/admin", tags=["Admin"])
api_router.include_router(activities.router, prefix="/activities", tags=["Activities"])
api_router.include_router(attendance.router, prefix="/attendance", tags=["Attendance"])
api_router.include_router(volunteer.router, tags=["Volunteers"])  # /sessions/{id}/volunteers
api_router.include_router(volunteer.student_search_router, tags=["Volunteers"])  # /students/search
api_router.include_router(volunteer.activity_router, tags=["Volunteers"])  # Activity-level volunteer stats
api_router.include_router(student.router)  # Uses /me prefix from the router itself
api_router.include_router(student.organization_router)
api_router.include_router(competition.router)
api_router.include_router(blocks.router)  # /organizations/{org_id}/blocks...
api_router.include_router(teams.router)
api_router.include_router(special_checks.activity_router, tags=["Special Checks"])
api_router.include_router(special_checks.me_router, tags=["Special Checks"])
# api_router.include_router(users.router, prefix="/users", tags=["Users"])
# api_router.include_router(organizations.router, prefix="/organizations", tags=["Organizations"])
