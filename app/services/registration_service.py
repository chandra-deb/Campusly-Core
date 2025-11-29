"""
Registration service - Business logic for student activity registration.

Handles:
- Registration with pessimistic locking for race condition safety
- Waitlist management with FIFO promotion
- Withdrawal and cancellation
- Two-phase validation (quick checks first, then lock for capacity)

Design Decisions:
- Pessimistic locking (SELECT FOR UPDATE) for capacity checks
- No re-registration after withdrawal
- Lazy waitlist expiry (checked during promotion)
- Leave position gaps after promotion (simplicity)
"""
from datetime import datetime
from typing import Optional
from sqlmodel import select, func, col, update
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.student import Student
from app.models.enums import (
    ActivityStatus,
    RegistrationStatus,
    WaitlistStatus
)
from app.schemas.registration import (
    RegistrationResponse,
    WaitlistPositionResponse,
    RegistrationResultResponse,
    MyRegistrationsResponse,
    ActivityRegistrationsResponse,
    ActivityRegistrationInfo,
    ActivityWaitlistInfo,
    WithdrawResponse,
    CancelRegistrationResponse
)
from app.exceptions import (
    NotFoundError,
    ValidationError,
    ConflictError
)


class RegistrationService:
    """Service for managing activity registrations."""
    
    # =========================================================================
    # PRIVATE HELPERS
    # =========================================================================
    
    @staticmethod
    async def _get_existing_registration(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> Optional[ActivityRegistration]:
        """Get any existing registration (any status) for student/activity."""
        stmt = select(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.student_id == student_id
        )
        result = await session.exec(stmt)
        return result.first()
    
    @staticmethod
    async def _get_existing_waitlist_entry(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> Optional[RegistrationWaitlist]:
        """Get any existing waitlist entry for student/activity."""
        stmt = select(RegistrationWaitlist).where(
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.student_id == student_id
        )
        result = await session.exec(stmt)
        return result.first()
    
    @staticmethod
    async def _count_active_registrations(
        session: AsyncSession,
        activity_id: int
    ) -> int:
        """Count registrations with REGISTERED status."""
        stmt = select(func.count(ActivityRegistration.id)).where(  # type: ignore[arg-type]
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED
        )
        result = await session.exec(stmt)
        count = result.one()
        return count or 0
    
    @staticmethod
    async def _count_waiting_entries(
        session: AsyncSession,
        activity_id: int
    ) -> int:
        """Count waitlist entries with WAITING status."""
        stmt = select(func.count(RegistrationWaitlist.id)).where(  # type: ignore[arg-type]
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.status == WaitlistStatus.WAITING
        )
        result = await session.exec(stmt)
        count = result.one()
        return count or 0
    
    @staticmethod
    async def _add_to_waitlist(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> RegistrationWaitlist:
        """
        Add a student to the waitlist.
        Position is calculated based on current max position + 1.
        """
        # Get current max position
        stmt = (
            select(func.max(RegistrationWaitlist.position))
            .where(RegistrationWaitlist.activity_id == activity_id)
        )
        result = await session.exec(stmt)
        max_position = result.one()
        
        next_position = 1 if max_position is None else max_position + 1
        
        waitlist_entry = RegistrationWaitlist(
            activity_id=activity_id,
            student_id=student_id,
            position=next_position,
            status=WaitlistStatus.WAITING,
            joined_at=datetime.now()
        )
        
        session.add(waitlist_entry)
        await session.commit()
        await session.refresh(waitlist_entry)
        
        return waitlist_entry


# Create singleton instance for convenience
registration_service = RegistrationService()
