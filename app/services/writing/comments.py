"""Discussion transactions and batch-projected, keyset-paginated threads."""
from datetime import datetime, timezone

from sqlalchemy import and_, func, or_, tuple_
from sqlalchemy.orm import aliased
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.student import Student
from app.models.user import User
from app.models.writing import Comment, Post
from app.schemas.writing.common import Page
from app.schemas.writing.comments import (
    AuthorHideResponse, CommentResponse, CommentViewer, CreateCommentRequest, HiddenCommentResponse,
)
from app.services.writing.policy import (
    apply_comment_visibility_delta, comment_is_visible, decode_cursor, encode_cursor,
    get_writing_limits, is_publicly_visible, lock_post, project_comment_author,
    public_post_predicate, validate_text, writing_error,
)


def _visible(row):
    return and_(row.deleted_at.is_(None), row.author_hidden_at.is_(None), row.admin_hidden_at.is_(None))


async def _public_post(session, post_id):
    post = (await session.exec(select(Post).where(Post.id == post_id, public_post_predicate())
        .execution_options(populate_existing=True))).one_or_none()
    if post is None:
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    return post


async def _locked_comment(session, post_id, comment_id):
    comment = (await session.exec(select(Comment).where(Comment.id == comment_id,
        Comment.post_id == post_id).with_for_update().execution_options(populate_existing=True))).one_or_none()
    if comment is None:
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    return comment


async def _project_page(session, post, rows, *, viewer_student_id, hidden=False):
    """Load identities and reply totals once per page, never via lazy relationships."""
    if not rows:
        return []
    student_ids = {c.student_id for c in rows if hidden or comment_is_visible(c)}
    identities = {}
    if student_ids:
        identities = {s.id: (s, u) for s, u in (await session.exec(select(Student, User)
            .join(User, User.id == Student.user_id).where(Student.id.in_(student_ids)))).all()}
    root_ids = [c.id for c in rows if c.parent_id is None]
    counts = {}
    if root_ids:
        counts = dict((await session.exec(select(Comment.parent_id, func.count(Comment.id))
            .where(Comment.parent_id.in_(root_ids), _visible(Comment))
            .group_by(Comment.parent_id))).all())
    result = []
    for comment in rows:
        available = hidden or comment_is_visible(comment)
        fields = dict(id=comment.id, post_id=comment.post_id, parent_id=comment.parent_id,
            body=comment.body if available else None, created_at=comment.created_at,
            unavailable=not available, reply_count=counts.get(comment.id, 0),
            viewer=CommentViewer(
                can_delete=available and viewer_student_id == comment.student_id,
                can_hide=available and not hidden and viewer_student_id == post.student_id,
                can_restore=hidden and viewer_student_id == post.student_id))
        if available:
            student, user = identities[comment.student_id]
            projection = project_comment_author(post, comment, student, user)
            fields.update(author=projection.author, author_label=projection.author_label,
                          is_post_author=projection.is_post_author)
        else:
            fields.update(author=None, author_label="UNAVAILABLE", is_post_author=False)
        if hidden:
            result.append(HiddenCommentResponse(**fields, author_hidden_at=comment.author_hidden_at))
        else:
            result.append(CommentResponse(**fields))
    return result


async def create_comment(session: AsyncSession, post_id: int, student_id: int,
                         request: CreateCommentRequest) -> CommentResponse:
    post = await lock_post(session, post_id)
    if not is_publicly_visible(post):
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    if request.parent_id is not None:
        parent = await _locked_comment(session, post_id, request.parent_id)
        if parent.parent_id is not None:
            raise writing_error("REPLY_DEPTH_EXCEEDED")
        if not comment_is_visible(parent):
            raise writing_error("COMMENT_UNAVAILABLE")
    elif post.is_anonymous and post.student_id == student_id:
        raise writing_error("ANONYMOUS_AUTHOR_REPLY_ONLY")
    limits = get_writing_limits()
    body = validate_text(request.body, field="comment", minimum=limits.comment_min_chars,
                         maximum=limits.comment_max_chars)
    comment = Comment(post_id=post_id, student_id=student_id, parent_id=request.parent_id,
                      body=body.stored_text)
    session.add(comment)
    await session.flush()
    await apply_comment_visibility_delta(session, post, before=False, after=comment_is_visible(comment))
    response = (await _project_page(session, post, [comment], viewer_student_id=student_id))[0]
    await session.commit()
    return response


async def delete_comment(session: AsyncSession, post_id: int, comment_id: int, student_id: int) -> None:
    post = await lock_post(session, post_id)
    if not is_publicly_visible(post):
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    comment = await _locked_comment(session, post_id, comment_id)
    if comment.student_id != student_id:
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    before = comment_is_visible(comment)
    if comment.deleted_at is None:
        comment.deleted_at = datetime.now(timezone.utc)
    await session.flush()
    await apply_comment_visibility_delta(session, post, before=before, after=comment_is_visible(comment))
    await session.commit()


async def set_author_hidden(session: AsyncSession, post_id: int, comment_id: int,
                            student_id: int, *, hidden: bool) -> AuthorHideResponse:
    post = await lock_post(session, post_id)
    if not is_publicly_visible(post) or post.student_id != student_id:
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    comment = await _locked_comment(session, post_id, comment_id)
    before = comment_is_visible(comment)
    if hidden and comment.author_hidden_at is None:
        comment.author_hidden_at = datetime.now(timezone.utc)
    elif not hidden:
        comment.author_hidden_at = None
    await session.flush()
    await apply_comment_visibility_delta(session, post, before=before, after=comment_is_visible(comment))
    response = AuthorHideResponse(comment_id=comment_id, author_hidden=hidden, comment_count=post.comment_count)
    await session.commit()
    return response


async def list_comments(session: AsyncSession, post_id: int, *, viewer_student_id: int | None,
                        limit: int = 20, cursor: str | None = None, parent_id: int | None = None,
                        hidden: bool = False):
    post = await _public_post(session, post_id)
    kind = "hidden_comments" if hidden else "replies" if parent_id is not None else "comments"
    if hidden and post.student_id != viewer_student_id:
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    query = select(Comment).where(Comment.post_id == post_id)
    if hidden:
        query = query.where(Comment.author_hidden_at.is_not(None), Comment.deleted_at.is_(None),
                            Comment.admin_hidden_at.is_(None))
    elif parent_id is not None:
        root = (await session.exec(select(Comment).where(Comment.id == parent_id,
            Comment.post_id == post_id).execution_options(populate_existing=True))).one_or_none()
        if root is None:
            raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
        if root.parent_id is not None:
            raise writing_error("REPLY_DEPTH_EXCEEDED")
        if not comment_is_visible(root):
            has_reply = (await session.exec(select(Comment.id).where(Comment.parent_id == parent_id,
                Comment.post_id == post_id, _visible(Comment)).limit(1))).first()
            if has_reply is None:
                raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
        query = query.where(Comment.parent_id == parent_id, _visible(Comment))
    else:
        reply = aliased(Comment)
        has_reply = select(reply.id).where(reply.parent_id == Comment.id,
            reply.post_id == Comment.post_id, _visible(reply)).exists()
        query = query.where(Comment.parent_id.is_(None), or_(_visible(Comment), has_reply))
    if cursor is not None:
        key = decode_cursor(cursor, kind=kind)
        query = query.where(tuple_(Comment.created_at, Comment.id) > tuple_(key["created_at"], key["comment_id"]))
    rows = list((await session.exec(query.order_by(Comment.created_at, Comment.id).limit(limit + 1)
        .execution_options(populate_existing=True))).all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = await _project_page(session, post, rows, viewer_student_id=viewer_student_id, hidden=hidden)
    next_cursor = encode_cursor({"created_at": rows[-1].created_at, "comment_id": rows[-1].id},
                                kind=kind) if has_more else None
    page_type = Page[HiddenCommentResponse] if hidden else Page[CommentResponse]
    return page_type(items=items, next_cursor=next_cursor, has_more=has_more)
