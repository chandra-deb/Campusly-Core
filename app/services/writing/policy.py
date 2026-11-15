"""Shared writing policy. No service imports or implicit relationship reads."""
import base64
import binascii
import json
import math
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from sqlalchemy import and_, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from app.models.writing import Post
from app.schemas.writing.common import AuthorSummary, ActivitySummary, WritingLimits
from app.schemas.writing.comments import CommentAuthorProjection
from app.schemas.writing.posts import PostViewer, PublicPostSummary


ERROR_CODES = {
    400: ("TEXT_TOO_SHORT", "TEXT_TOO_LONG", "INVALID_TEXT", "INVALID_ACTIVITY_LINKS",
          "ANONYMOUS_ACTIVITY_CONFLICT", "ANONYMOUS_AUTHOR_REPLY_ONLY", "REPLY_DEPTH_EXCEEDED",
          "COLLECTION_POST_NOT_ALLOWED", "INVALID_CURSOR", "INVALID_FILTER"),
    403: ("WRITING_ROLE_REQUIRED", "ADMIN_REQUIRED"),
    404: ("RESOURCE_NOT_FOUND",),
    409: ("DAILY_POST_LIMIT_REACHED", "STALE_WRITE", "PUBLISHED_METADATA_IMMUTABLE",
          "ACTIVITY_NOT_ELIGIBLE", "POST_NOT_EDITABLE", "COMMENT_UNAVAILABLE",
          "COLLECTION_NAME_EXISTS", "REPORT_ALREADY_RESOLVED"),
    500: ("WRITING_INTERNAL_ERROR",), 503: ("WRITING_DISABLED",),
}

# Explicit Unicode White_Space set, shared with JavaScript; do not use \s.
WHITESPACE = "\u0009\u000a\u000b\u000c\u000d\u0020\u0085\u00a0\u1680" + "".join(chr(i) for i in range(0x2000, 0x200b)) + "\u2028\u2029\u202f\u205f\u3000"
_SPACE_RE = re.compile("[" + WHITESPACE + "]+")
RAW_CAPS = {"body": 40000, "comment": 8000}
TEXT_FIELDS = frozenset(RAW_CAPS) | {"name", "description", "details", "reason"}


@dataclass(frozen=True)
class NormalizedText:
    stored_text: str
    counted_text: str
    char_count: int


def writing_error(code: str, message: str = "Writing request could not be completed.", **details):
    """Construct a CAMS domain exception without echoing request text."""
    cls = NotFoundError if code == "RESOURCE_NOT_FOUND" else (
        ConflictError if code in ERROR_CODES[409] else (
            AuthorizationError if code in ERROR_CODES[403] else ValidationError))
    return cls(message, details={"code": code, **details})


def normalize_writing_text(value: str, *, field: str) -> NormalizedText:
    if not isinstance(value, str) or field not in TEXT_FIELDS:
        raise writing_error("INVALID_TEXT", field=field)
    if field in RAW_CAPS and len(value) > RAW_CAPS[field]:
        raise writing_error("TEXT_TOO_LONG", field=field, max=RAW_CAPS[field])
    value = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    for char in value:
        category = unicodedata.category(char)
        if (category == "Cc" and char not in "\n\t") or (
            category == "Cf" and char not in "\u200c\u200d") or category == "Cs":
            raise writing_error("INVALID_TEXT", field=field)
    counted = _SPACE_RE.sub(" ", value).strip(" ")
    stored = counted if field == "name" else value.strip(WHITESPACE)
    return NormalizedText(stored, counted, len(counted.replace("\u200c", "").replace("\u200d", "")))


def get_writing_limits() -> WritingLimits:
    return WritingLimits(**{key: getattr(settings, "WRITING_" + setting, default)
        for key, setting, default in (
            ("body_min_chars", "POST_BODY_MIN_CHARS", 500),
            ("body_max_chars", "POST_BODY_MAX_CHARS", 10000),
            ("comment_min_chars", "COMMENT_MIN_CHARS", 50),
            ("comment_max_chars", "COMMENT_MAX_CHARS", 2000))})


def validate_text(value: str, *, field: str, minimum: int = 0, maximum: int) -> NormalizedText:
    normalized = normalize_writing_text(value, field=field)
    if normalized.char_count < minimum or normalized.char_count > maximum:
        raise writing_error("TEXT_TOO_SHORT" if normalized.char_count < minimum else "TEXT_TOO_LONG",
                            field=field, normalized_length=normalized.char_count, min=minimum, max=maximum)
    return normalized


def validate_post_text(body: str, *, published: bool = False) -> NormalizedText:
    limits = get_writing_limits()
    return validate_text(body, field="body", minimum=limits.body_min_chars if published else 0,
                         maximum=limits.body_max_chars)


def normalize_collection_name(value: str) -> tuple[str, str]:
    normalized = validate_text(value, field="name", minimum=1, maximum=80)
    return normalized.stored_text, normalized.stored_text.casefold()


def validate_activity_links(activity_ids: list[int], *, is_anonymous: bool) -> None:
    if len(activity_ids) > 3 or len(set(activity_ids)) != len(activity_ids) or any(type(i) is not int or i <= 0 for i in activity_ids):
        raise writing_error("INVALID_ACTIVITY_LINKS")
    if is_anonymous and activity_ids:
        raise writing_error("ANONYMOUS_ACTIVITY_CONFLICT")


def public_post_predicate():
    return and_(Post.status == "PUBLISHED", Post.hidden_at.is_(None), Post.deleted_at.is_(None))


def public_named_post_predicate():
    return and_(public_post_predicate(), Post.is_anonymous.is_(False))


def is_publicly_visible(post) -> bool:
    return post.status == "PUBLISHED" and post.hidden_at is None and post.deleted_at is None


async def lock_post(session: AsyncSession, post_id: int) -> Post:
    result = await session.exec(select(Post).where(Post.id == post_id).with_for_update()
                                .execution_options(populate_existing=True))
    post = result.one_or_none()
    if post is None:
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    return post


def project_author(post, author_student, author_user) -> AuthorSummary | None:
    if post.is_anonymous:
        return None
    return AuthorSummary(student_id=author_student.id, name=author_user.name)


def project_comment_author(post, comment, author_student, author_user) -> CommentAuthorProjection:
    is_author = comment.student_id == post.student_id
    if post.is_anonymous and is_author:
        return CommentAuthorProjection(author=None, author_label="AUTHOR", is_post_author=True)
    return CommentAuthorProjection(author=AuthorSummary(student_id=author_student.id, name=author_user.name),
                                   author_label="STUDENT", is_post_author=is_author)


def project_public_post(post, author_projection: AuthorSummary | None,
                        activity_projections: list[ActivitySummary], viewer: PostViewer) -> PublicPostSummary:
    body = normalize_writing_text(post.body, field="body")
    return PublicPostSummary(id=post.id, excerpt=body.counted_text[:240],
        body_char_count=body.char_count, is_anonymous=post.is_anonymous,
        author=None if post.is_anonymous else author_projection,
        activities=[] if post.is_anonymous else activity_projections,
        published_at=post.published_at, edited_at=post.edited_at,
        like_count=post.like_count, read_count=post.read_count, comment_count=post.comment_count, viewer=viewer)


WRITING_READABLE_ACTIVITY_STATUSES = ("PUBLISHED", "ACTIVE", "COMPLETED", "ARCHIVED")


async def project_post_page(session: AsyncSession, posts: Sequence[Post], *,
                            viewer_student_id: int | None) -> list[PublicPostSummary]:
    """Batch scalar inputs for shared public projection (at most three queries).

    Caller must SQL-filter visibility BEFORE pagination. This loader grants no
    visibility exception, commits nothing, and never reads ORM relationships.
    Accepts current student internal PK, or None for an administrator reader.
    """
    if not posts:
        return []
    from app.models.student import Student
    from app.models.user import User
    from app.models.activity import Activity
    from app.models.writing import PostActivity, PostLike

    named = [post for post in posts if not post.is_anonymous]
    authors = {}
    activities: dict[int, list[ActivitySummary]] = {}
    if named:
        author_rows = await session.exec(select(Student.id, User.name).join(
            User, User.id == Student.user_id).where(Student.id.in_({post.student_id for post in named})))
        authors = {student_id: AuthorSummary(student_id=student_id, name=name)
                   for student_id, name in author_rows.all()}
        # Select only readable metadata in SQL. Unreadable links still produce
        # a generic placeholder; their ID/title is never put into a DTO.
        activity_rows = await session.exec(select(PostActivity.post_id, Activity.id, Activity.title)
            .outerjoin(Activity, and_(Activity.id == PostActivity.activity_id,
                       Activity.status.in_(WRITING_READABLE_ACTIVITY_STATUSES)))
            .where(PostActivity.post_id.in_([post.id for post in named]))
            .order_by(PostActivity.post_id, PostActivity.activity_id))
        for post_id, activity_id, title in activity_rows.all():
            activities.setdefault(post_id, []).append(
                ActivitySummary.unavailable_activity() if activity_id is None else
                ActivitySummary(activity_id=activity_id, title=title, unavailable=False))
    liked = set()
    if viewer_student_id is not None:
        liked = set((await session.exec(select(PostLike.post_id).where(
            PostLike.student_id == viewer_student_id,
            PostLike.post_id.in_([post.id for post in posts])))).all())
    result = []
    for post in posts:
        owner = viewer_student_id is not None and viewer_student_id == post.student_id
        visible = is_publicly_visible(post)
        viewer = PostViewer(has_liked=post.id in liked, can_edit=owner and visible,
            can_delete=owner and post.deleted_at is None, can_hide_comments=owner and visible)
        result.append(project_public_post(post, authors.get(post.student_id),
            activities.get(post.id, []), viewer))
    return result


def read_threshold_seconds(body_char_count: int) -> int:
    return math.ceil(max(10, min(30, body_char_count / 600 * 60 * .30)))


def comment_is_visible(comment) -> bool:
    """Row-effective visibility; deliberately independent of containing post flags.

    Callers gate public operations on the post separately. Counts stay correct while
    posts are hidden/deleted, including admin comment actions on inspected posts.
    """
    return comment.deleted_at is None and comment.author_hidden_at is None and comment.admin_hidden_at is None


async def apply_comment_visibility_delta(session: AsyncSession, post: Post, *, before: bool, after: bool) -> None:
    delta = int(after) - int(before)
    if delta:
        await session.exec(update(Post).where(Post.id == post.id).values(
            comment_count=Post.comment_count + delta).execution_options(synchronize_session="fetch"))


# kind is not encoded: payload contains ONLY ordering data. Callers must scope
# cursors to their current resource/filter; a cursor never grants permission.
CURSOR_FIELDS = {
    "feed": ("published_at", "post_id"), "student_posts": ("published_at", "post_id"),
    "activity_posts": ("published_at", "post_id"), "my_posts": ("created_at", "post_id"),
    "comments": ("created_at", "comment_id"), "replies": ("created_at", "comment_id"),
    "hidden_comments": ("created_at", "comment_id"),
    "collections": ("created_at", "collection_id"),
    "collection_posts": ("null_group", "position", "post_id"),
    "activities": ("activity_id",), "reports": ("created_at", "report_id"),
    "audit_log": ("created_at", "audit_id"), "hidden_posts": ("hidden_at", "post_id"),
}
OrderingKey = dict[str, Any]


def _validate_key(key: Any, kind: str) -> OrderingKey:
    fields = CURSOR_FIELDS.get(kind)
    if not fields or not isinstance(key, dict) or set(key) != set(fields):
        raise ValueError("Invalid key fields")
    result = dict(key)
    for field, value in key.items():
        if field.endswith("_at"):
            if isinstance(value, str):
                value = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("Timezone required")
            result[field] = value.astimezone(timezone.utc)
        elif field == "position":
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError("Invalid position")
        elif field == "null_group":
            if type(value) is not int or value not in (0, 1):
                raise ValueError("Invalid null group")
        elif type(value) is not int or value <= 0:
            raise ValueError("Positive integer required")
    if kind == "collection_posts" and result["null_group"] != int(result["position"] is None):
        raise ValueError("Inconsistent null group")
    return result


def encode_cursor(ordering_key: Mapping[str, Any], *, kind: str) -> str:
    key = _validate_key(dict(ordering_key), kind)
    key = {k: v.isoformat().replace("+00:00", "Z") if isinstance(v, datetime) else v for k, v in key.items()}
    encoded = base64.urlsafe_b64encode(json.dumps({"v": 1, "key": key}, separators=(",", ":")).encode()).decode().rstrip("=")
    if len(encoded) > 2048:
        raise ValueError("Cursor too long")
    return encoded


def decode_cursor(value: str, *, kind: str) -> OrderingKey:
    try:
        if not isinstance(value, str) or not value or len(value.encode()) > 2048 or not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", value):
            raise ValueError("Invalid cursor encoding")
        payload = json.loads(base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True))
        if not isinstance(payload, dict) or set(payload) != {"v", "key"} or type(payload["v"]) is not int or payload["v"] != 1:
            raise ValueError("Invalid cursor version")
        return _validate_key(payload["key"], kind)
    except (ValueError, TypeError, KeyError, UnicodeError, binascii.Error):
        raise writing_error("INVALID_CURSOR", "Invalid cursor.") from None


COUNTER_RECONCILIATION_SQL = """
SELECT p.id,
 p.like_count, (SELECT count(*) FROM post_likes l WHERE l.post_id=p.id) AS actual_likes,
 p.read_count, (SELECT count(*) FROM post_reads r WHERE r.post_id=p.id) AS actual_reads,
 p.comment_count, (SELECT count(*) FROM comments c WHERE c.post_id=p.id
  AND c.deleted_at IS NULL AND c.author_hidden_at IS NULL AND c.admin_hidden_at IS NULL) AS actual_comments
FROM posts p
ORDER BY p.id
"""
