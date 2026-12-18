"""Add push devices, notification delivery ledger and scheduler job claims."""

from alembic import op
import sqlalchemy as sa


revision = "9f3a6c2e8b41"
down_revision = "7c1f2d9e4a6b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "push_devices",
        sa.Column("token", sa.String(length=512), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column(
            "platform",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'android'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("token"),
    )
    op.create_index("idx_push_devices_user_id", "push_devices", ["user_id"])

    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=True),
        sa.Column("channel", sa.String(length=20), nullable=False),
        sa.Column("recipient_key", sa.String(length=120), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'claimed'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_notification_deliveries_dedupe_key",
        "notification_deliveries",
        ["dedupe_key"],
        unique=True,
    )
    op.create_index(
        "idx_notification_deliveries_event_activity",
        "notification_deliveries",
        ["event_type", "activity_id"],
    )

    op.create_table(
        "scheduler_job_claims",
        sa.Column("claim_key", sa.String(length=255), nullable=False),
        sa.Column("job_id", sa.String(length=200), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("claim_key"),
    )


def downgrade() -> None:
    op.drop_table("scheduler_job_claims")
    op.drop_index(
        "idx_notification_deliveries_event_activity",
        table_name="notification_deliveries",
    )
    op.drop_index(
        "uq_notification_deliveries_dedupe_key",
        table_name="notification_deliveries",
    )
    op.drop_table("notification_deliveries")
    op.drop_index("idx_push_devices_user_id", table_name="push_devices")
    op.drop_table("push_devices")
