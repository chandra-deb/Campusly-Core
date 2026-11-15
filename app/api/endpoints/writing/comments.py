"""B2 routes. I1 registers router once; paths already include posts/me prefixes."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user_with_student_profile, get_student_profile
from app.api.dependencies.core import get_session
from app.api.dependencies.writing import require_writing_enabled
from app.api.endpoints.writing.route import WritingRoute
from app.models.student import Student
from app.models.user import User
from app.schemas.writing.common import EmptyRequest, Page
from app.schemas.writing.comments import (
    AuthorHideResponse, CommentResponse, CreateCommentRequest, HiddenCommentResponse,
)
from app.schemas.writing.posts import LikeResponse, ReadResponse
from app.services.writing import comments, interactions

router = APIRouter(tags=["Writing discussion"], route_class=WritingRoute,
                   dependencies=[Depends(require_writing_enabled)])
Session = Annotated[AsyncSession, Depends(get_session)]
StudentActor = Annotated[Student, Depends(get_student_profile)]
Viewer = Annotated[tuple[User, Student | None], Depends(get_current_user_with_student_profile)]
Limit = Annotated[int, Query(ge=1, le=50)]


@router.post("/posts/{post_id}/likes", response_model=LikeResponse)
async def like(post_id: int, body: EmptyRequest, session: Session, student: StudentActor):
    return await interactions.set_like(session, post_id, student.id, liked=True)


@router.delete("/posts/{post_id}/likes", response_model=LikeResponse)
async def unlike(post_id: int, session: Session, student: StudentActor):
    return await interactions.set_like(session, post_id, student.id, liked=False)


@router.post("/posts/{post_id}/reads", response_model=ReadResponse)
async def read(post_id: int, body: EmptyRequest, session: Session, viewer: Viewer):
    user, student = viewer
    return await interactions.record_read(session, post_id, user.id,
                                           student_id=student.id if student else None)


@router.post("/posts/{post_id}/comments", response_model=CommentResponse, status_code=201)
async def create(post_id: int, body: CreateCommentRequest, session: Session, student: StudentActor):
    return await comments.create_comment(session, post_id, student.id, body)


@router.get("/posts/{post_id}/comments", response_model=Page[CommentResponse])
async def roots(post_id: int, session: Session, viewer: Viewer, limit: Limit = 20, cursor: str | None = None):
    return await comments.list_comments(session, post_id, viewer_student_id=viewer[1].id if viewer[1] else None,
                                         limit=limit, cursor=cursor)


@router.get("/posts/{post_id}/comments/{comment_id}/replies", response_model=Page[CommentResponse])
async def replies(post_id: int, comment_id: int, session: Session, viewer: Viewer,
                  limit: Limit = 20, cursor: str | None = None):
    return await comments.list_comments(session, post_id, viewer_student_id=viewer[1].id if viewer[1] else None,
                                         limit=limit, cursor=cursor, parent_id=comment_id)


@router.delete("/posts/{post_id}/comments/{comment_id}", status_code=204)
async def delete(post_id: int, comment_id: int, session: Session, student: StudentActor):
    await comments.delete_comment(session, post_id, comment_id, student.id)
    return Response(status_code=204)


@router.put("/posts/{post_id}/comments/{comment_id}/author-hide", response_model=AuthorHideResponse)
async def hide(post_id: int, comment_id: int, body: EmptyRequest, session: Session, student: StudentActor):
    return await comments.set_author_hidden(session, post_id, comment_id, student.id, hidden=True)


@router.delete("/posts/{post_id}/comments/{comment_id}/author-hide", response_model=AuthorHideResponse)
async def restore(post_id: int, comment_id: int, session: Session, student: StudentActor):
    return await comments.set_author_hidden(session, post_id, comment_id, student.id, hidden=False)


@router.get("/me/posts/{post_id}/hidden-comments", response_model=Page[HiddenCommentResponse])
async def hidden(post_id: int, session: Session, student: StudentActor,
                 limit: Limit = 20, cursor: str | None = None):
    return await comments.list_comments(session, post_id, viewer_student_id=student.id,
                                         hidden=True, limit=limit, cursor=cursor)
