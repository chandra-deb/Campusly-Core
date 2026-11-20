"""PostgreSQL backstops also installed by metadata-based disposable test schemas.

Alembic carries a frozen copy; changing this file requires an additive migration.
"""
from sqlalchemy import DDL, event
from sqlmodel import SQLModel

from app.models.activity import Activity
from app.models.team_registration import (
    ActivityTeam, ActivityTeamMembership, TeamRegistrationEvent,
)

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
AUDIT_IMMUTABLE_SQL = r"""
CREATE OR REPLACE FUNCTION protect_team_audit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF OLD.actor_user_id IS NOT NULL AND NEW.actor_user_id IS NULL AND
       (to_jsonb(NEW)-'actor_user_id') = (to_jsonb(OLD)-'actor_user_id') THEN RETURN NEW; END IF;
  END IF;
  RAISE EXCEPTION 'Team audit is append-only' USING ERRCODE='23514';
END $$
"""
CONSTRAINT_TRIGGERS = {
    "activity_teams": "CREATE CONSTRAINT TRIGGER team_invariants_activity_teams AFTER INSERT OR UPDATE OR DELETE ON activity_teams DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_team_invariants()",
    "activity_team_memberships": "CREATE CONSTRAINT TRIGGER team_invariants_activity_team_memberships AFTER INSERT OR UPDATE OR DELETE ON activity_team_memberships DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_team_invariants()",
    # PostgreSQL forbids NEW in a DELETE trigger's WHEN clause, so the activity
    # invariant is split by event: NEW for INSERT/UPDATE, OLD for DELETE.
    "activities": "CREATE CONSTRAINT TRIGGER team_invariants_activities AFTER INSERT OR UPDATE ON activities DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.registration_mode = 'TEAM') EXECUTE FUNCTION check_team_invariants()",
    "activities_delete": "CREATE CONSTRAINT TRIGGER team_invariants_activities_delete AFTER DELETE ON activities DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (OLD.registration_mode = 'TEAM') EXECUTE FUNCTION check_team_invariants()",
}
AUDIT_TRIGGER_SQL = "CREATE TRIGGER team_audit_append_only BEFORE UPDATE OR DELETE ON team_registration_events FOR EACH ROW EXECUTE FUNCTION protect_team_audit()"
TRIGGER_SQL = [*CONSTRAINT_TRIGGERS.values(), AUDIT_TRIGGER_SQL]

# Bind each statement to the table it belongs to. A metadata-wide after_create
# listener also fires for metadata.create_all(tables=subset), which broke
# unrelated subset schema creation when team tables were not part of the subset.
for statement in (TEAM_INVARIANTS_SQL, AUDIT_IMMUTABLE_SQL,
                  CONSTRAINT_TRIGGERS["activities"], CONSTRAINT_TRIGGERS["activities_delete"]):
    event.listen(Activity.__table__, "after_create", DDL(statement).execute_if(dialect="postgresql"))
event.listen(ActivityTeam.__table__, "after_create",
             DDL(CONSTRAINT_TRIGGERS["activity_teams"]).execute_if(dialect="postgresql"))
event.listen(ActivityTeamMembership.__table__, "after_create",
             DDL(CONSTRAINT_TRIGGERS["activity_team_memberships"]).execute_if(dialect="postgresql"))
event.listen(TeamRegistrationEvent.__table__, "after_create",
             DDL(AUDIT_TRIGGER_SQL).execute_if(dialect="postgresql"))
