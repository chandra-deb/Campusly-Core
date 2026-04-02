from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.enums import OrgRole
from app.models.organization import DEFAULT_ORGANIZATION_LOGO_URL


class OrganizationCreate(BaseModel):
    name: str = Field(..., min_length=3, max_length=64, description="Name of the organization")
    description: Optional[str] = Field(None, description="Description of the organization")
    logo_url: Optional[str] = Field(
        DEFAULT_ORGANIZATION_LOGO_URL,
        max_length=500,
        description="Public URL to the organization logo"
    )


class OrganizationUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=64, description="Updated organization name")
    description: Optional[str] = Field(None, description="Updated organization description")
    logo_url: Optional[str] = Field(None, max_length=500, description="Updated organization logo URL")
    is_active: Optional[bool] = Field(None, description="Whether organization is active")

    @model_validator(mode="after")
    def validate_payload_not_empty(self):
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update")
        return self


class AssignPresidentRequest(BaseModel):
    student_id: str = Field(
        ...,
        min_length=1,
        max_length=50,
        description="University student ID to assign as president"
    )


class OrganizationResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    logo_url: Optional[str]
    is_active: bool
    created_by: Optional[str]

    model_config = {"from_attributes": True}


class OrganizationInfoResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    logo_url: Optional[str]
    is_active: bool

    model_config = {"from_attributes": True}


class OrganizationRoleResponse(BaseModel):
    id: int
    student_id: int
    org_id: int
    role: OrgRole
    is_active: bool

    model_config = {"from_attributes": True}


class PresidentInfoResponse(BaseModel):
    """Response schema for organization president information."""

    role_id: int
    assigned_at: str
    is_active: bool
    student_id: str
    department: str
    year: int
    phone: Optional[str] = None
    user_id: str
    name: str
    email: str

    model_config = {"from_attributes": True}


class OrganizationMemberCreateRequest(BaseModel):
    student_id: int = Field(
        ...,
        ge=1,
        description="Numeric student table ID to add"
    )
    role: OrgRole = Field(
        default=OrgRole.MEMBER,
        description="Role to assign (MEMBER or VICE_PRESIDENT)"
    )

    model_config = {"extra": "forbid"}

    @field_validator("role")
    @classmethod
    def validate_member_role(cls, value: OrgRole) -> OrgRole:
        if value == OrgRole.PRESIDENT:
            raise ValueError("President role assignment is restricted to admin endpoints")
        return value


class OrganizationMemberUpdateRequest(BaseModel):
    role: OrgRole = Field(..., description="Updated role (MEMBER or VICE_PRESIDENT)")

    @field_validator("role")
    @classmethod
    def validate_member_role(cls, value: OrgRole) -> OrgRole:
        if value == OrgRole.PRESIDENT:
            raise ValueError("President role assignment is restricted to admin endpoints")
        return value


class OrganizationMemberResponse(BaseModel):
    role_id: int
    org_id: int
    role: OrgRole
    assigned_at: str
    is_active: bool
    student_id: str
    department: str
    year: int
    phone: Optional[str] = None
    user_id: str
    name: str
    email: str


class OrganizationMembersResponse(BaseModel):
    members: list[OrganizationMemberResponse]
    total: int
    skip: int
    limit: int


class OrganizationDetailResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    logo_url: Optional[str]
    is_active: bool
    created_by: Optional[str]
    president: Optional[PresidentInfoResponse] = None
    members: list[OrganizationMemberResponse]
    total_members: int


class AdminStatsOverviewResponse(BaseModel):
    """Platform KPI counters shown on the admin dashboard home."""

    total_organizations: int
    active_organizations: int
    organizations_without_president: int
    total_activities: int
    active_activities: int
    total_registrations: int
    total_students: int

