"""Add reusable venues and per-session check-in geofences."""

import sqlalchemy as sa
from alembic import op

revision = "7c1d2e3f4a5b"
down_revision = "4d9ba5fe3c17"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "venues",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("latitude", sa.Float(precision=53), nullable=False),
        sa.Column("longitude", sa.Float(precision=53), nullable=False),
        sa.Column("default_radius_m", sa.Integer(), nullable=False, server_default="75"),
        sa.Column("org_id", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.Column("updated_by", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint("default_radius_m >= 10 AND default_radius_m <= 500", name="ck_venue_radius"),
    )
    op.create_index("idx_venues_org_active", "venues", ["org_id", "is_active"])
    op.create_index("ix_venues_name", "venues", ["name"])
    op.create_index("ix_venues_org_id", "venues", ["org_id"])

    op.add_column("activity_sessions", sa.Column("venue_id", sa.Integer(), nullable=True))
    op.add_column(
        "activity_sessions",
        sa.Column("geofence_mode", sa.String(length=10), nullable=False, server_default="OFF"),
    )
    op.add_column("activity_sessions", sa.Column("latitude", sa.Float(precision=53), nullable=True))
    op.add_column("activity_sessions", sa.Column("longitude", sa.Float(precision=53), nullable=True))
    op.add_column("activity_sessions", sa.Column("radius_m", sa.Integer(), nullable=True))
    op.add_column("activity_sessions", sa.Column("geofence_updated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("activity_sessions", sa.Column("geofence_updated_by", sa.String(), nullable=True))
    op.create_foreign_key("fk_activity_sessions_venue", "activity_sessions", "venues", ["venue_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_activity_sessions_geofence_editor", "activity_sessions", "users", ["geofence_updated_by"], ["id"], ondelete="SET NULL")
    op.create_index("ix_activity_sessions_venue_id", "activity_sessions", ["venue_id"])
    op.create_check_constraint(
        "ck_activity_session_geofence_mode",
        "activity_sessions",
        "geofence_mode IN ('OFF', 'ADVISORY', 'ENFORCED')",
    )
    op.create_check_constraint(
        "ck_activity_session_geofence_fields",
        "activity_sessions",
        "(geofence_mode = 'OFF') OR "
        "(latitude IS NOT NULL AND longitude IS NOT NULL AND radius_m >= 10 AND radius_m <= 500)",
    )

    op.add_column("attendance_checks", sa.Column("distance_m", sa.Float(precision=53), nullable=True))
    op.add_column("attendance_checks", sa.Column("accuracy_m", sa.Float(precision=53), nullable=True))
    op.add_column("attendance_checks", sa.Column("location_captured_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("attendance_checks", sa.Column("geofence_result", sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column("attendance_checks", "geofence_result")
    op.drop_column("attendance_checks", "location_captured_at")
    op.drop_column("attendance_checks", "accuracy_m")
    op.drop_column("attendance_checks", "distance_m")

    op.drop_constraint("ck_activity_session_geofence_fields", "activity_sessions", type_="check")
    op.drop_constraint("ck_activity_session_geofence_mode", "activity_sessions", type_="check")
    op.drop_index("ix_activity_sessions_venue_id", table_name="activity_sessions")
    op.drop_constraint("fk_activity_sessions_geofence_editor", "activity_sessions", type_="foreignkey")
    op.drop_constraint("fk_activity_sessions_venue", "activity_sessions", type_="foreignkey")
    op.drop_column("activity_sessions", "geofence_updated_by")
    op.drop_column("activity_sessions", "geofence_updated_at")
    op.drop_column("activity_sessions", "radius_m")
    op.drop_column("activity_sessions", "longitude")
    op.drop_column("activity_sessions", "latitude")
    op.drop_column("activity_sessions", "geofence_mode")
    op.drop_column("activity_sessions", "venue_id")

    op.drop_index("ix_venues_org_id", table_name="venues")
    op.drop_index("ix_venues_name", table_name="venues")
    op.drop_index("idx_venues_org_active", table_name="venues")
    op.drop_table("venues")
