"""SQLModel database models for Core-owned messaging groups and invite ledgers.

Decoupled from Campusly activities and organizations: messaging groups are purely
user-created chats. Direct messages are stateless in Core (owned by Messaging Engine).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
import uuid

import sqlalchemy as sa
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlmodel import Field, SQLModel


class MessagingGroup(SQLModel, table=True):
    """Core metadata & two-phase provisioning state for user-created messaging groups."""

    __tablename__ = "messaging_groups"  # type: ignore
    __table_args__ = (
        UniqueConstraint("creator_user_id", "client_key", name="uq_messaging_groups_creator_client_key"),
        UniqueConstraint("engine_client_key", name="uq_messaging_groups_engine_client_key"),
        UniqueConstraint("conversation_id", name="uq_messaging_groups_conversation_id"),
        CheckConstraint(
            "status IN ('provisioning', 'active', 'deleting', 'deleted')",
            name="ck_mg_status",
        ),
        CheckConstraint(
            "(status = 'provisioning' AND conversation_id IS NULL) "
            "OR (status IN ('active', 'deleting') AND conversation_id IS NOT NULL) "
            "OR (status = 'deleted')",
            name="ck_mg_conv_id_status",
        ),
        CheckConstraint(
            "(status = 'deleted') = (deleted_at IS NOT NULL)",
            name="ck_mg_deleted_at",
        ),
        CheckConstraint("char_length(btrim(name)) >= 1", name="ck_mg_name_nonblank"),
        CheckConstraint("client_key ~ '^[A-Za-z0-9._-]{1,64}$'", name="ck_mg_client_key_format"),
        CheckConstraint(
            "engine_client_key ~ '^[A-Za-z0-9._-]{1,128}$'",
            name="ck_mg_engine_client_key_format",
        ),
        CheckConstraint(
            "NOT assistant_enabled OR (org_id IS NOT NULL AND agent_sub IS NOT NULL)",
            name="ck_mg_assistant_org",
        ),
        CheckConstraint(
            "assistant_initial_mode IN ('auto', 'mention_only', 'off')",
            name="ck_mg_assistant_initial_mode",
        ),
        CheckConstraint(
            "assistant_last_mode IS NULL OR assistant_last_mode IN ('auto', 'mention_only', 'off')",
            name="ck_mg_assistant_last_mode",
        ),
        CheckConstraint(
            "assistant_joined_seq >= 0",
            name="ck_mg_assistant_joined_seq",
        ),
        CheckConstraint(
            "agent_sub IS NULL OR agent_sub ~ '^[A-Za-z0-9._-]{1,128}$'",
            name="ck_mg_agent_sub_format",
        ),
        Index(
            "idx_mg_creator_provisioning",
            "creator_user_id",
            "created_at",
            postgresql_where=sa.text("status = 'provisioning'"),
        ),
        Index(
            "idx_mg_org_id",
            "org_id",
            postgresql_where=sa.text("org_id IS NOT NULL"),
        ),
        Index(
            "idx_mg_agent_sub",
            "agent_sub",
            postgresql_where=sa.text("agent_sub IS NOT NULL"),
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        sa_column=Column(PGUUID(as_uuid=True), primary_key=True, nullable=False),
    )
    conversation_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(PGUUID(as_uuid=True), nullable=True),
    )
    creator_user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    client_key: str = Field(
        sa_column=Column(String(64), nullable=False),
    )
    engine_client_key: str = Field(
        sa_column=Column(String(128), nullable=False),
    )
    name: str = Field(
        sa_column=Column(String(100), nullable=False),
    )
    description: str = Field(
        default="",
        sa_column=Column(String(500), nullable=False, server_default=""),
    )
    provision_body: dict[str, Any] = Field(
        sa_column=Column(JSONB, nullable=False),
    )
    status: str = Field(
        default="provisioning",
        sa_column=Column(String(16), nullable=False, server_default="provisioning"),
    )
    deleting_by_user_id: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    org_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    assistant_enabled: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=sa.text("false")),
    )
    agent_sub: Optional[str] = Field(
        default=None,
        sa_column=Column(String(128), nullable=True),
    )
    assistant_initial_mode: str = Field(
        default="auto",
        sa_column=Column(String(16), nullable=False, server_default="auto"),
    )
    assistant_last_mode: Optional[str] = Field(
        default=None,
        sa_column=Column(String(16), nullable=True),
    )
    assistant_joined_seq: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default=sa.text("0")),
    )
    assistant_synced_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    deleted_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


class MessagingGroupInvite(SQLModel, table=True):
    """Revocable short invite codes with atomic leased capacity accounting."""

    __tablename__ = "messaging_group_invites"  # type: ignore
    __table_args__ = (
        UniqueConstraint("code", name="uq_mgi_code"),
        CheckConstraint("max_uses IS NULL OR max_uses >= 1", name="ck_mgi_max_uses_positive"),
        CheckConstraint("consumed_count >= 0", name="ck_mgi_consumed_nonnegative"),
        CheckConstraint("reserved_count >= 0", name="ck_mgi_reserved_nonnegative"),
        CheckConstraint(
            "max_uses IS NULL OR consumed_count + reserved_count <= max_uses",
            name="ck_mgi_usage_within_max",
        ),
        CheckConstraint(
            "code ~ '^[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{12}$'",
            name="ck_mgi_code_format",
        ),
        Index(
            "idx_mgi_group_id",
            "group_id",
        ),
        Index(
            "uq_mgi_one_active_per_group",
            "group_id",
            unique=True,
            postgresql_where=sa.text("revoked_at IS NULL"),
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        sa_column=Column(PGUUID(as_uuid=True), primary_key=True, nullable=False),
    )
    group_id: uuid.UUID = Field(
        sa_column=Column(
            PGUUID(as_uuid=True),
            ForeignKey("messaging_groups.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    code: str = Field(
        sa_column=Column(String(16), nullable=False),
    )
    created_by_user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    max_uses: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, nullable=True),
    )
    consumed_count: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    reserved_count: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    revoked_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )


class MessagingGroupInviteRedemption(SQLModel, table=True):
    """Per-(invite, user) leased reservation and redemption state."""

    __tablename__ = "messaging_group_invite_redemptions"  # type: ignore
    __table_args__ = (
        CheckConstraint("state IN ('reserved', 'redeemed')", name="ck_mgir_state"),
        CheckConstraint("redemption_count >= 0", name="ck_mgir_redemption_count_nonnegative"),
        CheckConstraint(
            "(state = 'reserved' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL) "
            "OR (state = 'redeemed' AND lease_token IS NULL AND lease_expires_at IS NULL "
            "AND redemption_count >= 1 AND redeemed_at IS NOT NULL)",
            name="ck_mgir_lease_state",
        ),
        Index(
            "idx_mgir_reserved_expiry",
            "invite_id",
            "lease_expires_at",
            postgresql_where=sa.text("state = 'reserved'"),
        ),
    )

    invite_id: uuid.UUID = Field(
        sa_column=Column(
            PGUUID(as_uuid=True),
            ForeignKey("messaging_group_invites.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
    )
    user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
    )
    state: str = Field(
        sa_column=Column(String(16), nullable=False),
    )
    redemption_count: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    lease_token: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(PGUUID(as_uuid=True), nullable=True),
    )
    lease_expires_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    redeemed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


class MessagingGroupActivity(SQLModel, table=True):
    """Links an organization-backed messaging group to covered Campusly activities."""

    __tablename__ = "messaging_group_activities"  # type: ignore
    __table_args__ = (
        Index("idx_mga_activity_id", "activity_id"),
    )

    group_id: uuid.UUID = Field(
        sa_column=Column(
            PGUUID(as_uuid=True),
            ForeignKey("messaging_groups.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
    )
    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
    )
    linked_by_user_id: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )


class AILeaderNotification(SQLModel, table=True):
    """Per-group idempotency ledger for AI Engine -> Core leader escalation/conflict notifications."""

    __tablename__ = "ai_leader_notifications"  # type: ignore
    __table_args__ = (
        CheckConstraint("kind IN ('escalation', 'conflict')", name="ck_aln_kind"),
    )

    group_id: uuid.UUID = Field(
        sa_column=Column(
            PGUUID(as_uuid=True),
            ForeignKey("messaging_groups.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
    )
    idempotency_key: str = Field(
        sa_column=Column(String(128), primary_key=True, nullable=False),
    )
    kind: str = Field(
        sa_column=Column(String(32), nullable=False),
    )
    message_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), nullable=False),
    )
    summary: str = Field(
        sa_column=Column(String(500), nullable=False),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )


class AIPersonalDm(SQLModel, table=True):
    """Per-organizer private 1:1 Personal Assistant DM mapping (`human:<user_id> <-> agent:pa-<user_id>`)."""

    __tablename__ = "ai_personal_dms"  # type: ignore
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_apd_user_id"),
        UniqueConstraint("conversation_id", name="uq_apd_conversation_id"),
        UniqueConstraint("agent_sub", name="uq_apd_agent_sub"),
        CheckConstraint("status IN ('active', 'disabled')", name="ck_apd_status"),
        CheckConstraint(
            "agent_sub ~ '^pa-[A-Za-z0-9._-]{1,124}$'",
            name="ck_apd_agent_sub_format",
        ),
        CheckConstraint(
            "agent_sub = ('pa-' || user_id)",
            name="ck_apd_agent_sub_matches_user",
        ),
        CheckConstraint("agent_joined_seq >= 0", name="ck_apd_agent_joined_seq"),
        Index(
            "idx_apd_unsynced",
            "updated_at",
            postgresql_where=sa.text("status = 'active' AND ai_synced_at IS NULL"),
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        sa_column=Column(PGUUID(as_uuid=True), primary_key=True, nullable=False),
    )
    user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    conversation_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), nullable=False),
    )
    agent_sub: str = Field(
        sa_column=Column(String(128), nullable=False),
    )
    status: str = Field(
        default="active",
        sa_column=Column(String(16), nullable=False, server_default="active"),
    )
    agent_joined_seq: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default=sa.text("0")),
    )
    ai_synced_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )


class AIApprovalReceipt(SQLModel, table=True):
    """Authoritative Core C7/C10 approval & execution receipt for V2 Personal Assistant proposals."""

    __tablename__ = "ai_approval_receipts"  # type: ignore
    __table_args__ = (
        UniqueConstraint("proposal_id", "revision", "user_id", name="uq_aar_proposal_revision_user"),
        UniqueConstraint("idempotency_key", name="uq_aar_idempotency_key"),
        CheckConstraint("revision >= 1", name="ck_aar_revision_positive"),
        CheckConstraint("decision IN ('approve', 'cancel')", name="ck_aar_decision"),
        CheckConstraint(
            "variant IS NULL OR variant IN ('draft', 'publish', 'execute')",
            name="ck_aar_variant",
        ),
        CheckConstraint(
            "(decision = 'approve' AND variant IS NOT NULL) "
            "OR (decision = 'cancel' AND variant IS NULL)",
            name="ck_aar_decision_variant_pair",
        ),
        CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_aar_content_hash_hex",
        ),
        CheckConstraint(
            "execution_status IN ('succeeded', 'failed', 'cancelled')",
            name="ck_aar_execution_status",
        ),
        Index("idx_aar_proposal_revision", "proposal_id", "revision"),
        Index(
            "idx_aar_unsynced",
            "decided_at",
            "id",
            postgresql_where=sa.text("ai_synced_at IS NULL"),
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        sa_column=Column(PGUUID(as_uuid=True), primary_key=True, nullable=False),
    )
    proposal_id: uuid.UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), nullable=False),
    )
    revision: int = Field(
        sa_column=Column(Integer, nullable=False),
    )
    user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    org_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    decision: str = Field(
        sa_column=Column(String(16), nullable=False),
    )
    variant: Optional[str] = Field(
        default=None,
        sa_column=Column(String(16), nullable=True),
    )
    content_hash: str = Field(
        sa_column=Column(String(64), nullable=False),
    )
    idempotency_key: str = Field(
        sa_column=Column(String(160), nullable=False),
    )
    execution_status: str = Field(
        sa_column=Column(String(16), nullable=False),
    )
    execution_result: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    error_code: Optional[str] = Field(
        default=None,
        sa_column=Column(String(64), nullable=True),
    )
    error_message: Optional[str] = Field(
        default=None,
        sa_column=Column(String(500), nullable=True),
    )
    ai_synced_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    decided_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
