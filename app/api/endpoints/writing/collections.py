"""Collection endpoints; active DB-backed authentication and server ownership."""
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user, get_student_profile
from app.api.dependencies.core import get_session
from app.api.dependencies.writing import require_writing_enabled
from app.api.endpoints.writing.route import WritingRoute
from app.models.enums import UserType
from app.models.student import Student
from app.models.user import User
from app.schemas.writing.common import Page
from app.schemas.writing.collections import (
    CreateCollectionRequest, UpdateCollectionRequest, CollectionResponse,
    CollectionMembershipRequest, CollectionMembershipResponse,
)
from app.schemas.writing.posts import PublicPostSummary
from app.services.writing import collections as service

router = APIRouter(tags=['Writing collections'], route_class=WritingRoute, dependencies=[Depends(require_writing_enabled)])
Session = Annotated[AsyncSession, Depends(get_session)]
StudentActor = Annotated[Student, Depends(get_student_profile)]
Reader = Annotated[User, Depends(get_current_user)]
Limit = Annotated[int, Query(ge=1, le=50)]
PathId = Annotated[int, Path(gt=0)]


@router.post('/collections', status_code=201, response_model=CollectionResponse)
async def create(data: CreateCollectionRequest, student: StudentActor, session: Session):
    return await service.create_collection(session, student.id, data)


@router.patch('/collections/{collection_id}', response_model=CollectionResponse)
async def update(collection_id: PathId, data: UpdateCollectionRequest, student: StudentActor, session: Session):
    return await service.update_collection(session, student.id, collection_id, data)


@router.delete('/collections/{collection_id}', status_code=204)
async def delete(collection_id: PathId, student: StudentActor, session: Session):
    await service.delete_collection(session, student.id, collection_id)
    return Response(status_code=204)


@router.get('/me/collections', response_model=Page[CollectionResponse])
async def mine(student: StudentActor, session: Session, limit: Limit = 20, cursor: str | None = None):
    return await service.list_collections(session, student.id, limit=limit, cursor=cursor)


@router.get('/students/{student_id}/collections', response_model=Page[CollectionResponse])
async def by_author(student_id: PathId, user: Reader, session: Session, limit: Limit = 20, cursor: str | None = None):
    return await service.list_collections(session, student_id, limit=limit, cursor=cursor)


@router.get('/collections/{collection_id}', response_model=CollectionResponse)
async def detail(collection_id: PathId, user: Reader, session: Session):
    return await service.get_collection(session, collection_id)


@router.get('/collections/{collection_id}/posts', response_model=Page[PublicPostSummary])
async def posts(collection_id: PathId, user: Reader, session: Session, limit: Limit = 20, cursor: str | None = None):
    viewer_student_id = None
    if user.user_type == UserType.STUDENT:
        viewer_student_id = (await session.exec(select(Student.id).where(Student.user_id == user.id))).one_or_none()
    return await service.list_collection_posts(session, collection_id, viewer_student_id=viewer_student_id, limit=limit, cursor=cursor)


@router.put('/collections/{collection_id}/posts/{post_id}', response_model=CollectionMembershipResponse)
async def put_post(collection_id: PathId, post_id: PathId, data: CollectionMembershipRequest, student: StudentActor, session: Session):
    return await service.put_collection_post(session, student.id, collection_id, post_id, data)


@router.delete('/collections/{collection_id}/posts/{post_id}', status_code=204)
async def remove_post(collection_id: PathId, post_id: PathId, student: StudentActor, session: Session):
    await service.remove_collection_post(session, student.id, collection_id, post_id)
    return Response(status_code=204)
