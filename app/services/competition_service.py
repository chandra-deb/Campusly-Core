from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.orm import selectinload
from typing import List, Dict, Optional
from datetime import datetime, timezone
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.competition import CompetitionProfile, CompetitionResult
from app.models.student import Student
from app.models.user import User
from app.models.enums import RegistrationStatus, PlatformType
from app.exceptions import NotFoundError, ValidationError
from app.schemas.competition import (
    CompetitionParticipantResponse, 
    CompetitionParticipantItem, 
    CompetitionResultImportRequest, 
    ImportResponse,
    CompetitionResultsListResponse,
    CompetitionResultItemResponse
)

class CompetitionService:
    @staticmethod
    async def get_competition_participants(session: AsyncSession, activity_id: int) -> CompetitionParticipantResponse:
        from app.services.team_registration_service import ensure_team_registration_current
        await ensure_team_registration_current(session, activity_id)
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError("Activity not found.")

        # Query registered participants
        stmt = (
            select(ActivityRegistration, Student, User, CompetitionProfile)
            .join(Student, ActivityRegistration.student_id == Student.id)
            .join(User, Student.user_id == User.id)
            .outerjoin(
                CompetitionProfile,
                (CompetitionProfile.student_id == Student.id) & 
                (CompetitionProfile.platform == activity.required_platform_for_competition)
            )
            .where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.status == RegistrationStatus.REGISTERED
            )
        )
        
        results = await session.exec(stmt)
        
        participants_data = []
        missing_count = 0
        
        for reg, student, user, profile in results:
            handle = profile.handle if profile else None
            if not handle:
                missing_count += 1
                
            participants_data.append(
                CompetitionParticipantItem(
                    student_id=student.id,
                    student_name=user.name,
                    student_department=student.department,
                    handle=handle,
                    registered_at=reg.registered_at
                )
            )
            
        return CompetitionParticipantResponse(
            activity_id=activity.id,
            activity_title=activity.title,
            required_platform=activity.required_platform_for_competition,
            participants=participants_data,
            participant_count=len(participants_data),
            missing_handle_count=missing_count
        )

    @staticmethod
    async def import_results(session: AsyncSession, payload: CompetitionResultImportRequest) -> ImportResponse:
        # 1. Verify Activity
        from app.services.team_registration_service import ensure_team_registration_current
        await ensure_team_registration_current(session, payload.activity_id)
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
        # Assuming one profile per handler
        handle_to_student = {}
        for p in db_profiles:
            # normalize if platforms are case insensitive, but HackerRank handles are case-sensitive usually. Let's just use exact match as before
            handle_to_student[p.handle] = p.student_id
        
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

    @staticmethod
    async def get_competition_results(session: AsyncSession, activity_id: int) -> CompetitionResultsListResponse:
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError("Activity not found.")

        if not activity.required_platform_for_competition:
            raise ValidationError("This activity does not have a required competition platform.")

        stmt = (
            select(CompetitionResult, Student, User)
            .join(Student, CompetitionResult.student_id == Student.id)
            .join(User, Student.user_id == User.id)
            .where(CompetitionResult.activity_id == activity_id)
            .order_by(CompetitionResult.rank)
        )
        
        results_db = await session.exec(stmt)
        
        results_data = []
        for comp_result, student, user in results_db:
            results_data.append(
                CompetitionResultItemResponse(
                    rank=comp_result.rank,
                    score=comp_result.score,
                    time_taken=comp_result.time_taken,
                    handle=comp_result.handle,
                    avatar_url=comp_result.avatar_url,
                    student_id=student.id,
                    student_name=user.name,
                    student_department=student.department
                )
            )

        return CompetitionResultsListResponse(
            activity_id=activity.id,
            activity_title=activity.title,
            platform=activity.required_platform_for_competition,
            total_participants=len(results_data),
            results=results_data
        )

    @staticmethod
    async def get_student_competition_result(
        session: AsyncSession, 
        activity_id: int, 
        student_id: int
    ) -> Optional[CompetitionResultItemResponse]:
        """
        Get a specific student's competition result for an activity.
        Returns None if not found.
        """
        stmt = (
            select(CompetitionResult, Student, User)
            .join(Student, CompetitionResult.student_id == Student.id)
            .join(User, Student.user_id == User.id)
            .where(
                CompetitionResult.activity_id == activity_id,
                CompetitionResult.student_id == student_id
            )
        )
        
        result = await session.exec(stmt)
        row = result.first()
        
        if not row:
            return None
            
        comp_result, student, user = row
        return CompetitionResultItemResponse(
            rank=comp_result.rank,
            score=comp_result.score,
            time_taken=comp_result.time_taken,
            handle=comp_result.handle,
            avatar_url=comp_result.avatar_url,
            student_id=student.id,
            student_name=user.name,
            student_department=student.department
        )
