"""Add V2 Personal Assistant tables: ai_personal_dms and ai_approval_receipts.

Revision ID: f3a9c2e4b718
Revises: d4f8a1c3e209
Create Date: 2026-12-23

Adds:
    - `ai_personal_dms`: per-organizer private 1:1 DM binding (`user_id` <-> canonical
      Messaging `direct` `conversation_id` <-> `agent_sub = pa-<user_id>`) + AI sync state.
    - `ai_approval_receipts`: authoritative Core C7/C10 approval & execution receipt
      with `UNIQUE (proposal_id, revision, user_id)` and unique `idempotency_key`.

Rollback note: For non-disposable databases, take a pg_dump backup prior to upgrading
and treat schema changes as forward-only. `downgrade()` refuses safely if any rows exist
in `ai_personal_dms` or `ai_approval_receipts` rather than silently destroying data.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f3a9c2e4b718"
down_revision = "d4f8a1c3e209"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_personal_dms",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("agent_sub", sa.String(length=128), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default="active",
        ),
        sa.Column(
            "agent_joined_seq",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("ai_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("user_id", name="uq_apd_user_id"),
        sa.UniqueConstraint("conversation_id", name="uq_apd_conversation_id"),
        sa.UniqueConstraint("agent_sub", name="uq_apd_agent_sub"),
        sa.CheckConstraint("status IN ('active', 'disabled')", name="ck_apd_status"),
        sa.CheckConstraint(
            "agent_sub ~ '^pa-[A-Za-z0-9._-]{1,124}$'",
            name="ck_apd_agent_sub_format",
        ),
        sa.CheckConstraint(
            "agent_sub = ('pa-' || user_id)",
            name="ck_apd_agent_sub_matches_user",
        ),
        sa.CheckConstraint("agent_joined_seq >= 0", name="ck_apd_agent_joined_seq"),
    )
    op.create_index(
        "idx_apd_unsynced",
        "ai_personal_dms",
        ["updated_at"],
        unique=False,
        postgresql_where=sa.text("status = 'active' AND ai_synced_at IS NULL"),
    )

    op.create_table(
        "ai_approval_receipts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("proposal_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column(
            "user_id",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "org_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("variant", sa.String(length=16), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("execution_status", sa.String(length=16), nullable=False),
        sa.Column("execution_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("ai_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "proposal_id",
            "revision",
            "user_id",
            name="uq_aar_proposal_revision_user",
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_aar_idempotency_key"),
        sa.CheckConstraint("revision >= 1", name="ck_aar_revision_positive"),
        sa.CheckConstraint("decision IN ('approve', 'cancel')", name="ck_aar_decision"),
        sa.CheckConstraint(
            "variant IS NULL OR variant IN ('draft', 'publish', 'execute')",
            name="ck_aar_variant",
        ),
        sa.CheckConstraint(
            "(decision = 'approve' AND variant IS NOT NULL) "
            "OR (decision = 'cancel' AND variant IS NULL)",
            name="ck_aar_decision_variant_pair",
        ),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_aar_content_hash_hex",
        ),
        sa.CheckConstraint(
            "execution_status IN ('succeeded', 'failed', 'cancelled')",
            name="ck_aar_execution_status",
        ),
    )
    op.create_index(
        "idx_aar_proposal_revision",
        "ai_approval_receipts",
        ["proposal_id", "revision"],
        unique=False,
    )
    op.create_index(
        "idx_aar_unsynced",
        "ai_approval_receipts",
        ["decided_at", "id"],
        unique=False,
        postgresql_where=sa.text("ai_synced_at IS NULL"),
    )


def downgrade() -> None:
    # Non-destructive downgrade guard: refuse if any personal DM bindings or
    # approval receipts exist rather than silently destroying audit data.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM ai_personal_dms) THEN
                RAISE EXCEPTION 'Cannot downgrade f3a9c2e4b718 while ai_personal_dms rows exist';
            END IF;
            IF EXISTS (SELECT 1 FROM ai_approval_receipts) THEN
                RAISE EXCEPTION 'Cannot downgrade f3a9c2e4b718 while ai_approval_receipts rows exist';
            END IF;
        END $$;
        """
    )

    op.drop_index("idx_aar_unsynced", table_name="ai_approval_receipts")
    op.drop_index("idx_aar_proposal_revision", table_name="ai_approval_receipts")
    op.drop_table("ai_approval_receipts")

    op.drop_index("idx_apd_unsynced", table_name="ai_personal_dms")
    op.drop_table("ai_personal_dms")
