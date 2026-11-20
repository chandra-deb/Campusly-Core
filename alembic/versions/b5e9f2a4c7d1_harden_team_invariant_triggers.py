"""Harden team-invariant backstops on already-deployed databases.

This additive migration follows the frozen-copy pattern: released Alembic files
are immutable, so databases that installed e81f0ac2d903's original function and
trigger need a forward migration rather than an in-place edit. TEAM_INVARIANTS_SQL
and ACTIVITIES_TRIGGER_SQL are kept byte-for-byte identical to the corresponding
constants in app/models/team_constraints.py; the PREVIOUS_* constants restore the
definitions shipped before this change.

Revision ID: b5e9f2a4c7d1
Revises: f271a6c84e90
"""
from alembic import op

revision = 'b5e9f2a4c7d1'
down_revision = 'f271a6c84e90'
branch_labels = None
depends_on = None

TEAM_INVARIANTS_SQL = r"""
CREATE OR REPLACE FUNCTION check_team_invariants() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE aid integer; bad integer;
BEGIN
  IF TG_TABLE_NAME = 'activities' THEN aid := COALESCE(NEW.id, OLD.id);
  ELSE aid := COALESCE(NEW.activity_id, OLD.activity_id); END IF;
  PERFORM 1 FROM activities WHERE id = aid FOR UPDATE;
  SELECT t.id INTO bad FROM activity_teams t JOIN activities a ON a.id=t.activity_id
  LEFT JOIN LATERAL (
    SELECT count(*) n, count(*) FILTER (WHERE m.student_id=t.leader_student_id) leaders
    FROM activity_team_memberships m WHERE m.team_id=t.id AND m.left_at IS NULL
  ) m ON true
  WHERE t.activity_id=aid AND (
    a.registration_mode <> 'TEAM' OR
    (t.status IN ('CONFIRMED','GRACE','WAITLISTED') AND (m.leaders <> 1 OR m.n > a.team_size_max)) OR
    (t.status NOT IN ('CONFIRMED','GRACE','WAITLISTED') AND m.n <> 0) OR
    (t.status='CONFIRMED' AND m.n < a.team_size_min AND NOT EXISTS (
      SELECT 1 FROM team_registration_events e WHERE e.id=t.minimum_size_waiver_event_id
      AND e.team_id=t.id AND e.is_administrative_override AND length(btrim(e.reason, E' \t\n\r'))>0))
  ) LIMIT 1;
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'Invalid final team state' USING ERRCODE='23514', CONSTRAINT='ck_team_final_state'; END IF;
  IF EXISTS (SELECT 1 FROM activities a WHERE a.id=aid AND (
    (a.max_teams IS NOT NULL AND a.max_teams < (SELECT count(*) FROM activity_teams t WHERE t.activity_id=aid AND t.status IN ('CONFIRMED','GRACE'))) OR
    (a.max_waitlisted_teams IS NOT NULL AND a.max_waitlisted_teams < (SELECT count(*) FROM activity_teams t WHERE t.activity_id=aid AND t.status='WAITLISTED'))
  )) THEN RAISE EXCEPTION 'Team capacity exceeded' USING ERRCODE='23514', CONSTRAINT='ck_team_capacity'; END IF;
  RETURN NULL;
END $$
"""
# PostgreSQL forbids NEW in a DELETE trigger's WHEN clause, so the activity
# invariant is split by event. Both strings match app/models/team_constraints.py.
ACTIVITIES_TRIGGER_SQL = "CREATE CONSTRAINT TRIGGER team_invariants_activities AFTER INSERT OR UPDATE ON activities DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.registration_mode = 'TEAM') EXECUTE FUNCTION check_team_invariants()"
ACTIVITIES_DELETE_TRIGGER_SQL = "CREATE CONSTRAINT TRIGGER team_invariants_activities_delete AFTER DELETE ON activities DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (OLD.registration_mode = 'TEAM') EXECUTE FUNCTION check_team_invariants()"

PREVIOUS_TEAM_INVARIANTS_SQL = r"""
CREATE OR REPLACE FUNCTION check_team_invariants() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE aid integer; bad integer;
BEGIN
  IF TG_TABLE_NAME = 'activities' THEN aid := COALESCE(NEW.id, OLD.id);
  ELSE aid := COALESCE(NEW.activity_id, OLD.activity_id); END IF;
  PERFORM 1 FROM activities WHERE id = aid FOR UPDATE;
  SELECT t.id INTO bad FROM activity_teams t JOIN activities a ON a.id=t.activity_id
  LEFT JOIN LATERAL (
    SELECT count(*) n, count(*) FILTER (WHERE m.student_id=t.leader_student_id) leaders
    FROM activity_team_memberships m WHERE m.team_id=t.id AND m.left_at IS NULL
  ) m ON true
  WHERE t.activity_id=aid AND (
    a.registration_mode <> 'TEAM' OR
    (t.status IN ('CONFIRMED','GRACE','WAITLISTED') AND (m.leaders <> 1 OR m.n > a.team_size_max)) OR
    (t.status NOT IN ('CONFIRMED','GRACE','WAITLISTED') AND m.n <> 0) OR
    (t.status='CONFIRMED' AND m.n < a.team_size_min AND NOT EXISTS (
      SELECT 1 FROM team_registration_events e WHERE e.id=t.minimum_size_waiver_event_id
      AND e.team_id=t.id AND e.is_administrative_override AND length(btrim(e.reason))>0))
  ) LIMIT 1;
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'Invalid final team state' USING ERRCODE='23514', CONSTRAINT='ck_team_final_state'; END IF;
  IF EXISTS (SELECT 1 FROM activities a WHERE a.id=aid AND (
    (a.max_teams IS NOT NULL AND a.max_teams < (SELECT count(*) FROM activity_teams t WHERE t.activity_id=aid AND t.status IN ('CONFIRMED','GRACE'))) OR
    (a.max_waitlisted_teams IS NOT NULL AND a.max_waitlisted_teams < (SELECT count(*) FROM activity_teams t WHERE t.activity_id=aid AND t.status='WAITLISTED'))
  )) THEN RAISE EXCEPTION 'Team capacity exceeded' USING ERRCODE='23514', CONSTRAINT='ck_team_capacity'; END IF;
  RETURN NULL;
END $$
"""
PREVIOUS_ACTIVITIES_TRIGGER_SQL = "CREATE CONSTRAINT TRIGGER team_invariants_activities AFTER INSERT OR UPDATE OR DELETE ON activities DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_team_invariants()"


def _replace_activities_triggers(*create_statements):
    op.execute('DROP TRIGGER IF EXISTS team_invariants_activities ON activities')
    op.execute('DROP TRIGGER IF EXISTS team_invariants_activities_delete ON activities')
    for statement in create_statements:
        op.execute(statement)


def upgrade():
    op.execute(TEAM_INVARIANTS_SQL)
    _replace_activities_triggers(ACTIVITIES_TRIGGER_SQL, ACTIVITIES_DELETE_TRIGGER_SQL)
    op.execute('ALTER TABLE team_registration_events DROP CONSTRAINT ck_team_event_admin_reason')
    op.execute(r"""ALTER TABLE team_registration_events ADD CONSTRAINT ck_team_event_admin_reason
        CHECK (NOT is_administrative_override OR length(btrim(reason, E' \t\n\r')) > 0 AND reason IS NOT NULL)""")


def downgrade():
    op.execute(PREVIOUS_TEAM_INVARIANTS_SQL)
    _replace_activities_triggers(PREVIOUS_ACTIVITIES_TRIGGER_SQL)
    op.execute('ALTER TABLE team_registration_events DROP CONSTRAINT ck_team_event_admin_reason')
    op.execute("ALTER TABLE team_registration_events ADD CONSTRAINT ck_team_event_admin_reason "
               "CHECK (NOT is_administrative_override OR length(btrim(reason)) > 0 AND reason IS NOT NULL)")
