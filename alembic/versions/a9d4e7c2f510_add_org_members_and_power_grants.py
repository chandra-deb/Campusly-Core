"""Add organization_roles.display_title, legacy VICE_PRESIDENT migration, partial unique index, and organization_power_grants.

Revision ID: a9d4e7c2f510
Revises: f3a9c2e4b718
Create Date: 2026-12-26

Changes:
    - Adds nullable `display_title VARCHAR(64)` to `organization_roles`.
    - Migrates legacy active `VICE_PRESIDENT` rows fail-closed to `MEMBER` with
      `display_title = COALESCE(display_title, 'Vice President')` and zero initial
      operational powers (resolving conflicts when an active `MEMBER` row already
      exists for `(org_id, student_id)`). Preserves PG enum value `'VICE_PRESIDENT'`.
    - Deterministically deduplicates duplicate active `(org_id, student_id, role, is_acting)`
      rows (keeping newest `assigned_at DESC NULLS LAST, id DESC`) and creates
      `uq_org_roles_active_student_role`. Intentionally omits any single-real-president
      unique index to preserve `admin_service.assign_president` and multi-president fixtures.
    - Creates `organization_power_grants` with active unique, lookup, and audit indexes.

Rollback note: For non-disposable databases, take a pg_dump backup prior to upgrading
and treat schema changes as forward-only. `downgrade()` refuses safely if any rows exist
in `organization_power_grants` or if any `organization_roles.display_title` is non-null.
"""

import sqlalchemy as sa
from alembic import op

revision = "a9d4e7c2f510"
down_revision = "f3a9c2e4b718"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Add nullable cosmetic display_title column to organization_roles
    op.add_column(
        "organization_roles",
        sa.Column("display_title", sa.String(length=64), nullable=True),
    )

    # 2. Explicit fail-closed legacy VICE_PRESIDENT -> MEMBER data migration
    # 2a. Where an active MEMBER row already exists for (org_id, student_id),
    #     preserve the title on MEMBER and deactivate the VICE_PRESIDENT row.
    op.execute(
        """
        UPDATE organization_roles AS m
        SET display_title = COALESCE(m.display_title, 'Vice President')
        WHERE m.role = 'MEMBER'
          AND m.is_active = TRUE
          AND EXISTS (
              SELECT 1
              FROM organization_roles AS vp
              WHERE vp.org_id = m.org_id
                AND vp.student_id = m.student_id
                AND vp.role = 'VICE_PRESIDENT'
                AND vp.is_active = TRUE
          );
        """
    )
    op.execute(
        """
        UPDATE organization_roles AS vp
        SET is_active = FALSE,
            deactivated_at = COALESCE(vp.deactivated_at, now())
        WHERE vp.role = 'VICE_PRESIDENT'
          AND vp.is_active = TRUE
          AND EXISTS (
              SELECT 1
              FROM organization_roles AS m
              WHERE m.org_id = vp.org_id
                AND m.student_id = vp.student_id
                AND m.role = 'MEMBER'
                AND m.is_active = TRUE
          );
        """
    )

    # 2b. Convert remaining active VICE_PRESIDENT rows in place to MEMBER
    #     with zero operational powers.
    op.execute(
        """
        UPDATE organization_roles
        SET role = 'MEMBER',
            is_acting = FALSE,
            display_title = COALESCE(display_title, 'Vice President')
        WHERE role = 'VICE_PRESIDENT'
          AND is_active = TRUE;
        """
    )

    # 3. Deterministically deduplicate active (org_id, student_id, role, is_acting) rows
    #    keeping the newest row (assigned_at DESC NULLS LAST, id DESC).
    op.execute(
        """
        WITH ranked AS (
            SELECT
                id,
                ROW_NUMBER() OVER (
                    PARTITION BY org_id, student_id, role, is_acting
                    ORDER BY assigned_at DESC NULLS LAST, id DESC
                ) AS rn
            FROM organization_roles
            WHERE is_active = TRUE
        )
        UPDATE organization_roles AS r
        SET is_active = FALSE,
            deactivated_at = COALESCE(r.deactivated_at, now())
        FROM ranked
        WHERE r.id = ranked.id
          AND ranked.rn > 1;
        """
    )

    op.create_index(
        "uq_org_roles_active_student_role",
        "organization_roles",
        ["org_id", "student_id", "role", "is_acting"],
        unique=True,
        postgresql_where=sa.text("is_active = TRUE"),
    )

    # 4. Create organization_power_grants table and indexes
    op.create_table(
        "organization_power_grants",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column(
            "org_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "student_id",
            sa.Integer(),
            sa.ForeignKey("students.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("power", sa.String(length=64), nullable=False),
        sa.Column(
            "granted_by",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "revoked_by",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoke_reason", sa.String(length=128), nullable=True),
    )

    op.create_index(
        "uq_org_power_grants_active",
        "organization_power_grants",
        ["org_id", "student_id", "power"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "idx_org_power_grants_student_org_active",
        "organization_power_grants",
        ["student_id", "org_id"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "idx_org_power_grants_org_audit",
        "organization_power_grants",
        ["org_id", sa.text("granted_at DESC"), sa.text("id DESC")],
        unique=False,
    )


def downgrade() -> None:
    # Non-destructive downgrade guard: refuse if any power grants or display titles exist.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM organization_power_grants) THEN
                RAISE EXCEPTION 'Cannot downgrade a9d4e7c2f510 while organization_power_grants rows exist';
            END IF;
            IF EXISTS (SELECT 1 FROM organization_roles WHERE display_title IS NOT NULL) THEN
                RAISE EXCEPTION 'Cannot downgrade a9d4e7c2f510 while organization_roles.display_title values exist';
            END IF;
        END $$;
        """
    )

    op.drop_index("idx_org_power_grants_org_audit", table_name="organization_power_grants")
    op.drop_index("idx_org_power_grants_student_org_active", table_name="organization_power_grants")
    op.drop_index("uq_org_power_grants_active", table_name="organization_power_grants")
    op.drop_table("organization_power_grants")

    op.drop_index("uq_org_roles_active_student_role", table_name="organization_roles")
    op.drop_column("organization_roles", "display_title")
