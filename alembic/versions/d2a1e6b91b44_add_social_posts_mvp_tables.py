"""add social posts mvp tables

Revision ID: d2a1e6b91b44
Revises: a901ae9e05e1
Create Date: 2026-04-13 10:30:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "d2a1e6b91b44"
down_revision: Union[str, Sequence[str], None] = "a901ae9e05e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


post_type_enum = postgresql.ENUM("NOTICE", "RECAP", "BLOG", name="posttype", create_type=False)
post_status_enum = postgresql.ENUM("DRAFT", "PUBLISHED", "ARCHIVED", name="poststatus", create_type=False)


def upgrade() -> None:
    """Upgrade schema."""
    # Guard enum creation to handle partially-applied environments where the type already exists.
    op.execute(
        """
        DO $$
        BEGIN
            CREATE TYPE posttype AS ENUM ('NOTICE', 'RECAP', 'BLOG');
        EXCEPTION
            WHEN duplicate_object THEN NULL;
        END $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            CREATE TYPE poststatus AS ENUM ('DRAFT', 'PUBLISHED', 'ARCHIVED');
        EXCEPTION
            WHEN duplicate_object THEN NULL;
        END $$;
        """
    )

    op.create_table(
        "posts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("author_user_id", sa.String(), nullable=False),
        sa.Column("updated_by_user_id", sa.String(), nullable=True),
        sa.Column("organization_id", sa.Integer(), nullable=True),
        sa.Column("post_type", post_type_enum, nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("summary", sa.String(length=500), nullable=True),
        sa.Column("content", sa.String(), nullable=False),
        sa.Column("cover_image_url", sa.String(length=500), nullable=True),
        sa.Column("status", post_status_enum, nullable=False, server_default=sa.text("'DRAFT'")),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["author_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index(op.f("ix_posts_author_user_id"), "posts", ["author_user_id"], unique=False)
    op.create_index(op.f("ix_posts_organization_id"), "posts", ["organization_id"], unique=False)
    op.create_index(op.f("ix_posts_post_type"), "posts", ["post_type"], unique=False)
    op.create_index(op.f("ix_posts_status"), "posts", ["status"], unique=False)
    op.create_index("idx_posts_status_created", "posts", ["status", "created_at"], unique=False)
    op.create_index("idx_posts_status_published", "posts", ["status", "published_at"], unique=False)
    op.create_index(
        "idx_posts_org_status_created",
        "posts",
        ["organization_id", "status", "created_at"],
        unique=False,
    )
    op.create_index("idx_posts_post_type", "posts", ["post_type"], unique=False)

    op.create_table(
        "post_activity_tags",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["post_id"], ["posts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("post_id", "activity_id", name="uq_post_activity_tag"),
    )

    op.create_index("idx_post_activity_tags_post", "post_activity_tags", ["post_id"], unique=False)
    op.create_index("idx_post_activity_tags_activity", "post_activity_tags", ["activity_id"], unique=False)

    op.create_table(
        "post_likes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["post_id"], ["posts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("post_id", "user_id", name="uq_post_like_user"),
    )

    op.create_index("idx_post_likes_post_created", "post_likes", ["post_id", "created_at"], unique=False)
    op.create_index("idx_post_likes_user_created", "post_likes", ["user_id", "created_at"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("idx_post_likes_user_created", table_name="post_likes")
    op.drop_index("idx_post_likes_post_created", table_name="post_likes")
    op.drop_table("post_likes")

    op.drop_index("idx_post_activity_tags_activity", table_name="post_activity_tags")
    op.drop_index("idx_post_activity_tags_post", table_name="post_activity_tags")
    op.drop_table("post_activity_tags")

    op.drop_index("idx_posts_post_type", table_name="posts")
    op.drop_index("idx_posts_org_status_created", table_name="posts")
    op.drop_index("idx_posts_status_published", table_name="posts")
    op.drop_index("idx_posts_status_created", table_name="posts")
    op.drop_index(op.f("ix_posts_status"), table_name="posts")
    op.drop_index(op.f("ix_posts_post_type"), table_name="posts")
    op.drop_index(op.f("ix_posts_organization_id"), table_name="posts")
    op.drop_index(op.f("ix_posts_author_user_id"), table_name="posts")
    op.drop_table("posts")

    op.execute("DROP TYPE IF EXISTS poststatus")
    op.execute("DROP TYPE IF EXISTS posttype")
