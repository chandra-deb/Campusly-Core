"""
Organization block endpoints.

Presidents block students from registering for their organization's upcoming
activities, with a required reason that the student will see.
All endpoints require the caller to be the president of {org_id}.
"""
from typing import Annotated
from fastapi import APIRouter, Depends, Query, status
from sqlmodel.ext.asyncio.session import AsyncSession
import redis.asyncio as redis

from app.api.dependencies.auth import require_president_of_org
from app.api.dependencies.core import get_redis, get_session
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.schemas.block import (
    ActiveBlocksResponse,
    BlockCandidatesResponse,
    BlockCreateRequest,
    BlockCreateResponse,
    UnblockBatchRequest,
    UnblockResponse,
    UnblockStudentsRequest,
)
from app.services.block_service import BlockService

router = APIRouter(prefix="/organizations/{org_id}", tags=["Organization Blocks"])

PresidentData = Annotated[
    tuple[Student, OrganizationRole, Organization],
    Depends(require_president_of_org),
]


@router.get(
    "/blocks/candidates",
    response_model=BlockCandidatesResponse,
    summary="Preview students who registered in the selected activities",
)
async def get_block_candidates(
    org_id: int,
    _president_data: PresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
    source_activity_ids: str = Query(
        ..., description="Comma-separated activity IDs, e.g. `1,2`"
    ),
):
    """
    Preview step before blocking: lists students with a REGISTERED registration in
    the selected activities. The president unticks people, then sends the rest as
    `exclude_student_ids` to `POST /blocks`.
    """
    return await BlockService.get_candidates(
        session=session,
        org_id=org_id,
        source_activity_ids=BlockService.parse_id_list(source_activity_ids),
    )


@router.post(
    "/blocks",
    response_model=BlockCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Block students (one batch = one reason)",
)
async def create_blocks(
    org_id: int,
    request: BlockCreateRequest,
    president_data: PresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
):
    """
    Block students from registering for this organization's activities.

    The `reason` is shown to the blocked student exactly as typed.
    Ends by `expires_at`, by `max_activities`, or both - whichever comes first.
    Students who already have an active block are skipped and listed in the response.
    """
    student, _role, _org = president_data
    assert student.id is not None, "Student must have an ID"
    return await BlockService.create_blocks(
        session=session,
        redis_client=redis_client,
        org_id=org_id,
        blocker_student_id=student.id,
        blocker_user_id=student.user_id,
        request=request,
    )


@router.get(
    "/blocks",
    response_model=ActiveBlocksResponse,
    summary="List active blocks grouped by batch",
)
async def list_blocks(
    org_id: int,
    _president_data: PresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Active blocks of this organization, grouped by batch (reason)."""
    return await BlockService.list_active_blocks(session=session, org_id=org_id)


@router.post(
    "/block-batches/{batch_id}/unblock",
    response_model=UnblockResponse,
    summary="Unblock a whole batch or selected students of it",
)
async def unblock_batch(
    org_id: int,
    batch_id: int,
    request: UnblockBatchRequest,
    president_data: PresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
):
    """Omit `student_ids` to lift every active block in the batch."""
    student, _role, _org = president_data
    return await BlockService.unblock_batch(
        session=session,
        redis_client=redis_client,
        org_id=org_id,
        batch_id=batch_id,
        lifted_by_user_id=student.user_id,
        student_ids=request.student_ids,
    )


@router.post(
    "/blocks/unblock",
    response_model=UnblockResponse,
    summary="Unblock selected students across batches",
)
async def unblock_students(
    org_id: int,
    request: UnblockStudentsRequest,
    president_data: PresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
):
    """Lift the active block of each selected student, whichever batch it belongs to."""
    student, _role, _org = president_data
    return await BlockService.unblock_students(
        session=session,
        redis_client=redis_client,
        org_id=org_id,
        student_ids=request.student_ids,
        lifted_by_user_id=student.user_id,
    )
