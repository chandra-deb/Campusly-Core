"""Record the assigning president on a room membership."""
from alembic import op
import sqlalchemy as sa

revision = "f013ac420001"
down_revision = "e732a5c89104"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chat_members", sa.Column("responder_assigned_by", sa.Integer(), sa.ForeignKey("students.id")))


def downgrade():
    op.drop_column("chat_members", "responder_assigned_by")
