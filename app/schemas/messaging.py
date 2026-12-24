"""Pydantic request/response schemas for the Core Messaging & Assistant Adapter endpoints."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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
    kind: Literal["human", "agent"] = "human"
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


class LinkedActivitySummary(BaseModel):
    """Summary of an activity linked to a messaging group."""

    id: int
    org_id: int
    title: str
    status: str
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    registration_close: Optional[datetime] = None
    venue: Optional[str] = None
    registration_mode: str = "individual"


class EligibleActivityItem(BaseModel):
    """Activity the caller is permitted to link to a group / enable assistant for."""

    id: int
    org_id: int
    org_name: str
    title: str
    description: Optional[str] = None
    status: str
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    registration_close: Optional[datetime] = None
    venue: Optional[str] = None
    registration_mode: str = "individual"


class EligibleActivitiesResponse(BaseModel):
    activities: list[EligibleActivityItem] = Field(default_factory=list)


class CreateGroupRequest(BaseModel):
    name: str
    description: Optional[str] = ""
    client_key: Optional[str] = None
    org_id: Optional[int] = Field(default=None, ge=1)
    activity_ids: list[int] = Field(default_factory=list, max_length=20)
    enable_assistant: bool = False
    assistant_mode: Literal["auto", "mention_only", "off"] = "auto"


class CreateGroupResponse(BaseModel):
    conversation_id: str
    name: str
    description: str
    created_at: datetime
    active_invite: Optional[GroupInviteSummary] = None
    org_id: Optional[int] = None
    assistant_enabled: bool = False
    agent_sub: Optional[str] = None
    assistant_synced: bool = False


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
    org_id: Optional[int] = None
    org_name: Optional[str] = None
    assistant_enabled: bool = False
    agent_sub: Optional[str] = None
    linked_activities: list[LinkedActivitySummary] = Field(default_factory=list)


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


# ------------------------------------------------------------------
# Group Assistant Enablement, Linked Activities, Viewer Statuses
# ------------------------------------------------------------------

AssistantMode = Literal["auto", "mention_only", "off"]


class EnableAssistantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: Optional[int] = Field(default=None, ge=1)
    activity_ids: list[int] = Field(default_factory=list, max_length=20)
    mode: AssistantMode = "auto"


class EnableAssistantResponse(BaseModel):
    conversation_id: str
    group_id: str
    org_id: int
    assistant_enabled: bool
    agent_sub: str
    assistant_synced: bool
    linked_activities: list[LinkedActivitySummary] = Field(default_factory=list)


class LinkActivityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    activity_id: int = Field(..., ge=1)


class LinkedActivitiesResponse(BaseModel):
    conversation_id: str
    org_id: Optional[int] = None
    linked_activities: list[LinkedActivitySummary] = Field(default_factory=list)


class ActivityGroupItem(BaseModel):
    conversation_id: str
    name: str
    description: str
    member_count: int
    assistant_enabled: bool


class ActivityGroupsResponse(BaseModel):
    activity_id: int
    activity_title: str
    groups: list[ActivityGroupItem] = Field(default_factory=list)


PersonalStatusKind = Literal[
    "registered",
    "waitlist",
    "checked-in",
    "check-in-open",
    "not-registered",
]


class ViewerActivityStatusItem(BaseModel):
    activity_id: int
    title: str
    kind: PersonalStatusKind
    label: str
    detail: str


class ViewerStatusesResponse(BaseModel):
    conversation_id: str
    statuses: list[ViewerActivityStatusItem] = Field(default_factory=list)


# ------------------------------------------------------------------
# Strict M2 Leader Panel & Settings Proxy Request Models
# ------------------------------------------------------------------


class ProxyUpdateSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Optional[AssistantMode] = None
    paused_until: Optional[datetime] = None

    @model_validator(mode="after")
    def _validate_patch(self) -> "ProxyUpdateSettingsRequest":
        if not (self.model_fields_set & {"mode", "paused_until"}):
            raise ValueError("at least one of 'mode' or 'paused_until' must be provided")
        if "mode" in self.model_fields_set and self.mode is None:
            raise ValueError("'mode' cannot be null")
        if self.paused_until is not None and self.paused_until.tzinfo is None:
            raise ValueError("'paused_until' must include a timezone offset")
        return self


class ProxyCreateKnowledgeRequest(BaseModel):
    """Forwards manual knowledge creation; Core binds `actor_id` in JWT (no author spoofing)."""

    model_config = ConfigDict(extra="forbid")

    topic: str = Field(..., min_length=1, max_length=120)
    statement: str = Field(..., min_length=1, max_length=1000)
    status: Literal["answer", "pending"] = "answer"
    activity_id: Optional[int] = Field(default=None, ge=1)


class ProxyUpdateKnowledgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: Optional[str] = Field(default=None, max_length=120)
    statement: Optional[str] = Field(default=None, max_length=1000)
    status: Optional[Literal["answer", "pending"]] = None
    activity_id: Optional[int] = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _validate_patch(self) -> "ProxyUpdateKnowledgeRequest":
        if not (self.model_fields_set & {"topic", "statement", "status", "activity_id"}):
            raise ValueError("at least one of topic, statement, status, or activity_id is required")
        if "topic" in self.model_fields_set and (self.topic is None or not self.topic.strip()):
            raise ValueError("'topic' must be a non-empty string")
        if "statement" in self.model_fields_set and (
            self.statement is None or not self.statement.strip()
        ):
            raise ValueError("'statement' must be a non-empty string")
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("'status' cannot be null")
        return self


class ProxyChooseItemResolution(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["choose_item"]
    winning_item_id: int = Field(..., ge=1)


class ProxyConfirmCoreResolution(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["confirm_core"]


ProxyResolveConflictRequest = Annotated[
    ProxyChooseItemResolution | ProxyConfirmCoreResolution,
    Field(discriminator="action"),
]


# ------------------------------------------------------------------
# M4 Leader DM Draft Reply & Led-Group Discovery Schemas
# ------------------------------------------------------------------


class LedGroupItem(BaseModel):
    group_id: str
    conversation_id: str
    name: str
    org_id: int
    org_name: str
    activity_ids: list[int] = Field(default_factory=list)


class LedGroupsResponse(BaseModel):
    groups: list[LedGroupItem] = Field(default_factory=list)


class DraftRecentMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sender_role: Literal["student", "leader"]
    text: str = Field(..., min_length=1, max_length=1000)

    @field_validator("text")
    @classmethod
    def _strip_nonblank_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("text must not be blank")
        return stripped


class DraftReplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_text: str = Field(..., min_length=1, max_length=2000)
    recent_messages: list[DraftRecentMessageRequest] = Field(
        default_factory=list,
        max_length=10,
    )
    activity_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("message_text")
    @classmethod
    def _strip_nonblank_message_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("message_text must not be blank")
        return stripped


class DraftReplySourceItem(BaseModel):
    kind: Literal["activity", "knowledge"]
    label: str
    activity_id: Optional[int] = None
    group_id: Optional[str] = None


DraftReplyOutcome = Literal[
    "answer",
    "undecided",
    "confirming",
    "public-only",
    "ambiguous",
    "unanswered",
    "decline",
]


class DraftReplyResponse(BaseModel):
    outcome: DraftReplyOutcome
    draft_text: Optional[str] = None
    note: Optional[str] = None
    source_label: str
    sources: list[DraftReplySourceItem] = Field(default_factory=list)
    topic: str
    activity_id: Optional[int] = None
    can_save_to_knowledge: bool
    save_targets: list[LedGroupItem] = Field(default_factory=list)


class TranscribeResponse(BaseModel):
    transcript: str
