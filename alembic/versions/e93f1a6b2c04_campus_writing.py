"""Campus writing foundation.

Revision ID: e93f1a6b2c04
Revises: d41c82f790ab
"""
from alembic import op
import sqlalchemy as sa

revision = "e93f1a6b2c04"
down_revision = "d41c82f790ab"
branch_labels = None
depends_on = None


def fk(name, target, *, nullable=False, pk=False, string=False, ondelete="RESTRICT"):
    return sa.Column(name, sa.String() if string else sa.Integer(),
                     sa.ForeignKey(target, ondelete=ondelete), nullable=nullable, primary_key=pk)


def ts(name, *, nullable=False):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable,
                     server_default=None if nullable else sa.text("now()"))


def txt(name, default="", *, nullable=False):
    return sa.Column(name, sa.Text(), nullable=nullable,
                     server_default=None if nullable else sa.text("'" + default + "'"))


def pk():
    return sa.Column("id", sa.Integer(), primary_key=True, nullable=False)


def upgrade():
    op.create_table("posts", pk(), fk("student_id", "students.id"), txt("title"), txt("body"),
        txt("status", "DRAFT"), sa.Column("is_anonymous", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        ts("published_at", nullable=True), sa.Column("published_date", sa.Date(), nullable=True),
        *[sa.Column(n, sa.Integer(), nullable=False, server_default=sa.text("0")) for n in ("like_count", "read_count", "comment_count")],
        ts("created_at"), ts("updated_at"), ts("edited_at", nullable=True), ts("deleted_at", nullable=True),
        ts("hidden_at", nullable=True), fk("hidden_by_admin_id", "users.id", string=True, nullable=True),
        txt("hidden_reason", nullable=True), sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.UniqueConstraint("student_id", "published_date", name="uq_writing_posts_student_day"),
        sa.CheckConstraint("status IN ('DRAFT','PUBLISHED')", name="ck_writing_posts_status"),
        sa.CheckConstraint("(status='DRAFT' AND published_at IS NULL AND published_date IS NULL) OR (status='PUBLISHED' AND published_at IS NOT NULL AND published_date IS NOT NULL)", name="ck_writing_posts_publication"),
        sa.CheckConstraint("published_date = (published_at AT TIME ZONE 'UTC')::date", name="ck_writing_posts_utc_date"),
        sa.CheckConstraint("like_count >= 0 AND read_count >= 0 AND comment_count >= 0", name="ck_writing_posts_counts"),
        sa.CheckConstraint("version > 0", name="ck_writing_posts_version"),
        sa.CheckConstraint("(hidden_at IS NULL AND hidden_by_admin_id IS NULL AND hidden_reason IS NULL) OR (hidden_at IS NOT NULL AND hidden_by_admin_id IS NOT NULL AND hidden_reason IS NOT NULL)", name="ck_writing_posts_hidden"))
    visible = "status='PUBLISHED' AND deleted_at IS NULL AND hidden_at IS NULL"
    op.create_index("ix_writing_posts_feed", "posts", [sa.text("published_at DESC"), sa.text("id DESC")], postgresql_where=sa.text(visible))
    op.create_index("ix_writing_posts_author", "posts", ["student_id", sa.text("published_at DESC"), sa.text("id DESC")], postgresql_where=sa.text(visible + " AND is_anonymous=false"))
    op.create_index("ix_writing_posts_owner", "posts", ["student_id", sa.text("created_at DESC"), sa.text("id DESC")])
    op.create_index("ix_writing_posts_hidden", "posts", [sa.text("hidden_at DESC"), sa.text("id DESC")], postgresql_where=sa.text("status='PUBLISHED' AND hidden_at IS NOT NULL"))
    op.create_table("post_activities", fk("post_id", "posts.id", pk=True), fk("activity_id", "activities.id", pk=True))
    op.create_index("ix_writing_post_activities_activity", "post_activities", ["activity_id", "post_id"])
    op.create_table("post_likes", fk("post_id", "posts.id", pk=True), fk("student_id", "students.id", pk=True), ts("created_at"))
    op.create_table("post_reads", fk("post_id", "posts.id", pk=True), fk("reader_id", "users.id", string=True, pk=True), ts("created_at"))
    op.create_table("comments", pk(), fk("post_id", "posts.id"), fk("student_id", "students.id"),
        sa.Column("parent_id", sa.Integer(), nullable=True), txt("body"), ts("created_at"), ts("deleted_at", nullable=True),
        ts("author_hidden_at", nullable=True), ts("admin_hidden_at", nullable=True),
        fk("admin_hidden_by", "users.id", string=True, nullable=True), txt("admin_hidden_reason", nullable=True),
        sa.UniqueConstraint("id", "post_id", name="uq_writing_comments_id_post"),
        sa.ForeignKeyConstraint(["parent_id", "post_id"], ["comments.id", "comments.post_id"], ondelete="RESTRICT", name="fk_writing_comments_parent_post"),
        sa.CheckConstraint("parent_id IS NULL OR parent_id <> id", name="ck_writing_comments_not_self"),
        sa.CheckConstraint("(admin_hidden_at IS NULL AND admin_hidden_by IS NULL AND admin_hidden_reason IS NULL) OR (admin_hidden_at IS NOT NULL AND admin_hidden_by IS NOT NULL AND admin_hidden_reason IS NOT NULL)", name="ck_writing_comments_admin_hidden"))
    op.create_index("ix_writing_comments_thread", "comments", ["post_id", "parent_id", "created_at", "id"])
    op.create_table("collections", pk(), fk("student_id", "students.id"), txt("name"), txt("name_key"), txt("description"),
        ts("created_at"), ts("updated_at"), ts("deleted_at", nullable=True),
        sa.UniqueConstraint("student_id", "name_key", name="uq_writing_collections_student_name"))
    op.create_index("ix_writing_collections_owner", "collections", ["student_id", sa.text("created_at DESC"), sa.text("id DESC")])
    op.create_table("collection_posts", fk("collection_id", "collections.id", pk=True, ondelete="CASCADE"),
        fk("post_id", "posts.id", pk=True), sa.Column("position", sa.Integer(), nullable=True), ts("created_at"),
        sa.CheckConstraint("position IS NULL OR position >= 0", name="ck_writing_collection_posts_position"))
    op.create_index("ix_writing_collection_posts_order", "collection_posts", ["collection_id", sa.text("position ASC NULLS LAST"), "post_id"])
    op.create_table("reports", pk(), fk("reporter_id", "users.id", string=True),
        fk("post_id", "posts.id", nullable=True), fk("comment_id", "comments.id", nullable=True),
        txt("category", "OTHER"), txt("details"), txt("status", "OPEN"), ts("created_at"),
        ts("resolved_at", nullable=True), fk("resolved_by_admin_id", "users.id", string=True, nullable=True),
        txt("resolution", nullable=True), txt("resolution_reason", nullable=True),
        sa.CheckConstraint("(post_id IS NOT NULL AND comment_id IS NULL) OR (post_id IS NULL AND comment_id IS NOT NULL)", name="ck_writing_reports_target"),
        sa.CheckConstraint("category IN ('SPAM','HARASSMENT','INAPPROPRIATE','OTHER')", name="ck_writing_reports_category"),
        sa.CheckConstraint("status IN ('OPEN','RESOLVED')", name="ck_writing_reports_status"),
        sa.CheckConstraint("(status='OPEN' AND resolved_at IS NULL AND resolved_by_admin_id IS NULL AND resolution IS NULL AND resolution_reason IS NULL) OR (status='RESOLVED' AND resolved_at IS NOT NULL AND resolved_by_admin_id IS NOT NULL AND resolution IS NOT NULL AND resolution IN ('ACTION_TAKEN','NO_ACTION') AND resolution_reason IS NOT NULL)", name="ck_writing_reports_resolution"))
    op.create_index("uq_writing_reports_reporter_post", "reports", ["reporter_id", "post_id"], unique=True, postgresql_where=sa.text("post_id IS NOT NULL"))
    op.create_index("uq_writing_reports_reporter_comment", "reports", ["reporter_id", "comment_id"], unique=True, postgresql_where=sa.text("comment_id IS NOT NULL"))
    op.create_index("ix_writing_reports_queue", "reports", ["status", sa.text("created_at DESC"), sa.text("id DESC")])
    op.create_table("admin_audit_log", pk(), fk("admin_id", "users.id", string=True), txt("action"), txt("target_type"),
        sa.Column("target_id", sa.Integer(), nullable=False), txt("reason"), ts("created_at"),
        sa.CheckConstraint("action IN ('REVEAL_POST_AUTHOR','HIDE_POST','RESTORE_POST','HIDE_COMMENT','RESTORE_COMMENT','RESOLVE_REPORT')", name="ck_writing_audit_action"),
        sa.CheckConstraint("target_type IN ('POST','COMMENT','REPORT')", name="ck_writing_audit_target"))
    op.create_index("ix_writing_audit_created", "admin_audit_log", [sa.text("created_at DESC"), sa.text("id DESC")])
    op.create_index("ix_writing_audit_target", "admin_audit_log", ["target_type", "target_id", sa.text("created_at DESC"), sa.text("id DESC")])


def downgrade():
    for table in ("admin_audit_log", "reports", "collection_posts", "collections", "comments",
                  "post_reads", "post_likes", "post_activities", "posts"):
        op.drop_table(table)
