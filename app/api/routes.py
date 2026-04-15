"""
API Router - Aggregates all endpoint routers.
"""
from fastapi import APIRouter
from app.api.endpoints import auth, admin, activities, attendance, president, student, team_registration, volunteer, posts, chat, media

# Create main API router
api_router = APIRouter()

# Import endpoint routers
# from app.api.endpoints import users, organizations

# Include routers
api_router.include_router(auth.router)  # No prefix here, auth router has its own
api_router.include_router(admin.router, prefix="/admin", tags=["Admin"])
api_router.include_router(president.router, prefix="/president", tags=["President"])
api_router.include_router(activities.router, prefix="/activities")
api_router.include_router(team_registration.router, prefix="/activities", tags=["Team Registration"])
api_router.include_router(attendance.router, prefix="/attendance", tags=["Attendance"])
api_router.include_router(volunteer.router, tags=["Volunteers"])  # /sessions/{id}/volunteers
api_router.include_router(volunteer.student_search_router, tags=["Volunteers"])  # /students/search
api_router.include_router(volunteer.activity_router, tags=["Volunteers"])  # Activity-level volunteer stats
api_router.include_router(posts.router, tags=["Social"])
api_router.include_router(chat.router, tags=["Chat"])
api_router.include_router(media.router)
api_router.include_router(student.router)  # Uses /me prefix from the router itself
# api_router.include_router(users.router, prefix="/users", tags=["Users"])
# api_router.include_router(organizations.router, prefix="/organizations", tags=["Organizations"])
