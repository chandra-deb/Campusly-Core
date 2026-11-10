"""Add independent academic priority applications; preserve all legacy records.

Revision ID: d82e4b17c902
Revises: a7c3d91e5b20
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "d82e4b17c902"
down_revision = "a7c3d91e5b20"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("activities", sa.Column(
        "priority_academic_levels", postgresql.JSON(), nullable=False, server_default="[]"))
    op.add_column("activities", sa.Column(
        "academic_priority_finalized_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_activity_single_priority_mode", "activities",
        "json_array_length(priority_departments) = 0 OR json_array_length(priority_academic_levels) = 0",
    )
    op.create_table(
        "academic_priority_applications",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("activity_id", sa.Integer(), sa.ForeignKey("activities.id"), nullable=False),
        sa.Column("student_id", sa.Integer(), sa.ForeignKey("students.id", ondelete="CASCADE"), nullable=False),
        sa.Column("academic_level", sa.String(16), nullable=True),
        sa.Column("is_priority", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("allocation_rank", sa.Integer(), nullable=True),
        sa.UniqueConstraint("activity_id", "student_id", name="uq_academic_application_student"),
        sa.CheckConstraint(
            "status IN ('PENDING_PRIORITY', 'REGISTERED', 'WAITLISTED', "
            "'NOT_SELECTED', 'WITHDRAWN', 'CANCELLED', 'EXPIRED')",
            name="ck_academic_application_status",
        ),
    )
    op.create_index("ix_academic_priority_applications_activity_id", "academic_priority_applications", ["activity_id"])
    op.create_index("ix_academic_priority_applications_student_id", "academic_priority_applications", ["student_id"])
    op.create_index("idx_academic_application_queue", "academic_priority_applications",
                    ["activity_id", "status", "submitted_at", "id"])
    op.create_index("idx_academic_application_rank", "academic_priority_applications",
                    ["activity_id", "allocation_rank"])


def downgrade():
    # Refuse destructive rollback after activation. Export/reconcile outcomes first.
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT EXISTS (SELECT 1 FROM academic_priority_applications)")).scalar():
        raise RuntimeError("Academic applications exist; reconcile/export them before downgrade")
    op.drop_table("academic_priority_applications")
    op.drop_constraint("ck_activity_single_priority_mode", "activities", type_="check")
    op.drop_column("activities", "academic_priority_finalized_at")
    op.drop_column("activities", "priority_academic_levels")
