"""Give team audit history an insertion order independent of UUID/timestamp ties.

Revision ID: f271a6c84e90
Revises: e81f0ac2d903
"""
from alembic import op
import sqlalchemy as sa

revision = 'f271a6c84e90'
down_revision = 'e81f0ac2d903'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('CREATE SEQUENCE team_registration_event_sequence')
    op.add_column('team_registration_events', sa.Column('event_sequence', sa.BigInteger(), nullable=True))
    # Existing timestamp ties cannot be reconstructed causally. Backfill their
    # historical order deterministically; new events receive insertion order.
    # Temporarily replace the immutable trigger inside this migration transaction.
    op.execute('ALTER TABLE team_registration_events DISABLE TRIGGER team_audit_append_only')
    op.execute('''WITH ordered AS (
        SELECT id, row_number() OVER (ORDER BY recorded_at, effective_at, id) AS ordinal
        FROM team_registration_events
    ) UPDATE team_registration_events e SET event_sequence = ordered.ordinal
      FROM ordered WHERE e.id = ordered.id''')
    op.execute('ALTER TABLE team_registration_events ENABLE TRIGGER team_audit_append_only')
    op.execute("SELECT setval('team_registration_event_sequence', GREATEST(COALESCE(max(event_sequence), 0), 1), count(*) > 0) FROM team_registration_events")
    op.alter_column('team_registration_events', 'event_sequence', nullable=False,
        server_default=sa.text("nextval('team_registration_event_sequence')"))
    op.create_unique_constraint('uq_team_event_sequence', 'team_registration_events', ['event_sequence'])
    op.create_index('idx_team_events_activity_sequence', 'team_registration_events', ['activity_id', 'event_sequence'])


def downgrade():
    op.execute("DO $$ BEGIN IF EXISTS (SELECT 1 FROM team_registration_events) THEN RAISE EXCEPTION 'Retain ordered team audit history; reconcile before downgrade'; END IF; END $$")
    op.drop_index('idx_team_events_activity_sequence', table_name='team_registration_events')
    op.drop_constraint('uq_team_event_sequence', 'team_registration_events', type_='unique')
    op.drop_column('team_registration_events', 'event_sequence')
    op.execute('DROP SEQUENCE team_registration_event_sequence')
