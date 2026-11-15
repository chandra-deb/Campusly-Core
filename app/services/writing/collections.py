"""Author-owned collections. Membership never grants post visibility."""
from datetime import datetime, timezone

from sqlalchemy import and_, func, or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.student import Student
from app.models.user import User
from app.models.writing import Collection, CollectionPost, Post
from app.schemas.writing.common import AuthorSummary, Page
from app.schemas.writing.collections import (
    CollectionMembershipRequest, CollectionMembershipResponse, CollectionResponse,
    CreateCollectionRequest, UpdateCollectionRequest,
)
from app.schemas.writing.posts import PublicPostSummary
from app.services.writing.policy import (
    decode_cursor, encode_cursor, is_publicly_visible, lock_post,
    normalize_collection_name, project_post_page, public_named_post_predicate,
    validate_text, writing_error,
)


async def _collection(session, collection_id, *, student_id=None, lock=False, include_deleted=False):
    query = select(Collection).where(Collection.id == collection_id)
    if student_id is not None:
        query = query.where(Collection.student_id == student_id)
    if not include_deleted:
        query = query.where(Collection.deleted_at.is_(None))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    collection = (await session.exec(query)).one_or_none()
    if collection is None:
        raise writing_error('RESOURCE_NOT_FOUND', 'Resource not found.')
    return collection


async def _project_collections(session, collections):
    if not collections:
        return []
    authors = dict((await session.exec(select(Student.id, User.name).join(
        User, Student.user_id == User.id).where(Student.id.in_({row.student_id for row in collections})))).all())
    counts = dict((await session.exec(select(CollectionPost.collection_id, func.count(Post.id))
        .join(Post, Post.id == CollectionPost.post_id)
        .join(Collection, Collection.id == CollectionPost.collection_id)
        .where(CollectionPost.collection_id.in_([row.id for row in collections]),
               public_named_post_predicate(), Post.student_id == Collection.student_id)
        .group_by(CollectionPost.collection_id))).all())
    return [CollectionResponse(id=row.id, name=row.name, description=row.description,
        author=AuthorSummary(student_id=row.student_id, name=authors[row.student_id]),
        visible_post_count=counts.get(row.id, 0), created_at=row.created_at, updated_at=row.updated_at)
        for row in collections]


def _name_conflict(exc):
    original = exc.orig
    return (getattr(getattr(original, 'diag', None), 'constraint_name', None) == 'uq_writing_collections_student_name'
            or getattr(getattr(original, '__cause__', None), 'constraint_name', None) == 'uq_writing_collections_student_name')


async def create_collection(session: AsyncSession, student_id: int, data: CreateCollectionRequest) -> CollectionResponse:
    name, name_key = normalize_collection_name(data.name)
    description = validate_text(data.description, field='description', maximum=500).stored_text
    collection = Collection(student_id=student_id, name=name, name_key=name_key, description=description)
    session.add(collection)
    try:
        await session.flush()
        response = (await _project_collections(session, [collection]))[0]
        await session.commit()
        return response
    except IntegrityError as exc:
        await session.rollback()
        if _name_conflict(exc):
            raise writing_error('COLLECTION_NAME_EXISTS', 'A collection with this name already exists.') from None
        raise


async def update_collection(session: AsyncSession, student_id: int, collection_id: int,
                            data: UpdateCollectionRequest) -> CollectionResponse:
    collection = await _collection(session, collection_id, student_id=student_id, lock=True)
    changed = False
    if 'name' in data.model_fields_set:
        name, name_key = normalize_collection_name(data.name)
        if collection.name != name or collection.name_key != name_key:
            collection.name, collection.name_key = name, name_key
            changed = True
    if 'description' in data.model_fields_set:
        description = validate_text(data.description, field='description', maximum=500).stored_text
        if collection.description != description:
            collection.description = description
            changed = True
    if changed:
        collection.updated_at = datetime.now(timezone.utc)
        session.add(collection)
    try:
        await session.flush()
        response = (await _project_collections(session, [collection]))[0]
        await session.commit()
        return response
    except IntegrityError as exc:
        await session.rollback()
        if _name_conflict(exc):
            raise writing_error('COLLECTION_NAME_EXISTS', 'A collection with this name already exists.') from None
        raise


async def delete_collection(session: AsyncSession, student_id: int, collection_id: int) -> None:
    collection = await _collection(session, collection_id, student_id=student_id, lock=True, include_deleted=True)
    if collection.deleted_at is None:
        collection.deleted_at = collection.updated_at = datetime.now(timezone.utc)
        session.add(collection)
    await session.commit()


async def get_collection(session: AsyncSession, collection_id: int) -> CollectionResponse:
    return (await _project_collections(session, [await _collection(session, collection_id)]))[0]


async def list_collections(session: AsyncSession, student_id: int, *, limit=20, cursor=None) -> Page[CollectionResponse]:
    # Parent author existence precedes child pagination, without disclosing roll numbers.
    if await session.get(Student, student_id) is None:
        raise writing_error('RESOURCE_NOT_FOUND', 'Resource not found.')
    query = select(Collection).where(Collection.student_id == student_id, Collection.deleted_at.is_(None))
    if cursor is not None:
        key = decode_cursor(cursor, kind='collections')
        query = query.where(or_(Collection.created_at < key['created_at'],
            and_(Collection.created_at == key['created_at'], Collection.id < key['collection_id'])))
    rows = (await session.exec(query.order_by(Collection.created_at.desc(), Collection.id.desc()).limit(limit + 1))).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = encode_cursor({'created_at': rows[-1].created_at, 'collection_id': rows[-1].id}, kind='collections') if has_more else None
    return Page[CollectionResponse](items=await _project_collections(session, rows), next_cursor=next_cursor, has_more=has_more)


async def list_collection_posts(session: AsyncSession, collection_id: int, *, viewer_student_id=None,
                               limit=20, cursor=None) -> Page[PublicPostSummary]:
    collection = await _collection(session, collection_id)
    query = select(Post, CollectionPost.position).join(CollectionPost, CollectionPost.post_id == Post.id).where(
        CollectionPost.collection_id == collection_id, Post.student_id == collection.student_id,
        public_named_post_predicate())
    if cursor is not None:
        key = decode_cursor(cursor, kind='collection_posts')
        if key['null_group'] == 1:
            query = query.where(CollectionPost.position.is_(None), Post.id > key['post_id'])
        else:
            query = query.where(or_(CollectionPost.position.is_(None), CollectionPost.position > key['position'],
                and_(CollectionPost.position == key['position'], Post.id > key['post_id'])))
    rows = (await session.exec(query.order_by(CollectionPost.position.asc().nulls_last(), Post.id.asc()).limit(limit + 1))).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = None
    if has_more:
        last_post, position = rows[-1]
        next_cursor = encode_cursor({'null_group': int(position is None), 'position': position, 'post_id': last_post.id}, kind='collection_posts')
    items = await project_post_page(session, [row[0] for row in rows], viewer_student_id=viewer_student_id)
    return Page[PublicPostSummary](items=items, next_cursor=next_cursor, has_more=has_more)


async def put_collection_post(session: AsyncSession, student_id: int, collection_id: int, post_id: int,
                              data: CollectionMembershipRequest) -> CollectionMembershipResponse:
    # Check the parent before revealing a child's state; lock in post -> collection order.
    await _collection(session, collection_id, student_id=student_id)
    post = await lock_post(session, post_id)
    await _collection(session, collection_id, student_id=student_id, lock=True)
    if post.student_id != student_id or post.deleted_at is not None:
        raise writing_error('RESOURCE_NOT_FOUND', 'Resource not found.')
    if post.status != 'PUBLISHED' or post.is_anonymous:
        raise writing_error('COLLECTION_POST_NOT_ALLOWED')
    membership = await session.get(CollectionPost, (collection_id, post_id))
    # Retained hidden membership may be reordered, but hidden content cannot newly enter.
    if not is_publicly_visible(post) and membership is None:
        raise writing_error('RESOURCE_NOT_FOUND', 'Resource not found.')
    statement = insert(CollectionPost).values(collection_id=collection_id, post_id=post_id, position=data.position)
    statement = statement.on_conflict_do_update(index_elements=['collection_id', 'post_id'], set_={'position': data.position})
    await session.exec(statement)
    response = CollectionMembershipResponse(collection_id=collection_id, post_id=post_id, position=data.position)
    await session.commit()
    return response


async def remove_collection_post(session: AsyncSession, student_id: int, collection_id: int, post_id: int) -> None:
    from sqlalchemy import delete
    await _collection(session, collection_id, student_id=student_id)
    # An absent membership is success even if its supplied post no longer exists.
    await session.exec(select(Post.id).where(Post.id == post_id).with_for_update())
    await _collection(session, collection_id, student_id=student_id, lock=True)
    await session.exec(delete(CollectionPost).where(CollectionPost.collection_id == collection_id, CollectionPost.post_id == post_id))
    await session.commit()
