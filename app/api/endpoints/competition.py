from typing import Annotated, List, Optional
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.dependencies.auth import require_admin
from app.models.user import User
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.competition import CompetitionProfile, CompetitionResult
from app.models.enums import PlatformType, RegistrationStatus
from app.exceptions import NotFoundError, ValidationError

router = APIRouter(prefix="/competitions", tags=["Competitions"])

class HackerRankResultItem(BaseModel):
    rank: int = Field(..., ge=1, description="Participant's rank in the competition")
    score: float = Field(..., ge=0, description="Total score achieved")
    time_taken: float = Field(..., ge=0, description="Total time taken in seconds/minutes")
    index: int = Field(..., ge=0, description="Original index in the platform's leaderboard")
    hacker: str = Field(..., min_length=1, max_length=255, description="Platform handle (e.g. username)")
    avatar: Optional[str] = Field(None, max_length=1000, description="URL of the user's avatar")
    timestamp: int = Field(..., gt=0, description="Epoch timestamp of the result generation")

class CompetitionResultImportRequest(BaseModel):
    activity_id: int = Field(..., gt=0, description="ID of the associated activity")
    platform: PlatformType = Field(..., description="Competition platform these results came from")
    results: List[HackerRankResultItem] = Field(..., min_length=1, max_length=5000, description="List of competition results to import")

class ImportResponse(BaseModel):
    total_imported: int
    unmatched_handles: List[str]

@router.post(
    "/import-results",
    status_code=status.HTTP_201_CREATED,
    response_model=ImportResponse,
    summary="Import completion results for an activity."
)
async def import_competition_results(
    payload: CompetitionResultImportRequest,
    admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    # 1. Verify Activity
    activity = await session.get(Activity, payload.activity_id)
    if not activity:
        raise NotFoundError("Activity not found.")

    if activity.required_platform_for_competition is None:
        raise ValidationError(
            "This activity does not have a required competition platform configured."
        )

    if activity.required_platform_for_competition != payload.platform:
        raise ValidationError(
            "Imported result platform does not match this activity's required platform."
        )

    handles = [item.hacker for item in payload.results]

    # 2. Map handles only for students registered in this activity.
    stmt = (
        select(CompetitionProfile)
        .join(
            ActivityRegistration,
            ActivityRegistration.student_id == CompetitionProfile.student_id
        )
        .where(
            ActivityRegistration.activity_id == payload.activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED,
            CompetitionProfile.platform == payload.platform,
            CompetitionProfile.handle.in_(handles)
        )
    )
    db_profiles = await session.exec(stmt)
    handle_to_student = {p.handle: p.student_id for p in db_profiles}
    
    valid_student_ids = list(handle_to_student.values())

    # Pre-fetch existing results to avoid N+1 query problem in the loop
    existing_results_map = {}
    if valid_student_ids:
        exist_stmt = select(CompetitionResult).where(
            CompetitionResult.activity_id == payload.activity_id,
            CompetitionResult.student_id.in_(valid_student_ids)
        )
        existing_db = await session.exec(exist_stmt)
        existing_results_map = {r.student_id: r for r in existing_db}

    # 3. Process results in memory
    imported_student_ids: set[int] = set()
    unmatched = []
    
    for item in payload.results:
        student_id = handle_to_student.get(item.hacker)
        
        if not student_id:
            unmatched.append(item.hacker)
            continue
            
        existing = existing_results_map.get(student_id)
        dt_timestamp = datetime.fromtimestamp(item.timestamp, timezone.utc)
        
        if existing:
            # Update
            existing.rank = item.rank
            existing.score = item.score
            existing.time_taken = item.time_taken
            existing.platform_index = item.index
            existing.avatar_url = item.avatar
            existing.result_timestamp = dt_timestamp
            session.add(existing)
        else:
            # Insert
            new_result = CompetitionResult(
                activity_id=payload.activity_id,
                student_id=student_id,
                platform=payload.platform,
                handle=item.hacker,
                rank=item.rank,
                score=item.score,
                time_taken=item.time_taken,
                platform_index=item.index,
                avatar_url=item.avatar,
                result_timestamp=dt_timestamp
            )
            session.add(new_result)
            existing_results_map[student_id] = new_result
        
        imported_student_ids.add(student_id)
        
    await session.commit()
    
    return ImportResponse(
        total_imported=len(imported_student_ids),
        unmatched_handles=unmatched
    )
