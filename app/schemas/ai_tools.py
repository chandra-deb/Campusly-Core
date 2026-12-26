"""Strict Pydantic schemas (`extra="forbid"`) for internal `/ai-tools/v1/*` contract.

Must match `campusly-ai-engine/docs/contracts/core-ai-tools.md` and
`campusly-ai-engine/src/campusly_ai/core/models.py` 1:1.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class LeaderOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sub: str
    name: str


class GroupContextOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str
    org_id: str
    conversation_id: UUID
    leaders: list[LeaderOut] = Field(default_factory=list)
    activity_ids: list[int] = Field(default_factory=list)


class AgentCredentialOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str
    expires_at: datetime


class ActivitySessionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    starts_at: datetime
    ends_at: Optional[datetime] = None
    venue: Optional[str] = None


class PublicRelatedRoleOut(BaseModel):
    """Publicly allowlisted role summary for `/ai-tools/v1/activities/{id}/public`."""

    model_config = ConfigDict(extra="forbid")

    id: int
    role_label: str
    status: str
    entry_mode: str
    registration_mode: str
    max_participants: Optional[int] = None
    max_teams: Optional[int] = None
    current_participants: int = 0
    confirmed_team_count: int = 0
    has_waitlist: bool = False
    requires_approval: bool = False
    registration_open: Optional[datetime] = None
    registration_close: Optional[datetime] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    eligible_session_ids: list[int] = Field(default_factory=list)


class PublicActivityOut(BaseModel):
    """Strict C5 public activity allowlist (zero private/internal fields)."""

    model_config = ConfigDict(extra="forbid")

    id: int
    org_id: str
    title: str
    description: Optional[str] = None
    category: Optional[str] = None
    status: str
    parent_activity_id: Optional[int] = None
    role_label: Optional[str] = None
    related_roles: list[PublicRelatedRoleOut] = Field(default_factory=list)
    sessions: list[ActivitySessionOut] = Field(default_factory=list)
    registration_open: Optional[datetime] = None
    registration_close: Optional[datetime] = None
    max_participants: Optional[int] = None
    remaining_spots: Optional[int] = None
    has_waitlist: bool = False
    waitlist_length: Optional[int] = None
    registration_mode: str = "individual"
    team_size_min: Optional[int] = None
    team_size_max: Optional[int] = None
    stamp_rules: list[str] = Field(default_factory=list)


class ActivityRefOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    org_id: str
    title: str


class ActivitySearchOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    activities: list[ActivityRefOut] = Field(default_factory=list)


class UserNamesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subs: list[Annotated[str, Field(max_length=128)]] = Field(default_factory=list, max_length=100)


class UserNamesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    names: dict[str, str] = Field(default_factory=dict)


class NotifyLeadersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["escalation", "conflict"]
    message_id: UUID
    summary: str = Field(..., min_length=1, max_length=500)
    idempotency_key: str = Field(..., min_length=1, max_length=128)
