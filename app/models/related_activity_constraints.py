"""PostgreSQL backstops for related-activity clusters and multi-role participation.

Alembic carries a frozen copy; changing this file requires an additive migration.
"""
from sqlalchemy import DDL, event

from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.activity_session_role import ActivitySessionRole
from app.models.attendance_check import AttendanceCheck
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.team_registration import ActivityTeamMembership

CLUSTER_INVARIANTS_SQL = r"""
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

CHILD_NO_SESSIONS_SQL = r"""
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

SESSION_ROLE_MEMBERSHIP_SQL = r"""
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

ATTENDANCE_CHECK_ATTRIBUTION_SQL = r"""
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

SESSION_ROLE_ATTENDANCE_GUARD_SQL = r"""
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

SINGLE_ACTIVE_ROLE_SQL = r"""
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

FUNCTION_STATEMENTS = (
    CLUSTER_INVARIANTS_SQL,
    CHILD_NO_SESSIONS_SQL,
    SESSION_ROLE_MEMBERSHIP_SQL,
    ATTENDANCE_CHECK_ATTRIBUTION_SQL,
    SESSION_ROLE_ATTENDANCE_GUARD_SQL,
    SINGLE_ACTIVE_ROLE_SQL,
)

TRIGGER_STATEMENTS = {
    "activities": (
        "CREATE CONSTRAINT TRIGGER related_activity_invariants_activities "
        "AFTER INSERT OR UPDATE ON activities "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION check_related_activity_invariants()"
    ),
    "activity_sessions_no_child": (
        "CREATE TRIGGER activity_sessions_no_child "
        "BEFORE INSERT OR UPDATE OF activity_id ON activity_sessions "
        "FOR EACH ROW EXECUTE FUNCTION check_child_no_sessions()"
    ),
    "activity_sessions_role_guard": (
        "CREATE CONSTRAINT TRIGGER activity_sessions_role_attendance_guard "
        "AFTER UPDATE OF applies_to_all_roles ON activity_sessions "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "WHEN (NEW.applies_to_all_roles = FALSE) "
        "EXECUTE FUNCTION check_session_role_attendance_guard()"
    ),
    "activity_session_roles_membership": (
        "CREATE TRIGGER activity_session_roles_membership "
        "BEFORE INSERT OR UPDATE ON activity_session_roles "
        "FOR EACH ROW EXECUTE FUNCTION check_session_role_membership()"
    ),
    "activity_session_roles_delete_guard": (
        "CREATE CONSTRAINT TRIGGER activity_session_roles_delete_attendance_guard "
        "AFTER DELETE OR UPDATE OF activity_id ON activity_session_roles "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION check_session_role_attendance_guard()"
    ),
    "attendance_checks_attribution": (
        "CREATE TRIGGER attendance_checks_matched_activity_guard "
        "BEFORE INSERT OR UPDATE OF window_id, matched_activity_id ON attendance_checks "
        "FOR EACH ROW EXECUTE FUNCTION check_attendance_check_attribution()"
    ),
    "activity_registrations_single_role": (
        "CREATE CONSTRAINT TRIGGER cluster_single_role_registrations "
        "AFTER INSERT OR UPDATE ON activity_registrations "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "WHEN (NEW.status IN ('REGISTERED', 'PENDING_APPROVAL', 'PENDING_PRIORITY')) "
        "EXECUTE FUNCTION check_cluster_single_active_role()"
    ),
    "registration_waitlist_single_role": (
        "CREATE CONSTRAINT TRIGGER cluster_single_role_waitlist "
        "AFTER INSERT OR UPDATE ON registration_waitlist "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "WHEN (NEW.status = 'WAITING') "
        "EXECUTE FUNCTION check_cluster_single_active_role()"
    ),
    "activity_team_memberships_single_role": (
        "CREATE CONSTRAINT TRIGGER cluster_single_role_team_memberships "
        "AFTER INSERT OR UPDATE ON activity_team_memberships "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "WHEN (NEW.left_at IS NULL) "
        "EXECUTE FUNCTION check_cluster_single_active_role()"
    ),
}

for _stmt in (*FUNCTION_STATEMENTS, TRIGGER_STATEMENTS["activities"]):
    event.listen(Activity.__table__, "after_create", DDL(_stmt).execute_if(dialect="postgresql"))
for _stmt in (
    TRIGGER_STATEMENTS["activity_sessions_no_child"],
    TRIGGER_STATEMENTS["activity_sessions_role_guard"],
):
    event.listen(
        ActivitySession.__table__, "after_create", DDL(_stmt).execute_if(dialect="postgresql")
    )
for _stmt in (
    TRIGGER_STATEMENTS["activity_session_roles_membership"],
    TRIGGER_STATEMENTS["activity_session_roles_delete_guard"],
):
    event.listen(
        ActivitySessionRole.__table__, "after_create", DDL(_stmt).execute_if(dialect="postgresql")
    )
event.listen(
    AttendanceCheck.__table__,
    "after_create",
    DDL(TRIGGER_STATEMENTS["attendance_checks_attribution"]).execute_if(dialect="postgresql"),
)
event.listen(
    ActivityRegistration.__table__,
    "after_create",
    DDL(TRIGGER_STATEMENTS["activity_registrations_single_role"]).execute_if(dialect="postgresql"),
)
event.listen(
    RegistrationWaitlist.__table__,
    "after_create",
    DDL(TRIGGER_STATEMENTS["registration_waitlist_single_role"]).execute_if(dialect="postgresql"),
)
event.listen(
    ActivityTeamMembership.__table__,
    "after_create",
    DDL(TRIGGER_STATEMENTS["activity_team_memberships_single_role"]).execute_if(
        dialect="postgresql"
    ),
)
