"""Post lifecycle and privacy-filtered discovery; one commit per mutation."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, tuple_
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.student import Student
from app.models.user import User
from app.models.enums import UserType
from app.models.writing import Collection, Post, PostActivity
from app.schemas.writing.common import AuthorSummary, Page, WritingState
from app.schemas.writing.posts import (
    CreatePostRequest, OwnerPostDetail, PublicPostDetail,
    PublicPostSummary, UpdatePostRequest, WritingProfile,
)
from app.services.writing import attendance
from app.services.writing.policy import (
    decode_cursor, encode_cursor, get_writing_limits, lock_post,
    normalize_writing_text, project_post_page,
    public_named_post_predicate, public_post_predicate, read_threshold_seconds,
    validate_activity_links, validate_post_text, writing_error,
)


async def database_now(session: AsyncSession) -> datetime:
    # clock_timestamp(), unlike now(), is evaluated after waits on row locks.
    return (await session.exec(select(func.clock_timestamp()))).one().astimezone(timezone.utc)


async def writing_state(
    session: AsyncSession, student_id: int, *, now: datetime | None = None,
) -> WritingState:
    now = now if now is not None else await database_now(session)
    used = (await session.exec(select(Post.id).where(
        Post.student_id == student_id, Post.published_date == now.date()).limit(1))).first()
    next_available = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    return WritingState(server_now=now, can_publish=used is None,
                        next_post_available_at=now if used is None else next_available,
                        limits=get_writing_limits())


async def _linked_ids(session: AsyncSession, post_id: int) -> list[int]:
    return list((await session.exec(select(PostActivity.activity_id).where(
        PostActivity.post_id == post_id).order_by(PostActivity.activity_id))).all())


def _check_owner(post: Post, student_id: int, *, allow_deleted: bool = False):
    if post.student_id != student_id or (post.deleted_at is not None and not allow_deleted):
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")


async def _owner_details(
    session: AsyncSession, posts: list[Post], student_id: int,
) -> list[OwnerPostDetail]:
    if not posts:
        return []
    state = await writing_state(session, student_id)
    activities = await attendance.project_post_activities(session, [p.id for p in posts])
    return [OwnerPostDetail(
        id=p.id, body=p.body,
        body_char_count=normalize_writing_text(p.body, field="body").char_count,
        status=p.status, is_anonymous=p.is_anonymous,
        activity_ids=[a.activity_id for a in activities[p.id] if not a.unavailable],
        activities=activities[p.id], created_at=p.created_at, updated_at=p.updated_at,
        published_at=p.published_at, edited_at=p.edited_at, hidden_at=p.hidden_at,
        hidden_reason=p.hidden_reason, version=p.version, like_count=p.like_count,
        read_count=p.read_count, comment_count=p.comment_count,
        can_publish=state.can_publish and p.status == "DRAFT" and p.hidden_at is None and p.deleted_at is None,
        next_post_available_at=state.next_post_available_at,
    ) for p in posts]


async def create_post(session: AsyncSession, student_id: int, request: CreatePostRequest) -> OwnerPostDetail:
    body = validate_post_text(request.body)
    validate_activity_links(request.activity_ids, is_anonymous=request.is_anonymous)
    await attendance.validate_eligible_activities(session, student_id, request.activity_ids)
    post = Post(student_id=student_id, body=body.stored_text,
                is_anonymous=request.is_anonymous)
    session.add(post)
    await session.flush()
    for activity_id in request.activity_ids:
        session.add(PostActivity(post_id=post.id, activity_id=activity_id))
    await session.commit()
    return (await _owner_details(session, [post], student_id))[0]


async def get_owner_post(session: AsyncSession, student_id: int, post_id: int) -> OwnerPostDetail:
    post = await session.get(Post, post_id)
    if post is None:
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    _check_owner(post, student_id)
    return (await _owner_details(session, [post], student_id))[0]


async def update_post(
    session: AsyncSession, student_id: int, post_id: int, request: UpdatePostRequest,
) -> OwnerPostDetail:
    post = await lock_post(session, post_id)
    _check_owner(post, student_id)
    if post.hidden_at is not None:
        raise writing_error("POST_NOT_EDITABLE")
    fields = request.model_fields_set - {"expected_version"}
    if post.status == "PUBLISHED" and fields & {"is_anonymous", "activity_ids"}:
        raise writing_error("PUBLISHED_METADATA_IMMUTABLE")
    if request.expected_version != post.version:
        raise writing_error("STALE_WRITE")
    body = validate_post_text(
        request.body if "body" in fields else post.body,
        published=post.status == "PUBLISHED",
    )
    old_links = await _linked_ids(session, post.id)
    links = request.activity_ids if "activity_ids" in fields else old_links
    anonymous = request.is_anonymous if "is_anonymous" in fields else post.is_anonymous
    validate_activity_links(links, is_anonymous=anonymous)
    if post.status == "DRAFT":
        await attendance.validate_eligible_activities(session, student_id, links)
    changed = (post.body != body.stored_text
               or post.is_anonymous != anonymous or set(links) != set(old_links))
    if changed:
        post.body = body.stored_text
        post.is_anonymous = anonymous
        post.updated_at = await database_now(session)
        if post.status == "PUBLISHED":
            post.edited_at = post.updated_at
        post.version += 1
        if set(links) != set(old_links):
            await session.exec(delete(PostActivity).where(PostActivity.post_id == post.id))
            for activity_id in links:
                session.add(PostActivity(post_id=post.id, activity_id=activity_id))
        session.add(post)
    await session.commit()
    return (await _owner_details(session, [post], student_id))[0]


def _is_daily_constraint(exc: IntegrityError) -> bool:
    # asyncpg's SQLAlchemy adapter keeps SQLSTATE on orig and the named
    # constraint on its cause. Match structured attributes, never error text.
    current = exc.orig
    state = None
    constraint = None
    seen = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        state = getattr(current, "sqlstate", None) or getattr(current, "pgcode", None) or state
        constraint = (getattr(current, "constraint_name", None)
                      or getattr(getattr(current, "diag", None), "constraint_name", None)
                      or constraint)
        current = getattr(current, "__cause__", None)
    return state == "23505" and constraint == "uq_writing_posts_student_day"


async def publish_post(
    session: AsyncSession, student_id: int, post_id: int, expected_version: int,
) -> OwnerPostDetail:
    post = await lock_post(session, post_id)
    _check_owner(post, student_id)
    if post.hidden_at is not None:
        raise writing_error("POST_NOT_EDITABLE")
    if post.status == "PUBLISHED":
        # Retry is independent of yesterday's version and today's daily slot.
        await session.commit()
        return (await _owner_details(session, [post], student_id))[0]
    if post.version != expected_version:
        raise writing_error("STALE_WRITE")
    validate_post_text(post.body, published=True)
    links = await _linked_ids(session, post.id)
    validate_activity_links(links, is_anonymous=post.is_anonymous)
    await attendance.validate_eligible_activities(session, student_id, links, for_publication=True)
    now = await database_now(session)
    post.status = "PUBLISHED"
    post.published_at, post.published_date = now, now.date()
    post.updated_at = now
    post.version += 1
    session.add(post)
    try:
        await session.flush()
        await session.commit()
    except IntegrityError as exc:
        daily = _is_daily_constraint(exc)
        await session.rollback()
        if not daily:
            raise
        state = await writing_state(session, student_id)
        raise writing_error(
            "DAILY_POST_LIMIT_REACHED", "You have already published a post in this UTC day.",
            server_now=state.server_now.isoformat().replace("+00:00", "Z"),
            next_post_available_at=state.next_post_available_at.isoformat().replace("+00:00", "Z"),
        ) from None
    return (await _owner_details(session, [post], student_id))[0]


async def delete_post(session: AsyncSession, student_id: int, post_id: int) -> None:
    post = await lock_post(session, post_id)
    _check_owner(post, student_id, allow_deleted=True)
    if post.deleted_at is None:
        post.deleted_at = await database_now(session)
        post.updated_at = post.deleted_at
        session.add(post)
    await session.commit()


async def list_owner_posts(
    session: AsyncSession, student_id: int, *, status: str | None = None,
    limit: int = 20, cursor: str | None = None,
) -> Page[OwnerPostDetail]:
    if status is not None and status not in {"DRAFT", "PUBLISHED"}:
        raise writing_error("INVALID_FILTER")
    query = select(Post).where(Post.student_id == student_id, Post.deleted_at.is_(None))
    if status is not None:
        query = query.where(Post.status == status)
    if cursor is not None:
        key = decode_cursor(cursor, kind="my_posts")
        query = query.where(tuple_(Post.created_at, Post.id) < tuple_(key["created_at"], key["post_id"]))
    rows = list((await session.exec(query.order_by(Post.created_at.desc(), Post.id.desc()).limit(limit + 1))).all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    return Page[OwnerPostDetail](items=await _owner_details(session, rows, student_id), has_more=has_more,
        next_cursor=encode_cursor({"created_at": rows[-1].created_at, "post_id": rows[-1].id}, kind="my_posts") if has_more else None)


async def _project_page(
    session: AsyncSession, posts: list[Post], viewer_user_id: str,
) -> list[PublicPostSummary]:
    """Resolve the authenticated viewer; C1 owns all public batch projection."""
    if not posts:
        return []
    viewer_student_id = (await session.exec(select(Student.id)
        .join(User, User.id == Student.user_id)
        .where(Student.user_id == viewer_user_id, User.user_type == UserType.STUDENT))).first()
    return await project_post_page(session, posts, viewer_student_id=viewer_student_id)


async def get_public_post(session: AsyncSession, viewer_user_id: str, post_id: int) -> PublicPostDetail:
    post = (await session.exec(select(Post).where(Post.id == post_id, public_post_predicate()))).one_or_none()
    if post is None:
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    summary = (await _project_page(session, [post], viewer_user_id))[0]
    return PublicPostDetail(**summary.model_dump(), body=post.body,
                            read_threshold_seconds=read_threshold_seconds(summary.body_char_count))


async def list_public_posts(
    session: AsyncSession, viewer_user_id: str, *, student_id: int | None = None,
    activity_id: int | None = None, limit: int = 20, cursor: str | None = None,
) -> Page[PublicPostSummary]:
    kind = "student_posts" if student_id is not None else "activity_posts" if activity_id is not None else "feed"
    query = select(Post).where(public_post_predicate())
    if student_id is not None:
        await _profile_author(session, student_id)
        query = query.where(Post.student_id == student_id, public_named_post_predicate())
    if activity_id is not None:
        await attendance.require_readable_activity(session, activity_id)
        query = query.join(PostActivity, PostActivity.post_id == Post.id).where(PostActivity.activity_id == activity_id)
    if cursor is not None:
        key = decode_cursor(cursor, kind=kind)
        query = query.where(tuple_(Post.published_at, Post.id) < tuple_(key["published_at"], key["post_id"]))
    rows = list((await session.exec(query.order_by(Post.published_at.desc(), Post.id.desc()).limit(limit + 1))).all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    return Page[PublicPostSummary](items=await _project_page(session, rows, viewer_user_id), has_more=has_more,
        next_cursor=encode_cursor({"published_at": rows[-1].published_at, "post_id": rows[-1].id}, kind=kind) if has_more else None)


async def _profile_author(session: AsyncSession, student_id: int) -> AuthorSummary:
    row = (await session.exec(select(Student.id, User.name).join(User, User.id == Student.user_id)
                             .where(Student.id == student_id))).one_or_none()
    if row is None:
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    return AuthorSummary(student_id=row[0], name=row[1])


async def get_writing_profile(session: AsyncSession, student_id: int) -> WritingProfile:
    author = await _profile_author(session, student_id)
    post_count = (await session.exec(select(func.count()).select_from(Post).where(
        Post.student_id == student_id, public_named_post_predicate()))).one()
    collection_count = (await session.exec(select(func.count()).select_from(Collection).where(
        Collection.student_id == student_id, Collection.deleted_at.is_(None)))).one()
    return WritingProfile(author=author, published_post_count=post_count, collection_count=collection_count)
