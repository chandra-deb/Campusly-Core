"""
Member Invite schemas for organization member priority registration.
Used by presidents to generate and manage secret invite links.
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


class MemberInviteResponse(BaseModel):
    """Response when generating/regenerating a member invite link."""
    
    invite_token: str = Field(..., description="The secret invite token")
    invite_url: str = Field(..., description="Full URL for the invite link")
    created_at: datetime = Field(..., description="When the invite was generated")
    message: Optional[str] = Field(None, description="Optional message about the operation")
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "invite_token": "abc123-uuid-here",
                "invite_url": "https://cams.app/activities/123/register?invite=abc123-uuid-here",
                "created_at": "2026-01-31T10:00:00Z",
                "message": "New invite link generated. Previous link (if any) is now invalid."
            }
        }
    }


class MemberInviteInfoResponse(BaseModel):
    """Response when querying current invite link information."""
    
    has_invite: bool = Field(..., description="Whether an invite link exists")
    invite_token: Optional[str] = Field(None, description="The secret invite token (if exists)")
    invite_url: Optional[str] = Field(None, description="Full URL for the invite link (if exists)")
    created_at: Optional[datetime] = Field(None, description="When the invite was generated")
    usage_count: int = Field(default=0, description="Number of registrations using this invite")
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "has_invite": True,
                "invite_token": "abc123-uuid-here",
                "invite_url": "https://cams.app/activities/123/register?invite=abc123-uuid-here",
                "created_at": "2026-01-31T10:00:00Z",
                "usage_count": 15
            }
        }
    }


class MemberInviteRevokeResponse(BaseModel):
    """Response when revoking a member invite link."""
    
    message: str = Field(..., description="Confirmation message")
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "message": "Invite link revoked successfully"
            }
        }
    }
