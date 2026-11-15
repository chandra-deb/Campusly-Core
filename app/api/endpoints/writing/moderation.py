"""Public reporting and separate, always-available administrator routers."""
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user, require_admin
from app.api.dependencies.core import get_session
from app.api.dependencies.writing import require_writing_enabled
from app.api.endpoints.writing.route import WritingRoute
from app.models.user import User
from app.schemas.writing.common import Page
from app.schemas.writing.moderation import (
    AdminCommentInspection, AdminPostInspection, AuditLogResponse,
    CommentVisibilityResponse, CreateReportRequest, PostVisibilityResponse,
    ReasonRequest, ReportDetail, ReportReceipt, ReportSummary,
    ResolveReportRequest, ResolvedReportReceipt, RevealAuthorResponse,
)
from app.services.writing import moderation as service

router = APIRouter(tags=["Writing reports"], route_class=WritingRoute,
                   dependencies=[Depends(require_writing_enabled)])
admin_router = APIRouter(tags=["Writing moderation"], route_class=WritingRoute)

Session = Annotated[AsyncSession, Depends(get_session)]
Reader = Annotated[User, Depends(get_current_user)]
Admin = Annotated[User, Depends(require_admin)]
Id = Annotated[int, Path(gt=0)]
Limit = Annotated[int, Query(ge=1, le=50)]
Cursor = Annotated[str | None, Query()]


@router.post("/posts/{id}/reports", response_model=ReportReceipt)
async def report_post(id: Id, body: CreateReportRequest, session: Session, user: Reader):
    return await service.create_report(session, user, id, body)


@router.post("/posts/{id}/comments/{comment_id}/reports", response_model=ReportReceipt)
async def report_comment(id: Id, comment_id: Id, body: CreateReportRequest, session: Session, user: Reader):
    return await service.create_report(session, user, id, body, comment_id=comment_id)


@admin_router.get("/admin/writing/reports", response_model=Page[ReportSummary])
async def reports(session: Session, admin: Admin, status: str = "OPEN", limit: Limit = 20, cursor: Cursor = None):
    return await service.list_reports(session, admin, status=status, limit=limit, cursor=cursor)


@admin_router.get("/admin/writing/reports/{report_id}", response_model=ReportDetail)
async def report_detail(report_id: Id, session: Session, admin: Admin):
    return await service.get_report(session, admin, report_id)


@admin_router.post("/admin/writing/reports/{report_id}/resolve", response_model=ResolvedReportReceipt)
async def resolve(report_id: Id, body: ResolveReportRequest, session: Session, admin: Admin):
    return await service.resolve_report(session, admin, report_id, body)


@admin_router.get("/admin/writing/hidden-posts", response_model=Page[AdminPostInspection])
async def hidden_posts(session: Session, admin: Admin, limit: Limit = 20, cursor: Cursor = None):
    return await service.list_hidden_posts(session, admin, limit=limit, cursor=cursor)


@admin_router.get("/admin/posts/{id}", response_model=AdminPostInspection)
async def inspect_post(id: Id, session: Session, admin: Admin):
    return await service.inspect_post(session, admin, id)


@admin_router.post("/admin/posts/{id}/hide", response_model=PostVisibilityResponse)
async def hide_post(id: Id, body: ReasonRequest, session: Session, admin: Admin):
    return await service.set_post_hidden(session, admin, id, body.reason, hidden=True)


@admin_router.post("/admin/posts/{id}/restore", response_model=PostVisibilityResponse)
async def restore_post(id: Id, body: ReasonRequest, session: Session, admin: Admin):
    return await service.set_post_hidden(session, admin, id, body.reason, hidden=False)


@admin_router.get("/admin/posts/{id}/comments/{comment_id}", response_model=AdminCommentInspection)
async def inspect_comment(id: Id, comment_id: Id, session: Session, admin: Admin):
    return await service.inspect_comment(session, admin, id, comment_id)


@admin_router.post("/admin/posts/{id}/comments/{comment_id}/hide", response_model=CommentVisibilityResponse)
async def hide_comment(id: Id, comment_id: Id, body: ReasonRequest, session: Session, admin: Admin):
    return await service.set_comment_hidden(session, admin, id, comment_id, body.reason, hidden=True)


@admin_router.post("/admin/posts/{id}/comments/{comment_id}/restore", response_model=CommentVisibilityResponse)
async def restore_comment(id: Id, comment_id: Id, body: ReasonRequest, session: Session, admin: Admin):
    return await service.set_comment_hidden(session, admin, id, comment_id, body.reason, hidden=False)


@admin_router.post("/admin/posts/{id}/reveal-author", response_model=RevealAuthorResponse)
async def reveal(id: Id, body: ReasonRequest, session: Session, admin: Admin):
    return await service.reveal_author(session, admin, id, body.reason)


@admin_router.get("/admin/writing/audit-log", response_model=Page[AuditLogResponse])
async def audit_log(session: Session, admin: Admin, target_type: str | None = None,
                    target_id: Annotated[int | None, Query(gt=0)] = None,
                    limit: Limit = 20, cursor: Cursor = None):
    return await service.list_audit_log(session, admin, target_type=target_type,
                                      target_id=target_id, limit=limit, cursor=cursor)
