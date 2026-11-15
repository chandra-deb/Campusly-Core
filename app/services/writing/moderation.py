"""Reports and audited moderation, using the shared writing privacy policy."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from sqlalchemy import func, tuple_
from sqlmodel import select

from app.exceptions import AuthorizationError
from app.models.enums import UserType
from app.models.student import Student
from app.models.user import User
from app.models.writing import AdminAuditLog, Comment, Post, Report
from app.schemas.writing.common import Page
from app.schemas.writing.comments import CommentResponse, CommentViewer
from app.schemas.writing.posts import PublicPostDetail
from app.schemas.writing.moderation import (
    AdminCommentInspection, AdminPostInspection, AuditLogResponse,
    CommentModeration, CommentVisibilityResponse, PostModeration,
    PostVisibilityResponse, ReportDetail, ReportReceipt, ReportSummary,
    ReportTarget, ResolvedReportReceipt, RevealedAuthor, RevealAuthorResponse,
)
from app.services.writing.policy import (
    apply_comment_visibility_delta, comment_is_visible, decode_cursor,
    encode_cursor, is_publicly_visible, lock_post,
    project_comment_author, project_post_page, read_threshold_seconds,
    validate_text, writing_error,
)


def _now():
    return datetime.now(timezone.utc)


def _admin(user):
    if not user.is_active or user.user_type != UserType.ADMIN:
        raise AuthorizationError("Admin access required", details={"code": "ADMIN_REQUIRED"})


def _missing():
    return writing_error("RESOURCE_NOT_FOUND", "Resource not found.")


def _published(post):
    if post.status != "PUBLISHED":
        raise _missing()


def _reason(value):
    return validate_text(value, field="reason", minimum=10, maximum=1000).stored_text


@asynccontextmanager
async def _mutation(session):
    """Auth may already have started a transaction; never nest begin()."""
    try:
        yield
        await session.commit()
    except Exception:
        await session.rollback()
        raise


async def _audit(session, admin, action, target_type, target_id, reason):
    row = AdminAuditLog(admin_id=admin.id, action=action, target_type=target_type,
                        target_id=target_id, reason=reason)
    session.add(row)
    await session.flush()
    return row


async def _post(session, post_id):
    post = (await session.exec(select(Post).where(Post.id == post_id))).one_or_none()
    if post is None:
        raise _missing()
    _published(post)
    return post


async def _comment(session, post_id, comment_id, *, lock=False):
    query = select(Comment).where(Comment.id == comment_id, Comment.post_id == post_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    comment = (await session.exec(query)).one_or_none()
    if comment is None:
        raise _missing()
    return comment


async def _identities(session, student_ids):
    if not student_ids:
        return {}
    rows = (await session.exec(select(Student, User).join(User, User.id == Student.user_id)
                              .where(Student.id.in_(student_ids)))).all()
    return {student.id: (student, user) for student, user in rows}


async def _post_inspections(session, posts):
    """Batch explicit projections; anonymous authors are not even fetched."""
    summaries = await project_post_page(session, posts, viewer_student_id=None)
    result = []
    for post, summary in zip(posts, summaries):
        content = PublicPostDetail(**summary.model_dump(), body=post.body,
            read_threshold_seconds=read_threshold_seconds(summary.body_char_count))
        result.append(AdminPostInspection(content=content, moderation=PostModeration(
            hidden_at=post.hidden_at, hidden_by_admin_id=post.hidden_by_admin_id,
            hidden_reason=post.hidden_reason, deleted_at=post.deleted_at,
            can_hide=post.deleted_at is None and post.hidden_at is None,
            can_restore=post.deleted_at is None and post.hidden_at is not None,
            can_reveal=True)))
    return result


async def inspect_post(session, admin, post_id):
    _admin(admin)
    return (await _post_inspections(session, [await _post(session, post_id)]))[0]


async def inspect_comment(session, admin, post_id, comment_id):
    _admin(admin)
    post = await _post(session, post_id)
    comment = await _comment(session, post_id, comment_id)
    # Inspection shows removed content deliberately, but still masks author replies.
    if post.is_anonymous and comment.student_id == post.student_id:
        projection = project_comment_author(post, comment, None, None)
    else:
        identities = await _identities(session, {comment.student_id})
        projection = project_comment_author(post, comment, *identities[comment.student_id])
    reply_count = 0
    if comment.parent_id is None:
        reply_count = (await session.exec(select(func.count()).select_from(Comment).where(
            Comment.post_id == post_id, Comment.parent_id == comment_id,
            Comment.deleted_at.is_(None), Comment.author_hidden_at.is_(None),
            Comment.admin_hidden_at.is_(None)))).one()
    return AdminCommentInspection(content=CommentResponse(**projection.model_dump(),
        id=comment.id, post_id=post_id, parent_id=comment.parent_id, body=comment.body,
        created_at=comment.created_at, unavailable=False, reply_count=reply_count,
        viewer=CommentViewer()), moderation=CommentModeration(
            deleted_at=comment.deleted_at, author_hidden_at=comment.author_hidden_at,
            admin_hidden_at=comment.admin_hidden_at, admin_hidden_by=comment.admin_hidden_by,
            admin_hidden_reason=comment.admin_hidden_reason,
            can_hide=post.deleted_at is None and comment.deleted_at is None and comment.admin_hidden_at is None,
            can_restore=post.deleted_at is None and comment.deleted_at is None and comment.admin_hidden_at is not None))


async def create_report(session, user, post_id, request, *, comment_id=None):
    async with _mutation(session):
        details = validate_text(request.details, field="details", maximum=2000).stored_text
        post = await lock_post(session, post_id)
        if not is_publicly_visible(post):
            raise _missing()
        if comment_id is not None:
            comment = await _comment(session, post_id, comment_id, lock=True)
            if not comment_is_visible(comment):
                raise _missing()
        target_column = Report.post_id if comment_id is None else Report.comment_id
        target_id = post_id if comment_id is None else comment_id
        # The post lock serializes report insertion with visibility and deduplication.
        report = (await session.exec(select(Report).where(
            Report.reporter_id == user.id, target_column == target_id))).one_or_none()
        if report is None:
            report = Report(reporter_id=user.id, post_id=post_id if comment_id is None else None,
                comment_id=comment_id, category=request.category, details=details)
            session.add(report)
            await session.flush()
        response = ReportReceipt(report_id=report.id, status=report.status)
    return response


async def set_post_hidden(session, admin, post_id, reason, *, hidden):
    _admin(admin)
    async with _mutation(session):
        reason = _reason(reason)
        post = await lock_post(session, post_id)
        _published(post)
        if post.deleted_at is not None:
            raise _missing()
        if (post.hidden_at is not None) != hidden:
            post.hidden_at = _now() if hidden else None
            post.hidden_by_admin_id = admin.id if hidden else None
            post.hidden_reason = reason if hidden else None
            session.add(post)
            await _audit(session, admin, "HIDE_POST" if hidden else "RESTORE_POST", "POST", post_id, reason)
        response = PostVisibilityResponse(post_id=post_id, hidden=post.hidden_at is not None,
                                          hidden_at=post.hidden_at)
    return response


async def set_comment_hidden(session, admin, post_id, comment_id, reason, *, hidden):
    _admin(admin)
    async with _mutation(session):
        reason = _reason(reason)
        post = await lock_post(session, post_id)
        _published(post)
        if post.deleted_at is not None:
            raise _missing()
        comment = await _comment(session, post_id, comment_id, lock=True)
        if comment.deleted_at is not None:
            raise _missing()
        if (comment.admin_hidden_at is not None) != hidden:
            before = comment_is_visible(comment)
            comment.admin_hidden_at = _now() if hidden else None
            comment.admin_hidden_by = admin.id if hidden else None
            comment.admin_hidden_reason = reason if hidden else None
            session.add(comment)
            await apply_comment_visibility_delta(session, post, before=before,
                                                 after=comment_is_visible(comment))
            await _audit(session, admin, "HIDE_COMMENT" if hidden else "RESTORE_COMMENT",
                         "COMMENT", comment_id, reason)
        response = CommentVisibilityResponse(comment_id=comment_id,
            admin_hidden=comment.admin_hidden_at is not None, comment_count=post.comment_count)
    return response


async def reveal_author(session, admin, post_id, reason):
    _admin(admin)
    async with _mutation(session):
        reason = _reason(reason)
        post = await lock_post(session, post_id)
        _published(post)
        student_id = post.student_id
        audit = await _audit(session, admin, "REVEAL_POST_AUTHOR", "POST", post_id, reason)
        audit_id, revealed_at = audit.id, audit.created_at
    # No identity query or reveal DTO construction until commit has succeeded.
    student, user = (await _identities(session, {student_id}))[student_id]
    return RevealAuthorResponse(post_id=post_id,
        author=RevealedAuthor(student_id=student.id, user_id=user.id, name=user.name),
        audit_id=audit_id, revealed_at=revealed_at)


async def resolve_report(session, admin, report_id, request):
    _admin(admin)
    async with _mutation(session):
        reason = _reason(request.reason)
        report = (await session.exec(select(Report).where(Report.id == report_id)
            .with_for_update().execution_options(populate_existing=True))).one_or_none()
        if report is None:
            raise _missing()
        if report.status == "RESOLVED":
            if report.resolution != request.resolution:
                raise writing_error("REPORT_ALREADY_RESOLVED")
        else:
            report.status = "RESOLVED"
            report.resolved_at = _now()
            report.resolved_by_admin_id = admin.id
            report.resolution = request.resolution
            report.resolution_reason = reason
            session.add(report)
            await _audit(session, admin, "RESOLVE_REPORT", "REPORT", report_id, reason)
        response = ResolvedReportReceipt(report_id=report.id, status=report.status,
                                         resolution=report.resolution)
    return response


def _boundary(query, timestamp, row_id, cursor, kind, time_key, id_key):
    if cursor is not None:
        key = decode_cursor(cursor, kind=kind)
        query = query.where(tuple_(timestamp, row_id) < tuple_(key[time_key], key[id_key]))
    return query.order_by(timestamp.desc(), row_id.desc())


def _page(items, rows, limit, *, kind, time_field, id_field):
    more = len(rows) > limit
    cursor = None
    if more:
        last = rows[limit - 1]
        cursor = encode_cursor({time_field: getattr(last, time_field), id_field: last.id}, kind=kind)
    return Page(items=items, next_cursor=cursor, has_more=more)


def _report_summary(report, comment_posts):
    is_post = report.post_id is not None
    return ReportSummary(id=report.id, category=report.category, details=report.details,
        status=report.status, target=ReportTarget(type="POST" if is_post else "COMMENT",
            id=report.post_id if is_post else report.comment_id,
            post_id=report.post_id if is_post else comment_posts[report.comment_id]),
        created_at=report.created_at, resolved_at=report.resolved_at,
        resolution=report.resolution, resolution_reason=report.resolution_reason)


async def _comment_posts(session, reports):
    ids = [r.comment_id for r in reports if r.comment_id is not None]
    return dict((await session.exec(select(Comment.id, Comment.post_id).where(Comment.id.in_(ids)))).all()) if ids else {}


async def list_reports(session, admin, *, status="OPEN", limit=20, cursor=None):
    _admin(admin)
    if status not in {"OPEN", "RESOLVED"}:
        raise writing_error("INVALID_FILTER")
    query = _boundary(select(Report).where(Report.status == status), Report.created_at,
        Report.id, cursor, "reports", "created_at", "report_id")
    rows = (await session.exec(query.limit(limit + 1))).all()
    comment_posts = await _comment_posts(session, rows[:limit])
    return _page([_report_summary(r, comment_posts) for r in rows[:limit]], rows, limit,
                 kind="reports", time_field="created_at", id_field="report_id")


async def get_report(session, admin, report_id):
    _admin(admin)
    report = (await session.exec(select(Report).where(Report.id == report_id))).one_or_none()
    if report is None:
        raise _missing()
    summary = _report_summary(report, await _comment_posts(session, [report]))
    inspection = await inspect_post(session, admin, summary.target.post_id) if report.post_id is not None else await inspect_comment(
        session, admin, summary.target.post_id, report.comment_id)
    return ReportDetail(**summary.model_dump(), inspection=inspection,
                        resolved_by_admin_id=report.resolved_by_admin_id)


async def list_hidden_posts(session, admin, *, limit=20, cursor=None):
    _admin(admin)
    query = _boundary(select(Post).where(Post.status == "PUBLISHED", Post.hidden_at.is_not(None),
        Post.deleted_at.is_(None)), Post.hidden_at, Post.id, cursor,
        "hidden_posts", "hidden_at", "post_id")
    rows = (await session.exec(query.limit(limit + 1))).all()
    return _page(await _post_inspections(session, rows[:limit]), rows, limit,
                 kind="hidden_posts", time_field="hidden_at", id_field="post_id")


async def list_audit_log(session, admin, *, target_type=None, target_id=None, limit=20, cursor=None):
    _admin(admin)
    if (target_type is None) != (target_id is None) or (
            target_type is not None and target_type not in {"POST", "COMMENT", "REPORT"}):
        raise writing_error("INVALID_FILTER")
    query = select(AdminAuditLog)
    if target_type is not None:
        query = query.where(AdminAuditLog.target_type == target_type, AdminAuditLog.target_id == target_id)
    query = _boundary(query, AdminAuditLog.created_at, AdminAuditLog.id, cursor,
                      "audit_log", "created_at", "audit_id")
    rows = (await session.exec(query.limit(limit + 1))).all()
    items = [AuditLogResponse(id=r.id, admin_id=r.admin_id, action=r.action,
        target_type=r.target_type, target_id=r.target_id, reason=r.reason, created_at=r.created_at)
        for r in rows[:limit]]
    return _page(items, rows, limit, kind="audit_log", time_field="created_at", id_field="audit_id")
