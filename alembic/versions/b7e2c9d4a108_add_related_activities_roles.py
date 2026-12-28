"""Add related activities multi-role participation schema, backfill, and DB backstops.

Revision ID: b7e2c9d4a108
Revises: b4c8e1f3a920
Create Date: 2026-12-26

Changes:
    - Adds `activities.parent_activity_id` (FK -> activities.id ON DELETE RESTRICT)
      and `activities.role_label` (VARCHAR(60)), plus partial index and check constraints.
    - Adds `activity_sessions.applies_to_all_roles` (BOOLEAN NOT NULL DEFAULT TRUE).
    - Creates `activity_session_roles` join table with PK `(session_id, activity_id)`
      and index `idx_asr_activity_id`.
    - Adds `attendance_checks.matched_activity_id`, backfills existing rows from
      `attendance_windows -> activity_sessions.activity_id`, enforces `NOT NULL` and
      FK -> `activities(id) ON DELETE RESTRICT`, and adds
      `idx_attendance_checks_matched_activity_student`.
    - Installs PostgreSQL triggers enforcing cluster invariants, child session prohibition,
      session role membership, check-in attribution, and strict single active role per cluster.

Rollback note: `downgrade()` refuses safely if any row has `parent_activity_id IS NOT NULL`,
any row exists in `activity_session_roles`, or any `attendance_checks.matched_activity_id`
differs from its session's `activity_id`.
"""

import sqlalchemy as sa
from alembic import op

revision = "b7e2c9d4a108"
down_revision = "b4c8e1f3a920"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. activities columns, index, and check constraints
    op.add_column(
        "activities",
        sa.Column(
            "parent_activity_id",
            sa.Integer(),
            sa.ForeignKey("activities.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column(
        "activities",
        sa.Column("role_label", sa.String(length=60), nullable=True),
    )
    op.create_index(
        "idx_activities_parent_id",
        "activities",
        ["parent_activity_id"],
        unique=False,
        postgresql_where=sa.text("parent_activity_id IS NOT NULL"),
    )
    op.create_check_constraint(
        "ck_activity_not_self_parent",
        "activities",
        "parent_activity_id IS NULL OR parent_activity_id <> id",
    )
    op.create_check_constraint(
        "ck_activity_role_label_nonblank",
        "activities",
        "role_label IS NULL OR char_length(btrim(role_label)) BETWEEN 1 AND 60",
    )
    op.create_check_constraint(
        "ck_activity_child_has_role_label",
        "activities",
        "parent_activity_id IS NULL OR role_label IS NOT NULL",
    )

    # 2. activity_sessions.applies_to_all_roles
    op.add_column(
        "activity_sessions",
        sa.Column(
            "applies_to_all_roles",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
    )

    # 3. activity_session_roles join table
    op.create_table(
        "activity_session_roles",
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("activity_sessions.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "activity_id",
            sa.Integer(),
            sa.ForeignKey("activities.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "idx_asr_activity_id",
        "activity_session_roles",
        ["activity_id"],
        unique=False,
    )

    # 4. attendance_checks.matched_activity_id (add nullable -> backfill -> NOT NULL + FK + index)
    op.add_column(
        "attendance_checks",
        sa.Column("matched_activity_id", sa.Integer(), nullable=True),
    )
    op.execute(
        """
        UPDATE attendance_checks AS ac
        SET matched_activity_id = s.activity_id
        FROM attendance_windows AS w
        JOIN activity_sessions AS s ON s.id = w.session_id
        WHERE ac.window_id = w.id
          AND ac.matched_activity_id IS NULL;
        """
    )
    op.alter_column(
        "attendance_checks",
        "matched_activity_id",
        existing_type=sa.Integer(),
        nullable=False,
    )
    op.create_foreign_key(
        "fk_attendance_checks_matched_activity_id",
        "attendance_checks",
        "activities",
        ["matched_activity_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "idx_attendance_checks_matched_activity_student",
        "attendance_checks",
        ["matched_activity_id", "student_id"],
        unique=False,
    )

    # 5. PostgreSQL trigger functions and triggers (frozen copy of related_activity_constraints.py)
    op.execute(
        r"""
CREATE OR REPLACE FUNCTION check_related_activity_invariants() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_host_id integer;
  v_parent_parent_id integer;
  v_host_org_id integer;
  v_host_status text;
  v_host_role_label text;
BEGIN
  -- Fast-path skip for untouched standalone activities
  IF NEW.parent_activity_id IS NULL
     AND (TG_OP = 'INSERT' OR OLD.parent_activity_id IS NULL)
     AND NOT EXISTS (SELECT 1 FROM activities c WHERE c.parent_activity_id = NEW.id)
  THEN
    RETURN NULL;
  END IF;

  -- Unlink check: cannot unlink child if attendance checks exist on Host sessions
  IF TG_OP = 'UPDATE' AND OLD.parent_activity_id IS NOT NULL AND NEW.parent_activity_id IS NULL THEN
    IF EXISTS (
      SELECT 1
      FROM attendance_checks ac
      JOIN attendance_windows w ON w.id = ac.window_id
      JOIN activity_sessions s ON s.id = w.session_id
      WHERE ac.matched_activity_id = NEW.id AND s.activity_id <> NEW.id
    ) THEN
      RAISE EXCEPTION 'Cannot unlink child role with existing attendance checks on Host sessions'
        USING ERRCODE = '23514', CONSTRAINT = 'ck_attendance_check_matched_activity';
    END IF;
  END IF;

  IF NEW.parent_activity_id IS NOT NULL THEN
    -- Flat hierarchy (max depth = 1): parent must be a root, child cannot have children
    SELECT parent_activity_id INTO v_parent_parent_id
    FROM activities
    WHERE id = NEW.parent_activity_id
    FOR UPDATE;

    IF v_parent_parent_id IS NOT NULL THEN
      RAISE EXCEPTION 'Related activity hierarchy cannot exceed depth 1'
        USING ERRCODE = '23514', CONSTRAINT = 'ck_cluster_max_depth';
    END IF;

    IF EXISTS (SELECT 1 FROM activities c WHERE c.parent_activity_id = NEW.id) THEN
      RAISE EXCEPTION 'An activity with linked child roles cannot become a child role'
        USING ERRCODE = '23514', CONSTRAINT = 'ck_cluster_max_depth';
    END IF;

    IF EXISTS (SELECT 1 FROM activity_sessions s WHERE s.activity_id = NEW.id) THEN
      RAISE EXCEPTION 'Child role activities cannot own sessions'
        USING ERRCODE = '23514', CONSTRAINT = 'ck_child_no_sessions';
    END IF;

    v_host_id := NEW.parent_activity_id;
  ELSE
    v_host_id := NEW.id;
    PERFORM 1 FROM activities WHERE id = v_host_id FOR UPDATE;
  END IF;

  -- If Host no longer has any children, cluster-level checks do not apply
  IF NOT EXISTS (SELECT 1 FROM activities c WHERE c.parent_activity_id = v_host_id) THEN
    RETURN NULL;
  END IF;

  SELECT org_id, status::text, role_label
    INTO v_host_org_id, v_host_status, v_host_role_label
  FROM activities
  WHERE id = v_host_id;

  -- Same organization across entire cluster
  IF EXISTS (
    SELECT 1 FROM activities c
    WHERE c.parent_activity_id = v_host_id AND c.org_id <> v_host_org_id
  ) THEN
    RAISE EXCEPTION 'All related activities in a cluster must belong to the same organization'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_cluster_same_org';
  END IF;

  -- Host must have a non-blank role_label when it has children
  IF v_host_role_label IS NULL OR char_length(btrim(v_host_role_label)) = 0 THEN
    RAISE EXCEPTION 'Host activity must have a role_label when it has linked roles'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_cluster_host_role_label';
  END IF;

  -- Role labels must be case-insensitively unique across {Host} U {Children}
  IF EXISTS (
    SELECT lower(btrim(role_label))
    FROM activities
    WHERE id = v_host_id OR parent_activity_id = v_host_id
    GROUP BY lower(btrim(role_label))
    HAVING count(*) > 1
  ) THEN
    RAISE EXCEPTION 'Role labels must be unique within an activity cluster'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_cluster_unique_role_label';
  END IF;

  -- At most one WALK_IN activity per cluster
  IF (
    SELECT count(*)
    FROM activities
    WHERE (id = v_host_id OR parent_activity_id = v_host_id)
      AND entry_mode = 'WALK_IN'
  ) > 1 THEN
    RAISE EXCEPTION 'At most one WALK_IN role is allowed per activity cluster'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_cluster_single_walk_in';
  END IF;

  -- Status ordering invariant: no child may be more advanced than its Host
  IF (v_host_status = 'DRAFT' AND EXISTS (
        SELECT 1 FROM activities c
        WHERE c.parent_activity_id = v_host_id
          AND c.status::text NOT IN ('DRAFT', 'CANCELLED')
      ))
     OR (v_host_status = 'PUBLISHED' AND EXISTS (
        SELECT 1 FROM activities c
        WHERE c.parent_activity_id = v_host_id
          AND c.status::text IN ('ACTIVE', 'COMPLETED', 'ARCHIVED')
      ))
     OR (v_host_status = 'ACTIVE' AND EXISTS (
        SELECT 1 FROM activities c
        WHERE c.parent_activity_id = v_host_id
          AND c.status::text IN ('COMPLETED', 'ARCHIVED')
      ))
     OR (v_host_status IN ('CANCELLED', 'COMPLETED', 'ARCHIVED') AND EXISTS (
        SELECT 1 FROM activities c
        WHERE c.parent_activity_id = v_host_id
          AND c.status::text IN ('PUBLISHED', 'ACTIVE')
      ))
     OR (v_host_status = 'COMPLETED' AND EXISTS (
        SELECT 1 FROM activities c
        WHERE c.parent_activity_id = v_host_id
          AND c.status::text = 'ARCHIVED'
      ))
  THEN
    RAISE EXCEPTION 'Child role activity status cannot be ahead of its Host activity status'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_cluster_status_order';
  END IF;

  -- When linking/creating a child, verify zero active student overlap across the cluster
  IF NEW.parent_activity_id IS NOT NULL
     AND (TG_OP = 'INSERT' OR OLD.parent_activity_id IS DISTINCT FROM NEW.parent_activity_id)
  THEN
    IF EXISTS (
      SELECT student_id
      FROM (
        SELECT r.student_id, r.activity_id
        FROM activity_registrations r
        JOIN activities a ON a.id = r.activity_id
        WHERE (a.id = v_host_id OR a.parent_activity_id = v_host_id)
          AND r.status IN ('REGISTERED', 'PENDING_APPROVAL', 'PENDING_PRIORITY')
        UNION
        SELECT w.student_id, w.activity_id
        FROM registration_waitlist w
        JOIN activities a ON a.id = w.activity_id
        WHERE (a.id = v_host_id OR a.parent_activity_id = v_host_id)
          AND w.status = 'WAITING'
        UNION
        SELECT m.student_id, m.activity_id
        FROM activity_team_memberships m
        JOIN activity_teams t ON t.id = m.team_id
        JOIN activities a ON a.id = m.activity_id
        WHERE (a.id = v_host_id OR a.parent_activity_id = v_host_id)
          AND m.left_at IS NULL
          AND t.status IN ('CONFIRMED', 'GRACE', 'WAITLISTED')
      ) cluster_active
      GROUP BY student_id
      HAVING count(DISTINCT activity_id) > 1
    ) THEN
      RAISE EXCEPTION 'Student already holds an active role in this activity cluster'
        USING ERRCODE = '23514', CONSTRAINT = 'ck_cluster_single_active_role';
    END IF;
  END IF;

  RETURN NULL;
END $$
        """
    )

    op.execute(
        r"""
CREATE OR REPLACE FUNCTION check_child_no_sessions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM activities WHERE id = NEW.activity_id AND parent_activity_id IS NOT NULL
  ) THEN
    RAISE EXCEPTION 'Child role activities cannot own sessions; manage sessions on the Host activity'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_child_no_sessions';
  END IF;
  RETURN NEW;
END $$
        """
    )

    op.execute(
        r"""
CREATE OR REPLACE FUNCTION check_session_role_membership() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_sess_activity_id integer;
BEGIN
  SELECT activity_id INTO v_sess_activity_id
  FROM activity_sessions
  WHERE id = NEW.session_id;

  IF v_sess_activity_id IS NULL THEN
    RETURN NEW;
  END IF;

  IF NEW.activity_id <> v_sess_activity_id AND NOT EXISTS (
    SELECT 1 FROM activities
    WHERE id = NEW.activity_id AND parent_activity_id = v_sess_activity_id
  ) THEN
    RAISE EXCEPTION 'Session role activity must belong to the session Host cluster'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_session_role_cluster_member';
  END IF;

  RETURN NEW;
END $$
        """
    )

    op.execute(
        r"""
CREATE OR REPLACE FUNCTION check_attendance_check_attribution() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_session_id integer;
  v_host_id integer;
  v_all_roles boolean;
BEGIN
  SELECT s.id, s.activity_id, s.applies_to_all_roles
    INTO v_session_id, v_host_id, v_all_roles
  FROM attendance_windows w
  JOIN activity_sessions s ON s.id = w.session_id
  WHERE w.id = NEW.window_id;

  IF v_session_id IS NULL THEN
    RETURN NEW;
  END IF;

  IF NEW.matched_activity_id <> v_host_id AND NOT EXISTS (
    SELECT 1 FROM activities
    WHERE id = NEW.matched_activity_id AND parent_activity_id = v_host_id
  ) THEN
    RAISE EXCEPTION 'matched_activity_id does not belong to this session cluster'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_attendance_check_matched_activity';
  END IF;

  IF NOT v_all_roles AND NOT EXISTS (
    SELECT 1 FROM activity_session_roles
    WHERE session_id = v_session_id AND activity_id = NEW.matched_activity_id
  ) THEN
    RAISE EXCEPTION 'matched_activity_id is not eligible for this session'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_attendance_check_matched_activity';
  END IF;

  RETURN NEW;
END $$
        """
    )

    op.execute(
        r"""
CREATE OR REPLACE FUNCTION check_session_role_attendance_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_session_id integer;
  v_all_roles boolean;
BEGIN
  IF TG_TABLE_NAME = 'activity_sessions' THEN
    v_session_id := NEW.id;
  ELSE
    v_session_id := OLD.session_id;
  END IF;

  SELECT applies_to_all_roles INTO v_all_roles
  FROM activity_sessions
  WHERE id = v_session_id;

  IF NOT FOUND OR v_all_roles THEN
    RETURN NULL;
  END IF;

  IF EXISTS (
    SELECT 1
    FROM attendance_checks ac
    JOIN attendance_windows w ON w.id = ac.window_id
    WHERE w.session_id = v_session_id
      AND NOT EXISTS (
        SELECT 1 FROM activity_session_roles asr
        WHERE asr.session_id = v_session_id
          AND asr.activity_id = ac.matched_activity_id
      )
  ) THEN
    RAISE EXCEPTION 'Cannot remove session role eligibility while attendance checks exist for that role'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_session_role_has_attendance';
  END IF;

  RETURN NULL;
END $$
        """
    )

    op.execute(
        r"""
CREATE OR REPLACE FUNCTION check_cluster_single_active_role() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_parent_id integer;
  v_host_id integer;
  v_active_roles integer;
BEGIN
  SELECT parent_activity_id INTO v_parent_id FROM activities WHERE id = NEW.activity_id;
  IF NOT FOUND THEN
    RETURN NULL;
  END IF;

  IF v_parent_id IS NULL THEN
    -- Fast-path skip for standalone activities (zero hot-path cost)
    IF NOT EXISTS (SELECT 1 FROM activities c WHERE c.parent_activity_id = NEW.activity_id) THEN
      RETURN NULL;
    END IF;
    v_host_id := NEW.activity_id;
  ELSE
    v_host_id := v_parent_id;
  END IF;

  PERFORM 1 FROM activities WHERE id = v_host_id FOR UPDATE;

  SELECT count(DISTINCT active_aid) INTO v_active_roles
  FROM (
    SELECT r.activity_id AS active_aid
    FROM activity_registrations r
    JOIN activities a ON a.id = r.activity_id
    WHERE r.student_id = NEW.student_id
      AND (a.id = v_host_id OR a.parent_activity_id = v_host_id)
      AND r.status IN ('REGISTERED', 'PENDING_APPROVAL', 'PENDING_PRIORITY')
    UNION
    SELECT w.activity_id AS active_aid
    FROM registration_waitlist w
    JOIN activities a ON a.id = w.activity_id
    WHERE w.student_id = NEW.student_id
      AND (a.id = v_host_id OR a.parent_activity_id = v_host_id)
      AND w.status = 'WAITING'
    UNION
    SELECT m.activity_id AS active_aid
    FROM activity_team_memberships m
    JOIN activity_teams t ON t.id = m.team_id
    JOIN activities a ON a.id = m.activity_id
    WHERE m.student_id = NEW.student_id
      AND (a.id = v_host_id OR a.parent_activity_id = v_host_id)
      AND m.left_at IS NULL
      AND t.status IN ('CONFIRMED', 'GRACE', 'WAITLISTED')
  ) active_roles;

  IF v_active_roles > 1 THEN
    RAISE EXCEPTION 'Student already holds an active role in this activity cluster'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_cluster_single_active_role';
  END IF;

  RETURN NULL;
END $$
        """
    )

    op.execute(
        "CREATE CONSTRAINT TRIGGER related_activity_invariants_activities "
        "AFTER INSERT OR UPDATE ON activities "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION check_related_activity_invariants()"
    )
    op.execute(
        "CREATE TRIGGER activity_sessions_no_child "
        "BEFORE INSERT OR UPDATE OF activity_id ON activity_sessions "
        "FOR EACH ROW EXECUTE FUNCTION check_child_no_sessions()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER activity_sessions_role_attendance_guard "
        "AFTER UPDATE OF applies_to_all_roles ON activity_sessions "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "WHEN (NEW.applies_to_all_roles = FALSE) "
        "EXECUTE FUNCTION check_session_role_attendance_guard()"
    )
    op.execute(
        "CREATE TRIGGER activity_session_roles_membership "
        "BEFORE INSERT OR UPDATE ON activity_session_roles "
        "FOR EACH ROW EXECUTE FUNCTION check_session_role_membership()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER activity_session_roles_delete_attendance_guard "
        "AFTER DELETE OR UPDATE OF activity_id ON activity_session_roles "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION check_session_role_attendance_guard()"
    )
    op.execute(
        "CREATE TRIGGER attendance_checks_matched_activity_guard "
        "BEFORE INSERT OR UPDATE OF window_id, matched_activity_id ON attendance_checks "
        "FOR EACH ROW EXECUTE FUNCTION check_attendance_check_attribution()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER cluster_single_role_registrations "
        "AFTER INSERT OR UPDATE ON activity_registrations "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "WHEN (NEW.status IN ('REGISTERED', 'PENDING_APPROVAL', 'PENDING_PRIORITY')) "
        "EXECUTE FUNCTION check_cluster_single_active_role()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER cluster_single_role_waitlist "
        "AFTER INSERT OR UPDATE ON registration_waitlist "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "WHEN (NEW.status = 'WAITING') "
        "EXECUTE FUNCTION check_cluster_single_active_role()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER cluster_single_role_team_memberships "
        "AFTER INSERT OR UPDATE ON activity_team_memberships "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "WHEN (NEW.left_at IS NULL) "
        "EXECUTE FUNCTION check_cluster_single_active_role()"
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM activities WHERE parent_activity_id IS NOT NULL) THEN
                RAISE EXCEPTION 'Cannot downgrade b7e2c9d4a108 while linked child role activities exist';
            END IF;
            IF EXISTS (SELECT 1 FROM activity_session_roles) THEN
                RAISE EXCEPTION 'Cannot downgrade b7e2c9d4a108 while activity_session_roles rows exist';
            END IF;
            IF EXISTS (SELECT 1 FROM activity_sessions WHERE applies_to_all_roles = FALSE) THEN
                RAISE EXCEPTION 'Cannot downgrade b7e2c9d4a108 while role-restricted sessions exist';
            END IF;
            IF EXISTS (
                SELECT 1
                FROM attendance_checks ac
                JOIN attendance_windows w ON w.id = ac.window_id
                JOIN activity_sessions s ON s.id = w.session_id
                WHERE ac.matched_activity_id <> s.activity_id
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade b7e2c9d4a108 while cross-role attendance checks exist';
            END IF;
        END $$;
        """
    )

    op.execute("DROP TRIGGER IF EXISTS cluster_single_role_team_memberships ON activity_team_memberships")
    op.execute("DROP TRIGGER IF EXISTS cluster_single_role_waitlist ON registration_waitlist")
    op.execute("DROP TRIGGER IF EXISTS cluster_single_role_registrations ON activity_registrations")
    op.execute("DROP TRIGGER IF EXISTS attendance_checks_matched_activity_guard ON attendance_checks")
    op.execute("DROP TRIGGER IF EXISTS activity_session_roles_delete_attendance_guard ON activity_session_roles")
    op.execute("DROP TRIGGER IF EXISTS activity_session_roles_membership ON activity_session_roles")
    op.execute("DROP TRIGGER IF EXISTS activity_sessions_role_attendance_guard ON activity_sessions")
    op.execute("DROP TRIGGER IF EXISTS activity_sessions_no_child ON activity_sessions")
    op.execute("DROP TRIGGER IF EXISTS related_activity_invariants_activities ON activities")

    op.execute("DROP FUNCTION IF EXISTS check_cluster_single_active_role()")
    op.execute("DROP FUNCTION IF EXISTS check_session_role_attendance_guard()")
    op.execute("DROP FUNCTION IF EXISTS check_attendance_check_attribution()")
    op.execute("DROP FUNCTION IF EXISTS check_session_role_membership()")
    op.execute("DROP FUNCTION IF EXISTS check_child_no_sessions()")
    op.execute("DROP FUNCTION IF EXISTS check_related_activity_invariants()")

    op.drop_index("idx_attendance_checks_matched_activity_student", table_name="attendance_checks")
    op.drop_constraint(
        "fk_attendance_checks_matched_activity_id", "attendance_checks", type_="foreignkey"
    )
    op.drop_column("attendance_checks", "matched_activity_id")

    op.drop_index("idx_asr_activity_id", table_name="activity_session_roles")
    op.drop_table("activity_session_roles")

    op.drop_column("activity_sessions", "applies_to_all_roles")

    op.drop_constraint("ck_activity_child_has_role_label", "activities", type_="check")
    op.drop_constraint("ck_activity_role_label_nonblank", "activities", type_="check")
    op.drop_constraint("ck_activity_not_self_parent", "activities", type_="check")
    op.drop_index("idx_activities_parent_id", table_name="activities")
    op.drop_column("activities", "role_label")
    op.drop_column("activities", "parent_activity_id")
