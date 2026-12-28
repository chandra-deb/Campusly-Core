"""SQLModel database models for Core-owned V3 Slice 1 Composable Scheduled Actions.

Conforms strictly to `campusly-ai-engine/docs/contracts/core-scheduler-v3.md` §1.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
import uuid

import sqlalchemy as sa
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlmodel import Field, SQLModel


class ScheduledAction(SQLModel, table=True):
    """Durable, human-approved operational action scheduled for future execution by Core."""

    __tablename__ = "scheduled_actions"  # type: ignore
    __table_args__ = (
        CheckConstraint(
            "trigger_type IN ('at_time', 'relative_to_event', 'after_schedule')",
            name="ck_sa_trigger_type",
        ),
        CheckConstraint(
            "status IN ('waiting_parent', 'pending', 'running', 'paused_stale', "
            "'succeeded', 'failed', 'cancelled')",
            name="ck_sa_status",
        ),
        CheckConstraint(
            "stale_policy IN ('pause_on_change', 'auto_shift_only')",
            name="ck_sa_stale_policy",
        ),
        CheckConstraint("step_index >= 0", name="ck_sa_step_index"),
        CheckConstraint("edit_rev >= 1", name="ck_sa_edit_rev"),
        CheckConstraint("char_length(btrim(title)) >= 1", name="ck_sa_title_nonblank"),
        CheckConstraint(
            "(source_proposal_id IS NULL AND source_revision IS NULL) "
            "OR (source_proposal_id IS NOT NULL AND source_revision IS NOT NULL "
            "AND source_revision >= 1)",
            name="ck_sa_source_revision_pair",
        ),
        CheckConstraint(
            "payload_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_sa_payload_sha256",
        ),
        CheckConstraint(
            "(lease_token IS NULL) = (leased_until IS NULL) "
            "AND (status = 'running') = (lease_token IS NOT NULL)",
            name="ck_sa_lease_pair",
        ),
        CheckConstraint(
            "(status = 'waiting_parent' AND trigger_type = 'after_schedule' "
            "AND run_at IS NULL AND next_attempt_at IS NULL) "
            "OR (status != 'waiting_parent')",
            name="ck_sa_waiting_parent_run_at",
        ),
        CheckConstraint(
            "status IN ('waiting_parent', 'cancelled') OR run_at IS NOT NULL",
            name="ck_sa_non_waiting_run_at",
        ),
        CheckConstraint(
            "(status = 'paused_stale') = (pause_reason IS NOT NULL)",
            name="ck_sa_pause_reason_pair",
        ),
        CheckConstraint(
            "(trigger_type = 'relative_to_event' AND linked_activity_id IS NOT NULL "
            "AND relative_anchor IS NOT NULL "
            "AND relative_anchor IN ('activity_start', 'activity_end', 'session_start', "
            "'session_end', 'registration_open', 'registration_close') "
            "AND offset_minutes IS NOT NULL "
            "AND offset_minutes BETWEEN -43200 AND 43200) "
            "OR (trigger_type != 'relative_to_event' AND relative_anchor IS NULL "
            "AND offset_minutes IS NULL)",
            name="ck_sa_relative_fields",
        ),
        CheckConstraint(
            "(relative_anchor IN ('session_start', 'session_end') AND linked_session_id IS NOT NULL) "
            "OR (relative_anchor IS NULL OR relative_anchor NOT IN ('session_start', 'session_end'))",
            name="ck_sa_relative_session_anchor",
        ),
        CheckConstraint(
            "(trigger_type = 'after_schedule' AND depends_on_schedule_id IS NOT NULL "
            "AND depends_on_schedule_id != id AND chain_depth = 1 "
            "AND delay_minutes BETWEEN 0 AND 10080) "
            "OR (trigger_type != 'after_schedule' AND depends_on_schedule_id IS NULL "
            "AND chain_depth = 0 AND delay_minutes = 0)",
            name="ck_sa_after_schedule_fields",
        ),
        CheckConstraint(
            "(status = 'cancelled') = (cancelled_at IS NOT NULL)",
            name="ck_sa_cancelled_at",
        ),
        CheckConstraint(
            "attempts BETWEEN 0 AND max_attempts AND max_attempts BETWEEN 1 AND 10",
            name="ck_sa_attempts_bounds",
        ),
        Index(
            "idx_sa_due",
            sa.text("COALESCE(next_attempt_at, run_at)"),
            "id",
            postgresql_where=sa.text("status = 'pending'"),
        ),
        Index(
            "idx_sa_expired_lease",
            "leased_until",
            "id",
            postgresql_where=sa.text("status = 'running'"),
        ),
        Index(
            "idx_sa_owner_org_active",
            "owner_user_id",
            "org_id",
            "run_at",
            postgresql_where=sa.text(
                "status IN ('waiting_parent', 'pending', 'running', 'paused_stale')"
            ),
        ),
        Index(
            "idx_sa_linked_activity",
            "linked_activity_id",
            "chain_depth",
            "id",
            postgresql_where=sa.text(
                "linked_activity_id IS NOT NULL "
                "AND status IN ('waiting_parent', 'pending', 'paused_stale')"
            ),
        ),
        Index(
            "idx_sa_parent_waiting",
            "depends_on_schedule_id",
            "id",
            postgresql_where=sa.text(
                "depends_on_schedule_id IS NOT NULL AND status = 'waiting_parent'"
            ),
        ),
        Index(
            "idx_sa_terminal_retention",
            "updated_at",
            "chain_depth",
            "id",
            postgresql_where=sa.text("status IN ('succeeded', 'failed', 'cancelled')"),
        ),
        Index(
            "uq_sa_proposal_step",
            "source_proposal_id",
            "source_revision",
            "step_index",
            unique=True,
            postgresql_where=sa.text("source_proposal_id IS NOT NULL"),
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        sa_column=Column(PGUUID(as_uuid=True), primary_key=True, nullable=False),
    )
    org_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    owner_user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    requested_by_user_id: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    source_proposal_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(PGUUID(as_uuid=True), nullable=True),
    )
    source_revision: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, nullable=True),
    )
    approval_receipt_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            PGUUID(as_uuid=True),
            ForeignKey("ai_approval_receipts.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    batch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(PGUUID(as_uuid=True), nullable=True),
    )
    step_index: int = Field(
        default=0,
        sa_column=Column(SmallInteger, nullable=False, server_default="0"),
    )
    edit_rev: int = Field(
        default=1,
        sa_column=Column(SmallInteger, nullable=False, server_default="1"),
    )
    action_type: str = Field(
        sa_column=Column(String(64), nullable=False),
    )
    action_payload: dict[str, Any] = Field(
        sa_column=Column(JSONB, nullable=False),
    )
    payload_sha256: str = Field(
        sa_column=Column(String(64), nullable=False),
    )
    title: str = Field(
        sa_column=Column(String(160), nullable=False),
    )
    trigger_type: str = Field(
        sa_column=Column(String(24), nullable=False),
    )
    run_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    next_attempt_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    display_timezone: str = Field(
        default="Asia/Shanghai",
        sa_column=Column(String(64), nullable=False, server_default="Asia/Shanghai"),
    )
    # Plain indexed columns (NO FK) across ALL trigger types so activity/session edits and
    # session deletions reconcile cleanly without FK traps.
    linked_activity_id: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, nullable=True),
    )
    linked_session_id: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, nullable=True),
    )
    relative_anchor: Optional[str] = Field(
        default=None,
        sa_column=Column(String(24), nullable=True),
    )
    offset_minutes: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, nullable=True),
    )
    depends_on_schedule_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            PGUUID(as_uuid=True),
            ForeignKey("scheduled_actions.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    delay_minutes: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    chain_depth: int = Field(
        default=0,
        sa_column=Column(SmallInteger, nullable=False, server_default="0"),
    )
    expected_activity_version: Optional[str] = Field(
        default=None,
        sa_column=Column(String(64), nullable=True),
    )
    expected_facts_version: Optional[str] = Field(
        default=None,
        sa_column=Column(String(64), nullable=True),
    )
    stale_policy: str = Field(
        default="pause_on_change",
        sa_column=Column(String(24), nullable=False),
    )
    status: str = Field(
        sa_column=Column(String(24), nullable=False),
    )
    pause_reason: Optional[str] = Field(
        default=None,
        sa_column=Column(String(64), nullable=True),
    )
    attempts: int = Field(
        default=0,
        sa_column=Column(SmallInteger, nullable=False, server_default="0"),
    )
    max_attempts: int = Field(
        default=4,
        sa_column=Column(SmallInteger, nullable=False, server_default="4"),
    )
    lease_token: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(PGUUID(as_uuid=True), nullable=True),
    )
    leased_until: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    delivery_progress: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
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
    executed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    cancelled_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    cancelled_by_user_id: Optional[str] = Field(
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
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )


class ScheduledActionEvent(SQLModel, table=True):
    """Append-only lifecycle audit log and poison-safe Personal DM notification outbox."""

    __tablename__ = "scheduled_action_events"  # type: ignore
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('created', 'rescheduled', 'edited', 'paused_stale', "
            "'resumed', 'attempted', 'succeeded', 'failed', 'cancelled')",
            name="ck_sae_event_type",
        ),
        CheckConstraint("edit_rev >= 1", name="ck_sae_edit_rev"),
        CheckConstraint(
            "from_status IS NULL OR from_status IN ('waiting_parent', 'pending', 'running', "
            "'paused_stale', 'succeeded', 'failed', 'cancelled')",
            name="ck_sae_from_status",
        ),
        CheckConstraint(
            "to_status IN ('waiting_parent', 'pending', 'running', 'paused_stale', "
            "'succeeded', 'failed', 'cancelled')",
            name="ck_sae_to_status",
        ),
        CheckConstraint(
            "dm_notify_attempts BETWEEN 0 AND 10",
            name="ck_sae_dm_notify_attempts",
        ),
        Index(
            "idx_sae_action_created",
            "scheduled_action_id",
            sa.text("created_at DESC"),
        ),
        Index(
            "idx_sae_unsent_dm",
            sa.text("COALESCE(dm_next_attempt_at, created_at)"),
            "id",
            postgresql_where=sa.text(
                "notify_dm = TRUE AND dm_notified_at IS NULL AND dm_notify_attempts < 10"
            ),
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        sa_column=Column(PGUUID(as_uuid=True), primary_key=True, nullable=False),
    )
    scheduled_action_id: uuid.UUID = Field(
        sa_column=Column(
            PGUUID(as_uuid=True),
            ForeignKey("scheduled_actions.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    recipient_user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    event_type: str = Field(
        sa_column=Column(String(32), nullable=False),
    )
    actor_user_id: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    edit_rev: int = Field(
        sa_column=Column(SmallInteger, nullable=False),
    )
    from_status: Optional[str] = Field(
        default=None,
        sa_column=Column(String(24), nullable=True),
    )
    to_status: str = Field(
        sa_column=Column(String(24), nullable=False),
    )
    detail: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    notify_dm: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=sa.text("false")),
    )
    dm_notify_attempts: int = Field(
        default=0,
        sa_column=Column(SmallInteger, nullable=False, server_default="0"),
    )
    dm_next_attempt_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    dm_last_error: Optional[str] = Field(
        default=None,
        sa_column=Column(String(200), nullable=True),
    )
    dm_notified_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
