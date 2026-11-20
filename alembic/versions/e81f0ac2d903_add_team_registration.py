"""Add synchronous team registration, history, audit, retries and DB backstops.

Revision ID: e81f0ac2d903
Revises: b8c4f2d9a6e1
"""
from alembic import op

revision = 'e81f0ac2d903'
down_revision = 'b8c4f2d9a6e1'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE activities ADD COLUMN registration_mode VARCHAR(10) DEFAULT 'INDIVIDUAL' NOT NULL")
    op.execute('ALTER TABLE activities ADD COLUMN team_size_min INTEGER')
    op.execute('ALTER TABLE activities ADD COLUMN team_size_max INTEGER')
    op.execute('ALTER TABLE activities ADD COLUMN max_teams INTEGER')
    op.execute('ALTER TABLE activities ADD COLUMN max_waitlisted_teams INTEGER')
    op.execute('ALTER TABLE activities ADD COLUMN team_grace_seconds INTEGER')
    op.execute('ALTER TABLE activities ADD COLUMN team_boundary_resolved_at TIMESTAMP WITH TIME ZONE')
    op.execute('ALTER TABLE activities ADD COLUMN team_boundary_effective_at TIMESTAMP WITH TIME ZONE')
    op.execute('ALTER TABLE activities ADD CONSTRAINT ck_activity_team_capacity CHECK ((max_teams IS NULL OR max_teams > 0) AND (max_waitlisted_teams IS NULL OR (max_waitlisted_teams > 0 AND has_waitlist)))')
    op.execute("ALTER TABLE activities ADD CONSTRAINT ck_activity_registration_mode CHECK (registration_mode IN ('INDIVIDUAL','TEAM'))")
    op.execute("ALTER TABLE activities ADD CONSTRAINT ck_activity_team_settings CHECK ((registration_mode = 'INDIVIDUAL' AND team_size_min IS NULL AND team_size_max IS NULL AND max_teams IS NULL AND max_waitlisted_teams IS NULL AND team_grace_seconds IS NULL AND team_boundary_resolved_at IS NULL AND team_boundary_effective_at IS NULL) OR (registration_mode = 'TEAM' AND team_size_min > 0 AND team_size_min IS NOT NULL AND team_size_max >= team_size_min AND team_size_max IS NOT NULL AND team_grace_seconds > 0 AND team_grace_seconds IS NOT NULL AND max_participants IS NULL AND waitlist_max IS NULL))")
    op.execute('CREATE SEQUENCE team_waitlist_sequence')
    op.execute("\nCREATE TABLE activity_teams (\n\tid SERIAL NOT NULL, \n\tactivity_id INTEGER NOT NULL, \n\tname VARCHAR(100) NOT NULL, \n\tleader_student_id INTEGER NOT NULL, \n\tstatus VARCHAR(20) NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tconfirmed_at TIMESTAMP WITH TIME ZONE, \n\twaitlist_sequence INTEGER, \n\twaitlisted_at TIMESTAMP WITH TIME ZONE, \n\tgrace_started_at TIMESTAMP WITH TIME ZONE, \n\tgrace_expires_at TIMESTAMP WITH TIME ZONE, \n\tended_at TIMESTAMP WITH TIME ZONE, \n\tend_reason VARCHAR, \n\tminimum_size_waiver_event_id VARCHAR, \n\tversion INTEGER NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_team_id_activity UNIQUE (id, activity_id), \n\tCONSTRAINT uq_team_queue_sequence UNIQUE (activity_id, waitlist_sequence), \n\tCONSTRAINT ck_team_status CHECK (status IN ('CONFIRMED','GRACE','WAITLISTED','WITHDRAWN','CANCELLED','EXPIRED')), \n\tCONSTRAINT ck_team_name_version CHECK (version > 0 AND length(btrim(name)) BETWEEN 1 AND 100), \n\tCONSTRAINT ck_team_waiting_sequence CHECK (status <> 'WAITLISTED' OR waitlist_sequence IS NOT NULL), \n\tCONSTRAINT ck_team_grace CHECK (status <> 'GRACE' OR (grace_started_at IS NOT NULL AND grace_expires_at IS NOT NULL AND grace_expires_at > grace_started_at)), \n\tFOREIGN KEY(activity_id) REFERENCES activities (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(leader_student_id) REFERENCES students (id) ON DELETE RESTRICT\n)\n\n")
    op.execute('CREATE INDEX idx_team_activity_queue ON activity_teams (activity_id, status, waitlist_sequence)')
    op.execute('CREATE INDEX idx_team_activity_status ON activity_teams (activity_id, status)')
    op.execute("CREATE INDEX idx_team_due_grace ON activity_teams (grace_expires_at) WHERE status = 'GRACE'")
    op.execute('\nCREATE TABLE activity_team_memberships (\n\tid SERIAL NOT NULL, \n\tactivity_id INTEGER NOT NULL, \n\tteam_id INTEGER NOT NULL, \n\tstudent_id INTEGER NOT NULL, \n\tjoined_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tleft_at TIMESTAMP WITH TIME ZONE, \n\tdeparture_kind VARCHAR, \n\tadded_by_user_id VARCHAR, \n\tremoved_by_user_id VARCHAR, \n\tPRIMARY KEY (id), \n\tCONSTRAINT fk_membership_team_activity FOREIGN KEY(team_id, activity_id) REFERENCES activity_teams (id, activity_id) ON DELETE RESTRICT, \n\tCONSTRAINT ck_membership_dates CHECK (left_at IS NULL OR left_at >= joined_at), \n\tCONSTRAINT ck_membership_departure CHECK ((left_at IS NULL AND departure_kind IS NULL) OR (left_at IS NOT NULL AND departure_kind IS NOT NULL)), \n\tFOREIGN KEY(activity_id) REFERENCES activities (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(student_id) REFERENCES students (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(added_by_user_id) REFERENCES users (id) ON DELETE SET NULL, \n\tFOREIGN KEY(removed_by_user_id) REFERENCES users (id) ON DELETE SET NULL\n)\n\n')
    op.execute('CREATE INDEX idx_team_memberships_team ON activity_team_memberships (team_id, left_at)')
    op.execute('CREATE UNIQUE INDEX uq_active_team_student ON activity_team_memberships (activity_id, student_id) WHERE left_at IS NULL')
    op.execute('\nCREATE TABLE team_registration_events (\n\tid VARCHAR NOT NULL, \n\tactivity_id INTEGER NOT NULL, \n\tteam_id INTEGER, \n\tevent_type VARCHAR NOT NULL, \n\tactor_user_id VARCHAR, \n\tactor_snapshot JSONB NOT NULL, \n\taffected_student_ids JSONB NOT NULL, \n\tbefore_state JSONB NOT NULL, \n\tafter_state JSONB NOT NULL, \n\treason VARCHAR, \n\teffective_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\trecorded_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\trequest_id VARCHAR, \n\tis_administrative_override BOOLEAN NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT fk_event_team_activity FOREIGN KEY(team_id, activity_id) REFERENCES activity_teams (id, activity_id) ON DELETE RESTRICT, \n\tCONSTRAINT ck_team_event_admin_reason CHECK (NOT is_administrative_override OR length(btrim(reason)) > 0 AND reason IS NOT NULL), \n\tFOREIGN KEY(activity_id) REFERENCES activities (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(actor_user_id) REFERENCES users (id) ON DELETE SET NULL\n)\n\n')
    op.execute('CREATE INDEX idx_team_events_activity_team ON team_registration_events (activity_id, team_id, recorded_at)')
    op.execute('\nCREATE TABLE team_registration_requests (\n\tid SERIAL NOT NULL, \n\tactor_user_id VARCHAR NOT NULL, \n\tactivity_id INTEGER NOT NULL, \n\tidempotency_key VARCHAR(200) NOT NULL, \n\trequest_hash VARCHAR(64) NOT NULL, \n\tresponse JSONB NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_team_request_key UNIQUE (actor_user_id, activity_id, idempotency_key), \n\tFOREIGN KEY(actor_user_id) REFERENCES users (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(activity_id) REFERENCES activities (id) ON DELETE RESTRICT\n)\n\n')
    op.execute('ALTER TABLE activity_teams ADD CONSTRAINT fk_team_waiver_event FOREIGN KEY(minimum_size_waiver_event_id) REFERENCES team_registration_events (id) ON DELETE RESTRICT')
    op.execute('ALTER TABLE activity_registrations ADD COLUMN team_id INTEGER')
    op.execute('CREATE INDEX ix_activity_registrations_team_id ON activity_registrations(team_id)')
    op.execute('ALTER TABLE activity_registrations ADD CONSTRAINT fk_registration_team_activity FOREIGN KEY(team_id, activity_id) REFERENCES activity_teams (id, activity_id) ON DELETE RESTRICT')
    op.execute("\nCREATE OR REPLACE FUNCTION check_team_invariants() RETURNS trigger LANGUAGE plpgsql AS $$\nDECLARE aid integer; bad integer;\nBEGIN\n  IF TG_TABLE_NAME = 'activities' THEN aid := COALESCE(NEW.id, OLD.id);\n  ELSE aid := COALESCE(NEW.activity_id, OLD.activity_id); END IF;\n  PERFORM 1 FROM activities WHERE id = aid FOR UPDATE;\n  SELECT t.id INTO bad FROM activity_teams t JOIN activities a ON a.id=t.activity_id\n  LEFT JOIN LATERAL (\n    SELECT count(*) n, count(*) FILTER (WHERE m.student_id=t.leader_student_id) leaders\n    FROM activity_team_memberships m WHERE m.team_id=t.id AND m.left_at IS NULL\n  ) m ON true\n  WHERE t.activity_id=aid AND (\n    a.registration_mode <> 'TEAM' OR\n    (t.status IN ('CONFIRMED','GRACE','WAITLISTED') AND (m.leaders <> 1 OR m.n > a.team_size_max)) OR\n    (t.status NOT IN ('CONFIRMED','GRACE','WAITLISTED') AND m.n <> 0) OR\n    (t.status='CONFIRMED' AND m.n < a.team_size_min AND NOT EXISTS (\n      SELECT 1 FROM team_registration_events e WHERE e.id=t.minimum_size_waiver_event_id\n      AND e.team_id=t.id AND e.is_administrative_override AND length(btrim(e.reason, E' \\t\\n\\r'))>0))\n  ) LIMIT 1;\n  IF bad IS NOT NULL THEN RAISE EXCEPTION 'Invalid final team state' USING ERRCODE='23514', CONSTRAINT='ck_team_final_state'; END IF;\n  IF EXISTS (SELECT 1 FROM activities a WHERE a.id=aid AND (\n    (a.max_teams IS NOT NULL AND a.max_teams < (SELECT count(*) FROM activity_teams t WHERE t.activity_id=aid AND t.status IN ('CONFIRMED','GRACE'))) OR\n    (a.max_waitlisted_teams IS NOT NULL AND a.max_waitlisted_teams < (SELECT count(*) FROM activity_teams t WHERE t.activity_id=aid AND t.status='WAITLISTED'))\n  )) THEN RAISE EXCEPTION 'Team capacity exceeded' USING ERRCODE='23514', CONSTRAINT='ck_team_capacity'; END IF;\n  RETURN NULL;\nEND $$\n")
    op.execute("\nCREATE OR REPLACE FUNCTION protect_team_audit() RETURNS trigger LANGUAGE plpgsql AS $$\nBEGIN\n  IF TG_OP = 'UPDATE' THEN\n    IF OLD.actor_user_id IS NOT NULL AND NEW.actor_user_id IS NULL AND\n       (to_jsonb(NEW)-'actor_user_id') = (to_jsonb(OLD)-'actor_user_id') THEN RETURN NEW; END IF;\n  END IF;\n  RAISE EXCEPTION 'Team audit is append-only' USING ERRCODE='23514';\nEND $$\n")
    op.execute('CREATE CONSTRAINT TRIGGER team_invariants_activity_teams AFTER INSERT OR UPDATE OR DELETE ON activity_teams DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_team_invariants()')
    op.execute('CREATE CONSTRAINT TRIGGER team_invariants_activity_team_memberships AFTER INSERT OR UPDATE OR DELETE ON activity_team_memberships DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_team_invariants()')
    op.execute("CREATE CONSTRAINT TRIGGER team_invariants_activities AFTER INSERT OR UPDATE ON activities DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.registration_mode = 'TEAM') EXECUTE FUNCTION check_team_invariants()")
    op.execute("CREATE CONSTRAINT TRIGGER team_invariants_activities_delete AFTER DELETE ON activities DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (OLD.registration_mode = 'TEAM') EXECUTE FUNCTION check_team_invariants()")
    op.execute('CREATE TRIGGER team_audit_append_only BEFORE UPDATE OR DELETE ON team_registration_events FOR EACH ROW EXECUTE FUNCTION protect_team_audit()')


def downgrade():
    # History cannot safely be discarded by a routine rollback.
    op.execute("DO $$ BEGIN IF EXISTS (SELECT 1 FROM activity_teams) OR EXISTS (SELECT 1 FROM activity_team_memberships) OR EXISTS (SELECT 1 FROM team_registration_events) OR EXISTS (SELECT 1 FROM team_registration_requests) OR EXISTS (SELECT 1 FROM activities WHERE registration_mode='TEAM') THEN RAISE EXCEPTION 'Retain team schema and use mode-aware binaries; reconcile team history before downgrade'; END IF; END $$")
    op.execute('DROP TRIGGER team_invariants_activity_teams ON activity_teams')
    op.execute('DROP TRIGGER team_invariants_activity_team_memberships ON activity_team_memberships')
    op.execute('DROP TRIGGER team_invariants_activities ON activities')
    op.execute('DROP TRIGGER team_invariants_activities_delete ON activities')
    op.execute('DROP FUNCTION check_team_invariants()')
    op.execute('ALTER TABLE activity_registrations DROP COLUMN team_id')
    op.execute('ALTER TABLE activity_teams DROP CONSTRAINT fk_team_waiver_event')
    op.execute('DROP TABLE team_registration_requests')
    op.execute('DROP TABLE team_registration_events')
    op.execute('DROP TABLE activity_team_memberships')
    op.execute('DROP TABLE activity_teams')
    op.execute('DROP FUNCTION protect_team_audit()')
    op.execute('DROP SEQUENCE team_waitlist_sequence')
    op.execute('ALTER TABLE activities DROP CONSTRAINT ck_activity_registration_mode')
    op.execute('ALTER TABLE activities DROP CONSTRAINT ck_activity_team_settings')
    op.execute('ALTER TABLE activities DROP CONSTRAINT ck_activity_team_capacity')
    op.execute('ALTER TABLE activities DROP COLUMN team_boundary_effective_at')
    op.execute('ALTER TABLE activities DROP COLUMN team_boundary_resolved_at')
    op.execute('ALTER TABLE activities DROP COLUMN team_grace_seconds')
    op.execute('ALTER TABLE activities DROP COLUMN max_waitlisted_teams')
    op.execute('ALTER TABLE activities DROP COLUMN max_teams')
    op.execute('ALTER TABLE activities DROP COLUMN team_size_max')
    op.execute('ALTER TABLE activities DROP COLUMN team_size_min')
    op.execute('ALTER TABLE activities DROP COLUMN registration_mode')
