"""Add V3 Slice 1 Core Composable Scheduled Actions tables (`scheduled_actions` & `scheduled_action_events`).

Revision ID: b4c8e1f3a920
Revises: a9d4e7c2f510
Create Date: 2026-12-28

Changes:
    - Creates `scheduled_actions` for durable, human-approved operational actions with
      optimistic concurrency (`edit_rev`), canonical payload hash (`payload_sha256`),
      separate backoff/`run-now` column (`next_attempt_at`), crash-recovery state
      (`delivery_progress`), depth-1 intra-bundle chaining (`depends_on_schedule_id`,
      immutable `chain_depth`), plain indexed `linked_activity_id`/`linked_session_id`
      (no FK), and partial indexes for 1-row `FOR UPDATE SKIP LOCKED` sweeping.
    - Creates append-only `scheduled_action_events` for lifecycle auditing and poison-safe
      Personal DM outbox delivery (`dm_notify_attempts < 10`, `dm_next_attempt_at`).

Rollback note: For non-disposable databases, take a pg_dump backup prior to upgrading
and treat schema changes as forward-only. `downgrade()` refuses safely if any rows exist
in `scheduled_actions` or `scheduled_action_events`.
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from alembic import op

revision = "b4c8e1f3a920"
down_revision = "a9d4e7c2f510"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scheduled_actions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("requested_by_user_id", sa.String(), nullable=True),
        sa.Column("source_proposal_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_revision", sa.Integer(), nullable=True),
        sa.Column("approval_receipt_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("step_index", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("edit_rev", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("action_type", sa.String(length=64), nullable=False),
        sa.Column("action_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("trigger_type", sa.String(length=24), nullable=False),
        sa.Column("run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "display_timezone",
            sa.String(length=64),
            nullable=False,
            server_default="Asia/Shanghai",
        ),
        sa.Column("linked_activity_id", sa.Integer(), nullable=True),
        sa.Column("linked_session_id", sa.Integer(), nullable=True),
        sa.Column("relative_anchor", sa.String(length=24), nullable=True),
        sa.Column("offset_minutes", sa.Integer(), nullable=True),
        sa.Column("depends_on_schedule_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("delay_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chain_depth", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("expected_activity_version", sa.String(length=64), nullable=True),
        sa.Column("expected_facts_version", sa.String(length=64), nullable=True),
        sa.Column("stale_policy", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("pause_reason", sa.String(length=64), nullable=True),
        sa.Column("attempts", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.SmallInteger(), nullable=False, server_default="4"),
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("leased_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "delivery_progress",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("execution_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by_user_id", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["requested_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["approval_receipt_id"], ["ai_approval_receipts.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["depends_on_schedule_id"], ["scheduled_actions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["cancelled_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "trigger_type IN ('at_time', 'relative_to_event', 'after_schedule')",
            name="ck_sa_trigger_type",
        ),
        sa.CheckConstraint(
            "status IN ('waiting_parent', 'pending', 'running', 'paused_stale', "
            "'succeeded', 'failed', 'cancelled')",
            name="ck_sa_status",
        ),
        sa.CheckConstraint(
            "stale_policy IN ('pause_on_change', 'auto_shift_only')",
            name="ck_sa_stale_policy",
        ),
        sa.CheckConstraint("step_index >= 0", name="ck_sa_step_index"),
        sa.CheckConstraint("edit_rev >= 1", name="ck_sa_edit_rev"),
        sa.CheckConstraint("char_length(btrim(title)) >= 1", name="ck_sa_title_nonblank"),
        sa.CheckConstraint(
            "(source_proposal_id IS NULL AND source_revision IS NULL) "
            "OR (source_proposal_id IS NOT NULL AND source_revision IS NOT NULL "
            "AND source_revision >= 1)",
            name="ck_sa_source_revision_pair",
        ),
        sa.CheckConstraint(
            "payload_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_sa_payload_sha256",
        ),
        sa.CheckConstraint(
            "(lease_token IS NULL) = (leased_until IS NULL) "
            "AND (status = 'running') = (lease_token IS NOT NULL)",
            name="ck_sa_lease_pair",
        ),
        sa.CheckConstraint(
            "(status = 'waiting_parent' AND trigger_type = 'after_schedule' "
            "AND run_at IS NULL AND next_attempt_at IS NULL) "
            "OR (status != 'waiting_parent')",
            name="ck_sa_waiting_parent_run_at",
        ),
        sa.CheckConstraint(
            "status IN ('waiting_parent', 'cancelled') OR run_at IS NOT NULL",
            name="ck_sa_non_waiting_run_at",
        ),
        sa.CheckConstraint(
            "(status = 'paused_stale') = (pause_reason IS NOT NULL)",
            name="ck_sa_pause_reason_pair",
        ),
        sa.CheckConstraint(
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
        sa.CheckConstraint(
            "(relative_anchor IN ('session_start', 'session_end') AND linked_session_id IS NOT NULL) "
            "OR (relative_anchor IS NULL OR relative_anchor NOT IN ('session_start', 'session_end'))",
            name="ck_sa_relative_session_anchor",
        ),
        sa.CheckConstraint(
            "(trigger_type = 'after_schedule' AND depends_on_schedule_id IS NOT NULL "
            "AND depends_on_schedule_id != id AND chain_depth = 1 "
            "AND delay_minutes BETWEEN 0 AND 10080) "
            "OR (trigger_type != 'after_schedule' AND depends_on_schedule_id IS NULL "
            "AND chain_depth = 0 AND delay_minutes = 0)",
            name="ck_sa_after_schedule_fields",
        ),
        sa.CheckConstraint(
            "(status = 'cancelled') = (cancelled_at IS NOT NULL)",
            name="ck_sa_cancelled_at",
        ),
        sa.CheckConstraint(
            "attempts BETWEEN 0 AND max_attempts AND max_attempts BETWEEN 1 AND 10",
            name="ck_sa_attempts_bounds",
        ),
    )

    op.execute(
        "CREATE INDEX idx_sa_due ON scheduled_actions (COALESCE(next_attempt_at, run_at), id) "
        "WHERE status = 'pending'"
    )
    op.create_index(
        "idx_sa_expired_lease",
        "scheduled_actions",
        ["leased_until", "id"],
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "idx_sa_owner_org_active",
        "scheduled_actions",
        ["owner_user_id", "org_id", "run_at"],
        postgresql_where=sa.text(
            "status IN ('waiting_parent', 'pending', 'running', 'paused_stale')"
        ),
    )
    op.create_index(
        "idx_sa_linked_activity",
        "scheduled_actions",
        ["linked_activity_id", "chain_depth", "id"],
        postgresql_where=sa.text(
            "linked_activity_id IS NOT NULL "
            "AND status IN ('waiting_parent', 'pending', 'paused_stale')"
        ),
    )
    op.create_index(
        "idx_sa_parent_waiting",
        "scheduled_actions",
        ["depends_on_schedule_id", "id"],
        postgresql_where=sa.text(
            "depends_on_schedule_id IS NOT NULL AND status = 'waiting_parent'"
        ),
    )
    op.create_index(
        "idx_sa_terminal_retention",
        "scheduled_actions",
        ["updated_at", "chain_depth", "id"],
        postgresql_where=sa.text("status IN ('succeeded', 'failed', 'cancelled')"),
    )
    op.create_index(
        "uq_sa_proposal_step",
        "scheduled_actions",
        ["source_proposal_id", "source_revision", "step_index"],
        unique=True,
        postgresql_where=sa.text("source_proposal_id IS NOT NULL"),
    )

    op.create_table(
        "scheduled_action_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scheduled_action_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("recipient_user_id", sa.String(), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("actor_user_id", sa.String(), nullable=True),
        sa.Column("edit_rev", sa.SmallInteger(), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=True),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "notify_dm",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("dm_notify_attempts", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("dm_next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dm_last_error", sa.String(length=200), nullable=True),
        sa.Column("dm_notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["scheduled_action_id"], ["scheduled_actions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["recipient_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "event_type IN ('created', 'rescheduled', 'edited', 'paused_stale', "
            "'resumed', 'attempted', 'succeeded', 'failed', 'cancelled')",
            name="ck_sae_event_type",
        ),
        sa.CheckConstraint("edit_rev >= 1", name="ck_sae_edit_rev"),
        sa.CheckConstraint(
            "from_status IS NULL OR from_status IN ('waiting_parent', 'pending', 'running', "
            "'paused_stale', 'succeeded', 'failed', 'cancelled')",
            name="ck_sae_from_status",
        ),
        sa.CheckConstraint(
            "to_status IN ('waiting_parent', 'pending', 'running', 'paused_stale', "
            "'succeeded', 'failed', 'cancelled')",
            name="ck_sae_to_status",
        ),
        sa.CheckConstraint(
            "dm_notify_attempts BETWEEN 0 AND 10",
            name="ck_sae_dm_notify_attempts",
        ),
    )

    op.execute(
        "CREATE INDEX idx_sae_action_created ON scheduled_action_events "
        "(scheduled_action_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_sae_unsent_dm ON scheduled_action_events "
        "(COALESCE(dm_next_attempt_at, created_at), id) "
        "WHERE notify_dm = TRUE AND dm_notified_at IS NULL AND dm_notify_attempts < 10"
    )


def downgrade() -> None:
    bind = op.get_bind()
    action_count = bind.execute(sa.text("SELECT COUNT(*) FROM scheduled_actions")).scalar_one()
    event_count = bind.execute(sa.text("SELECT COUNT(*) FROM scheduled_action_events")).scalar_one()
    if action_count > 0 or event_count > 0:
        raise RuntimeError(
            "Refusing destructive downgrade of b4c8e1f3a920 while scheduled_actions "
            f"({action_count}) or scheduled_action_events ({event_count}) contain rows. "
            "Restore from a pg_dump backup instead."
        )

    op.drop_table("scheduled_action_events")
    op.drop_table("scheduled_actions")
