"""
Member Invite Service - Business logic for organization member invite links.
Handles generation, retrieval, revocation, and validation of secret invite tokens.
"""
from datetime import datetime, timezone
from uuid import uuid4
from sqlmodel import select, func
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.organization_role import OrganizationRole
from app.models.enums import ActivityStatus, RegistrationStatus
from app.schemas.member_invite import (
    MemberInviteResponse,
    MemberInviteInfoResponse,
    MemberInviteRevokeResponse,
)
from app.exceptions import ValidationError


# Priority boost constant for org members using invite link
MEMBER_INVITE_PRIORITY_BOOST = 1000


class MemberInviteService:
    """Service for managing member invite links for activities."""
    
    # Base URL for generating invite links
    # TODO: Move to config when deploying to production
    BASE_URL = "https://cams.app"
    
    @staticmethod
    def _build_invite_url(activity_id: int, token: str) -> str:
        """Build the full invite URL for an activity."""
        return f"{MemberInviteService.BASE_URL}/activities/{activity_id}/register?invite={token}"
    
    @staticmethod
    async def generate_invite_token(
        session: AsyncSession,
        activity: Activity
    ) -> MemberInviteResponse:
        """
        Generate a new invite token for an activity.
        Invalidates any previous token.
        
        Args:
            session: Database session
            activity: The activity to generate invite for
            
        Returns:
            MemberInviteResponse with new token and URL
            
        Raises:
            ValidationError: If activity is not in PUBLISHED status or registration is closed
        """
        # Validate activity status
        if activity.status != ActivityStatus.PUBLISHED:
            raise ValidationError(
                "Cannot generate invite link for unpublished activity. "
                "Activity must be in PUBLISHED status."
            )
        
        # Validate registration is still open
        now = datetime.now(timezone.utc)
        if activity.registration_close and now > activity.registration_close:
            raise ValidationError(
                "Cannot generate invite link after registration has closed."
            )
        
        # Generate new token (invalidates any previous token)
        new_token = str(uuid4())
        activity.member_invite_token = new_token
        activity.member_invite_created_at = now
        activity.updated_at = now
        
        session.add(activity)
        await session.commit()
        await session.refresh(activity)
        
        assert activity.id is not None, "Activity must have an ID"
        
        # Determine if this is a regeneration
        message = "New invite link generated. Previous link (if any) is now invalid."
        
        return MemberInviteResponse(
            invite_token=new_token,
            invite_url=MemberInviteService._build_invite_url(activity.id, new_token),
            created_at=now,
            message=message
        )
    
    @staticmethod
    async def get_invite_info(
        session: AsyncSession,
        activity: Activity
    ) -> MemberInviteInfoResponse:
        """
        Get current invite link information for an activity.
        
        Args:
            session: Database session
            activity: The activity to get invite info for
            
        Returns:
            MemberInviteInfoResponse with current invite status
        """
        assert activity.id is not None, "Activity must have an ID"
        
        if not activity.member_invite_token:
            return MemberInviteInfoResponse(
                has_invite=False,
                invite_token=None,
                invite_url=None,
                created_at=None,
                usage_count=0
            )
        
        # Count registrations that used this invite token
        # Note: This requires the `used_member_invite` field on ActivityRegistration
        # which will be added in Phase 6. For now, return 0.
        # TODO: Implement usage count when Phase 6 is complete
        usage_count = 0
        
        # Future implementation (Phase 6):
        # statement = select(func.count(ActivityRegistration.id)).where(
        #     ActivityRegistration.activity_id == activity.id,
        #     ActivityRegistration.used_member_invite == True,
        #     ActivityRegistration.status == RegistrationStatus.REGISTERED
        # )
        # result = await session.exec(statement)
        # usage_count = result.first() or 0
        
        return MemberInviteInfoResponse(
            has_invite=True,
            invite_token=activity.member_invite_token,
            invite_url=MemberInviteService._build_invite_url(
                activity.id, 
                activity.member_invite_token
            ),
            created_at=activity.member_invite_created_at,
            usage_count=usage_count
        )
    
    @staticmethod
    async def revoke_invite(
        session: AsyncSession,
        activity: Activity
    ) -> MemberInviteRevokeResponse:
        """
        Revoke the current invite link for an activity.
        
        Args:
            session: Database session
            activity: The activity to revoke invite for
            
        Returns:
            MemberInviteRevokeResponse with confirmation
            
        Raises:
            ValidationError: If no invite link exists to revoke
        """
        if not activity.member_invite_token:
            raise ValidationError(
                "No invite link exists for this activity."
            )
        
        # Clear the invite token
        activity.member_invite_token = None
        activity.member_invite_created_at = None
        activity.updated_at = datetime.now(timezone.utc)
        
        session.add(activity)
        await session.commit()
        
        return MemberInviteRevokeResponse(
            message="Invite link revoked successfully"
        )
    
    @staticmethod
    async def check_org_membership(
        session: AsyncSession,
        student_id: int,
        org_id: int
    ) -> bool:
        """
        Check if a student has any active role in the organization.
        
        Args:
            session: Database session
            student_id: Student to check
            org_id: Organization to check membership in
            
        Returns:
            True if student has an active role (PRESIDENT, VICE_PRESIDENT, or MEMBER)
        """
        statement = select(OrganizationRole).where(
            OrganizationRole.student_id == student_id,
            OrganizationRole.org_id == org_id,
            OrganizationRole.is_active == True
        )
        result = await session.exec(statement)
        return result.first() is not None
    
    @staticmethod
    async def validate_invite_for_registration(
        session: AsyncSession,
        activity: Activity,
        student_id: int,
        invite_token: str
    ) -> bool:
        """
        Validate an invite token for registration.
        
        Checks:
        1. Token matches the activity's current invite token
        2. Student is an active member of the organization
        
        Args:
            session: Database session
            activity: The activity being registered for
            student_id: Student attempting to use the invite
            invite_token: The invite token provided
            
        Returns:
            True if validation passes
            
        Raises:
            ValidationError: If token is invalid or student is not an org member
        """
        assert activity.id is not None, "Activity must have an ID"
        
        # 1. Validate token matches activity
        if not activity.member_invite_token:
            raise ValidationError("This activity does not have an active invite link.")
        
        if activity.member_invite_token != invite_token:
            raise ValidationError("Invalid or expired invite link.")
        
        # 2. Check student is org member
        is_member = await MemberInviteService.check_org_membership(
            session=session,
            student_id=student_id,
            org_id=activity.org_id
        )
        
        if not is_member:
            raise ValidationError(
                "This invite link is only for organization members. "
                "You must be a member of the organizing group to use this link."
            )
        
        return True
