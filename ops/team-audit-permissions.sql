-- OPTIONAL: only for split-role deployments where the API/worker role is different
-- from the role that runs migrations. If the same role does both (the default in
-- docker-compose: POSTGRES_USER creates the DB, runs migrations and runs the app),
-- it already owns the tables/sequences created by migrations and needs no grants.
-- Apply as the migration/table owner with psql -v runtime_role=your_api_role.
-- Never run the application as a superuser.
REVOKE ALL PRIVILEGES ON TABLE team_registration_events FROM PUBLIC;
REVOKE ALL PRIVILEGES ON TABLE team_registration_events FROM :"runtime_role";
GRANT SELECT, INSERT ON TABLE team_registration_events TO :"runtime_role";
GRANT USAGE, SELECT ON SEQUENCE team_registration_event_sequence TO :"runtime_role";

-- Normal team operations append/update lifecycle state but never erase history.
-- Existing user/org/activity/projection tables retain their normal app grants.
REVOKE DELETE, TRUNCATE ON TABLE activity_teams, activity_team_memberships, team_registration_requests FROM PUBLIC;
REVOKE DELETE, TRUNCATE ON TABLE activity_teams, activity_team_memberships, team_registration_requests FROM :"runtime_role";
GRANT SELECT, INSERT, UPDATE ON TABLE activity_teams, activity_team_memberships TO :"runtime_role";
GRANT SELECT, INSERT ON TABLE team_registration_requests TO :"runtime_role";
GRANT USAGE, SELECT ON SEQUENCE activity_teams_id_seq, activity_team_memberships_id_seq,
    team_registration_requests_id_seq, team_waitlist_sequence TO :"runtime_role";
GRANT SELECT ON TABLE alembic_version TO :"runtime_role";
