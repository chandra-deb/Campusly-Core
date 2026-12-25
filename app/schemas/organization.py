from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.models.enums import OrgRole
from app.services.power_catalog import (
    POWER_CATALOG,
    POWER_PRESETS,
    PowerRiskLevel,
)

class OrganizationCreate(BaseModel):
    name: str = Field(..., min_length=3, max_length=64, description="Name of the organization")
    description: Optional[str] = Field(None, description="Description of the organization")

class AssignPresidentRequest(BaseModel):
    student_user_id: str = Field(..., description="UUID of the student user to assign as president")

class OrganizationResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    is_active: bool
    created_by: str
    
    model_config = {"from_attributes": True}
        

class OrganizationRoleResponse(BaseModel):
    id: int
    student_id: int
    org_id: int
    role: OrgRole
    is_active: bool
    
    model_config = {"from_attributes": True}
        


class ActingPresidentAssignRequest(BaseModel):
    student_id: int = Field(..., description="CAMS student record ID (students.id)")

class ActingPresidentDetails(BaseModel):
    student_id: int = Field(..., description="CAMS student record ID (students.id)")
    university_id: str = Field(..., description="University student ID")
    name: str = Field(..., description="Student full name")
    assigned_by_user_id: Optional[str] = Field(None, description="User who assigned this acting president")
    assigned_at: Optional[datetime] = Field(None, description="When the acting president was assigned")

class ActingPresidentResponse(BaseModel):
    org_id: int
    acting_presidents: list[ActingPresidentDetails] = Field(default_factory=list)

class PresidentInfoResponse(BaseModel):
    """Response schema for organization president information."""
    # From OrganizationRole
    role_id: int
    assigned_at: str  # datetime as ISO string
    is_active: bool
    
    # From Student
    student_id: str  # University student ID
    department: str
    year: int
    phone: Optional[str] = None
    
    # From User
    user_id: str
    name: str
    email: str
    
    model_config = {"from_attributes": True}


# =============================================================================
# V3 Org Members, Dynamic Power Grants & Audit Schemas (strict extra="forbid")
# =============================================================================


def _clean_display_title(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        return None
    if len(trimmed) > 64:
        raise ValueError("display_title must be at most 64 characters")
    return trimmed


def _validate_catalog_power(value: str) -> str:
    if not isinstance(value, str) or value not in POWER_CATALOG:
        raise ValueError(f"Unknown or non-grantable power: {value!r}")
    return value


def _validate_future_expires_at(
    value: Optional[datetime],
    field_name: str,
) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"'{field_name}' must be timezone-aware")
    utc_val = value.astimezone(timezone.utc)
    if utc_val <= datetime.now(timezone.utc) + timedelta(seconds=60):
        raise ValueError(f"'{field_name}' must be more than 60 seconds in the future")
    return utc_val


class PowerCatalogItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    category: str
    label: str
    description: str
    implies: list[str]
    risk_level: PowerRiskLevel


class PowerPresetResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    description: str
    direct_powers: list[str]
    effective_powers: list[str]


class PowerCatalogResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    powers: list[PowerCatalogItemResponse]
    presets: list[PowerPresetResponse]


class OrgPresidentSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: int
    university_id: str
    name: str
    display_title: Optional[str] = None
    assigned_at: Optional[datetime] = None


class MemberPowerGrantItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    power: str
    granted_at: datetime
    expires_at: Optional[datetime] = None


class OrgMemberDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: int
    university_id: str
    name: str
    department: str
    year: int
    display_title: Optional[str] = None
    is_also_acting_president: bool = False
    assigned_at: Optional[datetime] = None
    direct_powers: list[MemberPowerGrantItem] = Field(default_factory=list)
    effective_powers: list[str] = Field(default_factory=list)


class OrgMemberListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: int
    can_manage_members: bool
    president: Optional[OrgPresidentSummary] = None
    acting_presidents: list[ActingPresidentDetails] = Field(default_factory=list)
    members: list[OrgMemberDetailResponse] = Field(default_factory=list)


class OrgMemberAddRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: int = Field(..., ge=1)
    display_title: Optional[str] = None
    preset_id: Optional[str] = None
    powers: Optional[list[str]] = None
    expires_at: Optional[datetime] = None

    @field_validator("student_id", mode="before")
    @classmethod
    def _reject_bool_student_id(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("student_id must be a positive integer")
        return value

    @field_validator("display_title")
    @classmethod
    def _val_display_title(cls, value: Optional[str]) -> Optional[str]:
        return _clean_display_title(value)

    @field_validator("preset_id")
    @classmethod
    def _val_preset_id(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if value not in POWER_PRESETS:
            raise ValueError(f"Unknown preset_id: {value!r}")
        return value

    @field_validator("powers")
    @classmethod
    def _val_powers(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if value is None:
            return None
        seen: set[str] = set()
        validated: list[str] = []
        for raw in value:
            power = _validate_catalog_power(raw)
            if power in seen:
                raise ValueError(f"Duplicate power in powers: {power!r}")
            seen.add(power)
            validated.append(power)
        return validated

    @field_validator("expires_at")
    @classmethod
    def _val_expires_at(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _validate_future_expires_at(value, "expires_at")

    @model_validator(mode="after")
    def _check_preset_or_powers(self) -> "OrgMemberAddRequest":
        if self.preset_id is not None and self.powers is not None:
            raise ValueError("Cannot provide both 'preset_id' and 'powers'")
        return self


class OrgMemberUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_title: Optional[str] = Field(
        ...,
        description="Updated cosmetic display title (null or blank clears)",
    )

    @field_validator("display_title")
    @classmethod
    def _val_display_title(cls, value: Optional[str]) -> Optional[str]:
        return _clean_display_title(value)


class MemberPowerGrantSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    power: str
    expires_at: Optional[datetime] = None

    @field_validator("power")
    @classmethod
    def _val_power(cls, value: str) -> str:
        return _validate_catalog_power(value)

    @field_validator("expires_at")
    @classmethod
    def _val_expires_at(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _validate_future_expires_at(value, "expires_at")


class OrgMemberPowersReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preset_id: Optional[str] = None
    preset_expires_at: Optional[datetime] = None
    powers: Optional[list[MemberPowerGrantSpec]] = None

    @field_validator("preset_id")
    @classmethod
    def _val_preset_id(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if value not in POWER_PRESETS:
            raise ValueError(f"Unknown preset_id: {value!r}")
        return value

    @field_validator("preset_expires_at")
    @classmethod
    def _val_preset_expires_at(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _validate_future_expires_at(value, "preset_expires_at")

    @field_validator("powers")
    @classmethod
    def _val_unique_powers(
        cls, value: Optional[list[MemberPowerGrantSpec]]
    ) -> Optional[list[MemberPowerGrantSpec]]:
        if value is None:
            return None
        seen: set[str] = set()
        for item in value:
            if item.power in seen:
                raise ValueError(f"Duplicate power in powers: {item.power!r}")
            seen.add(item.power)
        return value

    @model_validator(mode="after")
    def _check_exclusive_mode(self) -> "OrgMemberPowersReplaceRequest":
        if (self.preset_id is None) == (self.powers is None):
            raise ValueError("Provide exactly one of 'preset_id' or 'powers'")
        if self.preset_expires_at is not None and self.preset_id is None:
            raise ValueError("'preset_expires_at' may only be set when 'preset_id' is provided")
        return self


class OrgPowerAuditEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    student_id: int
    student_name: str
    university_id: str
    power: str
    granted_by_user_id: Optional[str] = None
    granted_by_name: Optional[str] = None
    granted_at: datetime
    expires_at: Optional[datetime] = None
    revoked_by_user_id: Optional[str] = None
    revoked_by_name: Optional[str] = None
    revoked_at: Optional[datetime] = None
    revoke_reason: Optional[str] = None


class OrgPowerAuditResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: int
    entries: list[OrgPowerAuditEntry] = Field(default_factory=list)
        
