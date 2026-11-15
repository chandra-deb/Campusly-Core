"""Idempotent interaction facts and counters, serialized by the containing post."""
from sqlalchemy import delete, update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.writing import Post, PostLike, PostRead
from app.schemas.writing.posts import LikeResponse, ReadResponse
from app.services.writing.policy import is_publicly_visible, lock_post, writing_error


async def set_like(session: AsyncSession, post_id: int, student_id: int, *, liked: bool) -> LikeResponse:
    post = await lock_post(session, post_id)
    if not is_publicly_visible(post):
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    if liked:
        statement = insert(PostLike).values(post_id=post_id, student_id=student_id).on_conflict_do_nothing(
            index_elements=[PostLike.post_id, PostLike.student_id]).returning(PostLike.post_id)
    else:
        statement = delete(PostLike).where(PostLike.post_id == post_id,
            PostLike.student_id == student_id).returning(PostLike.post_id)
    changed = (await session.exec(statement)).scalar_one_or_none() is not None
    count = post.like_count
    if changed:
        count = (await session.exec(update(Post).where(Post.id == post_id).values(
            like_count=Post.like_count + (1 if liked else -1)).returning(Post.like_count))).scalar_one()
    response = LikeResponse(post_id=post_id, has_liked=liked, like_count=count)
    await session.commit()
    return response


async def record_read(session: AsyncSession, post_id: int, reader_id: str,
                      *, student_id: int | None) -> ReadResponse:
    """None identifies an authenticated administrator, who never contributes reads."""
    post = await lock_post(session, post_id)
    if not is_publicly_visible(post):
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")
    counted = False
    count = post.read_count
    if student_id is not None and student_id != post.student_id:
        counted = (await session.exec(insert(PostRead).values(post_id=post_id, reader_id=reader_id)
            .on_conflict_do_nothing(index_elements=[PostRead.post_id, PostRead.reader_id])
            .returning(PostRead.post_id))).scalar_one_or_none() is not None
        if counted:
            count = (await session.exec(update(Post).where(Post.id == post_id).values(
                read_count=Post.read_count + 1).returning(Post.read_count))).scalar_one()
    response = ReadResponse(post_id=post_id, counted=counted, read_count=count)
    await session.commit()
    return response
