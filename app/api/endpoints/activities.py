"""
Activity management endpoints.
Allows presidents to create activities, add sessions, configure stamp rules, and publish.
"""
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.database import get_session
from app.api.dependencies.auth import get_current_user
from app.models.user import User
from app.services.activity_service import ActivityService
from app.schemas.activity import (
    ActivityCreateRequest,
    ActivitySessionCreateRequest,
    StampRuleCreateRequest,
    ActivityResponse,
    ActivitySessionResponse,
    StampRuleResponse,
    ActivityDetailResponse
)
from app.exceptions import ValidationError, NotFoundError


router = APIRouter()


@router.post("/", response_model=ActivityResponse, status_code=status.HTTP_201_CREATED)
async def create_activity(
    request: ActivityCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Create a new activity in DRAFT status.
    
    **Permission**: President or Admin
    
    Creates the activity container without sessions. Sessions must be added separately.
    """
    try:
        activity = await ActivityService.create_activity(
            session=session,
            request=request,
            created_by_user_id=current_user.id
        )
        return activity
    except ValidationError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/{activity_id}/sessions", response_model=ActivitySessionResponse, status_code=status.HTTP_201_CREATED)
async def add_session(
    activity_id: int,
    request: ActivitySessionCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Add a session (specific date) to an activity.
    
    **Permission**: President or Admin (creator of activity)
    
    **Validation**:
    - Session date must be within activity's start/end range
    - Cannot add duplicate sessions on the same date
    """
    try:
        activity_session = await ActivityService.add_session(
            session=session,
            activity_id=activity_id,
            request=request
        )
        return activity_session
    except NotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValidationError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/{activity_id}/stamp-rules", response_model=StampRuleResponse, status_code=status.HTTP_201_CREATED)
async def add_stamp_rule(
    activity_id: int,
    request: StampRuleCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Add a stamp rule to an activity.
    
    **Permission**: President or Admin (creator of activity)
    
    Stamp rules define how students earn stamps (e.g., attend 2 out of 3 sessions).
    """
    try:
        stamp_rule = await ActivityService.add_stamp_rule(
            session=session,
            activity_id=activity_id,
            request=request
        )
        return stamp_rule
    except NotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValidationError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.patch("/{activity_id}/publish", response_model=ActivityResponse)
async def publish_activity(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Publish an activity, making it visible to students.
    
    **Permission**: President or Admin (creator of activity)
    
    **Validation**:
    - Activity must be in DRAFT status
    - Activity must have at least one session
    
    Once published, the activity becomes visible for student registration.
    """
    try:
        activity = await ActivityService.publish_activity(
            session=session,
            activity_id=activity_id
        )
        return activity
    except NotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValidationError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/{activity_id}", response_model=ActivityDetailResponse)
async def get_activity(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Get activity details with sessions and stamp rules.
    
    **Permission**: Any authenticated user
    
    Returns complete activity information including all sessions and configured stamp rules.
    """
    activity = await ActivityService.get_activity_with_details(
        session=session,
        activity_id=activity_id
    )
    
    if not activity:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Activity with id {activity_id} not found"
        )
    
    return activity
