"""Pydantic request/response schemas for the Core Messaging Adapter endpoints."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class MessagingPrincipal(BaseModel):
    kind: Literal["human"] = "human"
    sub: str


class MessagingTokenResponse(BaseModel):
    token: str
    token_type: Literal["messaging+jwt"] = "messaging+jwt"
    expires_in: int
    expires_at: datetime
    app_id: str
    issuer: str
    principal: MessagingPrincipal
    http_base_url: str
    ws_url: str


class PrincipalProfile(BaseModel):
    id: str
    display_name: str
    avatar_url: Optional[str] = None
    kind: Literal["human"] = "human"
    org: Optional[str] = None


class CreateDmRequest(BaseModel):
    peer_user_id: str = Field(..., min_length=1, max_length=128)


class CreateDmResponse(BaseModel):
    conversation_id: str
    kind: Literal["direct"] = "direct"
    peer: PrincipalProfile


class GroupInviteSummary(BaseModel):
    code: str
    max_uses: Optional[int] = None
    use_count: int
    created_at: datetime


class CreateGroupRequest(BaseModel):
    name: str
    description: Optional[str] = ""
    client_key: Optional[str] = None


class CreateGroupResponse(BaseModel):
    conversation_id: str
    name: str
    description: str
    created_at: datetime
    active_invite: Optional[GroupInviteSummary] = None


class ResolveGroupsRequest(BaseModel):
    conversation_ids: list[str] = Field(default_factory=list, max_length=100)


class ResolvedGroupItem(BaseModel):
    conversation_id: str
    name: str
    description: str
    created_at: datetime


class ResolveGroupsResponse(BaseModel):
    groups: list[ResolvedGroupItem]


class GroupDetailResponse(BaseModel):
    conversation_id: str
    name: str
    description: str
    created_at: datetime
    caller_role: Literal["member", "manager"]
    member_count: int
    active_invite: Optional[GroupInviteSummary] = None


class SetMemberRoleRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=128)
    role: Literal["member", "manager"]


class CreateInviteRequest(BaseModel):
    max_uses: Optional[int] = Field(default=None, ge=1, le=1_000_000)


class InvitePreviewResponse(BaseModel):
    code: str
    conversation_id: Optional[str] = None
    group_name: str
    description: str
    member_count: int
    manager_names: list[str]
    already_member: bool


class RedeemInviteResponse(BaseModel):
    conversation_id: str
    name: str
    description: str
    already_member: bool


class ResolvePrincipalsRequest(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=100)


class PrincipalsResponse(BaseModel):
    principals: list[PrincipalProfile]
