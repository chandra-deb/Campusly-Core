"""Writing post routes. Register router and config_router once under /api."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user, get_student_profile
from app.api.dependencies.core import get_session
from app.api.dependencies.writing import require_writing_enabled
from app.api.endpoints.writing.route import WritingRoute
from app.core.config import settings
from app.models.student import Student
from app.models.user import User
from app.schemas.writing.common import EligibleActivity, Page, WritingConfig, WritingState
from app.schemas.writing.posts import (
    CreatePostRequest, OwnerPostDetail, PublicPostDetail, PublicPostSummary,
    PublishPostRequest, UpdatePostRequest, WritingProfile,
)
from app.services.writing import attendance, posts
from app.services.writing.policy import get_writing_limits


router = APIRouter(tags=["Writing"], route_class=WritingRoute,
                   dependencies=[Depends(require_writing_enabled)])
config_router = APIRouter(tags=["Writing"], route_class=WritingRoute)
Session = Annotated[AsyncSession, Depends(get_session)]
Reader = Annotated[User, Depends(get_current_user)]
Writer = Annotated[Student, Depends(get_student_profile)]
Limit = Annotated[int, Query(ge=1, le=50)]


@config_router.get("/writing/config", response_model=WritingConfig)
async def writing_config(user: Reader):
    return WritingConfig(enabled=settings.WRITING_ENABLED, limits=get_writing_limits())


@router.get("/me/writing-state", response_model=WritingState)
async def writing_state(session: Session, student: Writer):
    return await posts.writing_state(session, student.id)


@router.get("/me/writing-activities", response_model=Page[EligibleActivity])
async def writing_activities(session: Session, student: Writer, limit: Limit = 20, cursor: str | None = None):
    return await attendance.list_eligible_activities(session, student.id, limit=limit, cursor=cursor)


@router.post("/posts", response_model=OwnerPostDetail, status_code=201)
async def create_post(request: CreatePostRequest, session: Session, student: Writer):
    return await posts.create_post(session, student.id, request)


@router.patch("/posts/{post_id}", response_model=OwnerPostDetail)
async def update_post(post_id: int, request: UpdatePostRequest, session: Session, student: Writer):
    return await posts.update_post(session, student.id, post_id, request)


@router.post("/posts/{post_id}/publish", response_model=OwnerPostDetail)
async def publish_post(post_id: int, request: PublishPostRequest, session: Session, student: Writer):
    return await posts.publish_post(session, student.id, post_id, request.expected_version)


@router.delete("/posts/{post_id}", status_code=204)
async def delete_post(post_id: int, session: Session, student: Writer):
    await posts.delete_post(session, student.id, post_id)
    return Response(status_code=204)


@router.get("/posts", response_model=Page[PublicPostSummary])
async def feed(session: Session, user: Reader, limit: Limit = 20, cursor: str | None = None):
    return await posts.list_public_posts(session, user.id, limit=limit, cursor=cursor)


@router.get("/posts/{post_id}", response_model=PublicPostDetail)
async def public_post(post_id: int, session: Session, user: Reader):
    return await posts.get_public_post(session, user.id, post_id)


@router.get("/me/posts", response_model=Page[OwnerPostDetail])
async def owner_posts(session: Session, student: Writer, status: str | None = None,
                      limit: Limit = 20, cursor: str | None = None):
    return await posts.list_owner_posts(session, student.id, status=status, limit=limit, cursor=cursor)


@router.get("/me/posts/{post_id}", response_model=OwnerPostDetail)
async def owner_post(post_id: int, session: Session, student: Writer):
    return await posts.get_owner_post(session, student.id, post_id)


@router.get("/students/{student_id}/writing-profile", response_model=WritingProfile)
async def writing_profile(student_id: int, session: Session, user: Reader):
    return await posts.get_writing_profile(session, student_id)


@router.get("/students/{student_id}/posts", response_model=Page[PublicPostSummary])
async def student_posts(student_id: int, session: Session, user: Reader,
                        limit: Limit = 20, cursor: str | None = None):
    return await posts.list_public_posts(session, user.id, student_id=student_id, limit=limit, cursor=cursor)


@router.get("/activities/{activity_id}/posts", response_model=Page[PublicPostSummary])
async def activity_posts(activity_id: int, session: Session, user: Reader,
                         limit: Limit = 20, cursor: str | None = None):
    return await posts.list_public_posts(session, user.id, activity_id=activity_id, limit=limit, cursor=cursor)
