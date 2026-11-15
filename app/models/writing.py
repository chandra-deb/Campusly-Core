"""Writing persistence. Foreign-key-only boundaries; no reverse relationships."""
from datetime import date, datetime, timezone
from enum import Enum

from sqlalchemy import (Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey,
                        ForeignKeyConstraint, Index, Integer, String, Text,
                        UniqueConstraint, text)
from sqlmodel import Field, SQLModel


class PostStatus(str, Enum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"


class ReportCategory(str, Enum):
    SPAM = "SPAM"
    HARASSMENT = "HARASSMENT"
    INAPPROPRIATE = "INAPPROPRIATE"
    OTHER = "OTHER"


class ReportStatus(str, Enum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class ReportResolution(str, Enum):
    ACTION_TAKEN = "ACTION_TAKEN"
    NO_ACTION = "NO_ACTION"


class AuditAction(str, Enum):
    REVEAL_POST_AUTHOR = "REVEAL_POST_AUTHOR"
    HIDE_POST = "HIDE_POST"
    RESTORE_POST = "RESTORE_POST"
    HIDE_COMMENT = "HIDE_COMMENT"
    RESTORE_COMMENT = "RESTORE_COMMENT"
    RESOLVE_REPORT = "RESOLVE_REPORT"


class TargetType(str, Enum):
    POST = "POST"
    COMMENT = "COMMENT"
    REPORT = "REPORT"


def _fk(target: str, *, string=False, nullable=False, primary_key=False, ondelete="RESTRICT"):
    return Field(default=None if nullable or primary_key else ..., sa_column=Column(
        String if string else Integer, ForeignKey(target, ondelete=ondelete),
        nullable=nullable, primary_key=primary_key))


def _timestamp(*, nullable=False):
    if nullable:
        return Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    return Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")))


def _text(default="", *, nullable=False):
    return Field(default=None if nullable else default, sa_column=Column(
        Text, nullable=nullable, server_default=None if nullable else text("'" + default + "'")))


VISIBLE_SQL = "status = 'PUBLISHED' AND deleted_at IS NULL AND hidden_at IS NULL"


class Post(SQLModel, table=True):
    __tablename__ = "posts"
    __table_args__ = (
        UniqueConstraint("student_id", "published_date", name="uq_writing_posts_student_day"),
        CheckConstraint("status IN ('DRAFT','PUBLISHED')", name="ck_writing_posts_status"),
        CheckConstraint("(status='DRAFT' AND published_at IS NULL AND published_date IS NULL) OR (status='PUBLISHED' AND published_at IS NOT NULL AND published_date IS NOT NULL)", name="ck_writing_posts_publication"),
        CheckConstraint("published_date = (published_at AT TIME ZONE 'UTC')::date", name="ck_writing_posts_utc_date"),
        CheckConstraint("like_count >= 0 AND read_count >= 0 AND comment_count >= 0", name="ck_writing_posts_counts"),
        CheckConstraint("version > 0", name="ck_writing_posts_version"),
        CheckConstraint("(hidden_at IS NULL AND hidden_by_admin_id IS NULL AND hidden_reason IS NULL) OR (hidden_at IS NOT NULL AND hidden_by_admin_id IS NOT NULL AND hidden_reason IS NOT NULL)", name="ck_writing_posts_hidden"),
        Index("ix_writing_posts_feed", text("published_at DESC"), text("id DESC"), postgresql_where=text(VISIBLE_SQL)),
        Index("ix_writing_posts_author", "student_id", text("published_at DESC"), text("id DESC"), postgresql_where=text(VISIBLE_SQL + " AND is_anonymous=false")),
        Index("ix_writing_posts_owner", "student_id", text("created_at DESC"), text("id DESC")),
        Index("ix_writing_posts_hidden", text("hidden_at DESC"), text("id DESC"), postgresql_where=text("status='PUBLISHED' AND hidden_at IS NOT NULL")),
    )
    id: int | None = Field(default=None, primary_key=True)
    student_id: int = _fk("students.id")
    body: str = _text()
    status: str = _text("DRAFT")
    is_anonymous: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, server_default=text("false")))
    published_at: datetime | None = _timestamp(nullable=True)
    published_date: date | None = Field(default=None, sa_column=Column(Date, nullable=True))
    like_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))
    read_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))
    comment_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))
    created_at: datetime = _timestamp()
    updated_at: datetime = _timestamp()
    edited_at: datetime | None = _timestamp(nullable=True)
    deleted_at: datetime | None = _timestamp(nullable=True)
    hidden_at: datetime | None = _timestamp(nullable=True)
    hidden_by_admin_id: str | None = _fk("users.id", string=True, nullable=True)
    hidden_reason: str | None = _text(nullable=True)
    version: int = Field(default=1, sa_column=Column(Integer, nullable=False, server_default=text("1")))


class PostActivity(SQLModel, table=True):
    __tablename__ = "post_activities"
    __table_args__ = (Index("ix_writing_post_activities_activity", "activity_id", "post_id"),)
    post_id: int = _fk("posts.id", primary_key=True)
    activity_id: int = _fk("activities.id", primary_key=True)


class PostLike(SQLModel, table=True):
    __tablename__ = "post_likes"
    post_id: int = _fk("posts.id", primary_key=True)
    student_id: int = _fk("students.id", primary_key=True)
    created_at: datetime = _timestamp()


class PostRead(SQLModel, table=True):
    __tablename__ = "post_reads"
    post_id: int = _fk("posts.id", primary_key=True)
    reader_id: str = _fk("users.id", string=True, primary_key=True)
    created_at: datetime = _timestamp()


class Comment(SQLModel, table=True):
    __tablename__ = "comments"
    __table_args__ = (
        UniqueConstraint("id", "post_id", name="uq_writing_comments_id_post"),
        ForeignKeyConstraint(["parent_id", "post_id"], ["comments.id", "comments.post_id"], ondelete="RESTRICT", name="fk_writing_comments_parent_post"),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="ck_writing_comments_not_self"),
        CheckConstraint("(admin_hidden_at IS NULL AND admin_hidden_by IS NULL AND admin_hidden_reason IS NULL) OR (admin_hidden_at IS NOT NULL AND admin_hidden_by IS NOT NULL AND admin_hidden_reason IS NOT NULL)", name="ck_writing_comments_admin_hidden"),
        Index("ix_writing_comments_thread", "post_id", "parent_id", "created_at", "id"),
    )
    id: int | None = Field(default=None, primary_key=True)
    post_id: int = _fk("posts.id")
    student_id: int = _fk("students.id")
    parent_id: int | None = Field(default=None)
    body: str = _text()
    created_at: datetime = _timestamp()
    deleted_at: datetime | None = _timestamp(nullable=True)
    author_hidden_at: datetime | None = _timestamp(nullable=True)
    admin_hidden_at: datetime | None = _timestamp(nullable=True)
    admin_hidden_by: str | None = _fk("users.id", string=True, nullable=True)
    admin_hidden_reason: str | None = _text(nullable=True)


class Collection(SQLModel, table=True):
    __tablename__ = "collections"
    __table_args__ = (
        UniqueConstraint("student_id", "name_key", name="uq_writing_collections_student_name"),
        Index("ix_writing_collections_owner", "student_id", text("created_at DESC"), text("id DESC")),
    )
    id: int | None = Field(default=None, primary_key=True)
    student_id: int = _fk("students.id")
    name: str = _text()
    name_key: str = _text()
    description: str = _text()
    created_at: datetime = _timestamp()
    updated_at: datetime = _timestamp()
    deleted_at: datetime | None = _timestamp(nullable=True)


class CollectionPost(SQLModel, table=True):
    __tablename__ = "collection_posts"
    __table_args__ = (
        CheckConstraint("position IS NULL OR position >= 0", name="ck_writing_collection_posts_position"),
        Index("ix_writing_collection_posts_order", "collection_id", text("position ASC NULLS LAST"), "post_id"),
    )
    collection_id: int = _fk("collections.id", primary_key=True, ondelete="CASCADE")
    post_id: int = _fk("posts.id", primary_key=True)
    position: int | None = Field(default=None)
    created_at: datetime = _timestamp()


class Report(SQLModel, table=True):
    __tablename__ = "reports"
    __table_args__ = (
        CheckConstraint("(post_id IS NOT NULL AND comment_id IS NULL) OR (post_id IS NULL AND comment_id IS NOT NULL)", name="ck_writing_reports_target"),
        CheckConstraint("category IN ('SPAM','HARASSMENT','INAPPROPRIATE','OTHER')", name="ck_writing_reports_category"),
        CheckConstraint("status IN ('OPEN','RESOLVED')", name="ck_writing_reports_status"),
        CheckConstraint("(status='OPEN' AND resolved_at IS NULL AND resolved_by_admin_id IS NULL AND resolution IS NULL AND resolution_reason IS NULL) OR (status='RESOLVED' AND resolved_at IS NOT NULL AND resolved_by_admin_id IS NOT NULL AND resolution IS NOT NULL AND resolution IN ('ACTION_TAKEN','NO_ACTION') AND resolution_reason IS NOT NULL)", name="ck_writing_reports_resolution"),
        Index("uq_writing_reports_reporter_post", "reporter_id", "post_id", unique=True, postgresql_where=text("post_id IS NOT NULL")),
        Index("uq_writing_reports_reporter_comment", "reporter_id", "comment_id", unique=True, postgresql_where=text("comment_id IS NOT NULL")),
        Index("ix_writing_reports_queue", "status", text("created_at DESC"), text("id DESC")),
    )
    id: int | None = Field(default=None, primary_key=True)
    reporter_id: str = _fk("users.id", string=True)
    post_id: int | None = _fk("posts.id", nullable=True)
    comment_id: int | None = _fk("comments.id", nullable=True)
    category: str = _text("OTHER")
    details: str = _text()
    status: str = _text("OPEN")
    created_at: datetime = _timestamp()
    resolved_at: datetime | None = _timestamp(nullable=True)
    resolved_by_admin_id: str | None = _fk("users.id", string=True, nullable=True)
    resolution: str | None = _text(nullable=True)
    resolution_reason: str | None = _text(nullable=True)


class AdminAuditLog(SQLModel, table=True):
    __tablename__ = "admin_audit_log"
    __table_args__ = (
        CheckConstraint("action IN ('REVEAL_POST_AUTHOR','HIDE_POST','RESTORE_POST','HIDE_COMMENT','RESTORE_COMMENT','RESOLVE_REPORT')", name="ck_writing_audit_action"),
        CheckConstraint("target_type IN ('POST','COMMENT','REPORT')", name="ck_writing_audit_target"),
        Index("ix_writing_audit_created", text("created_at DESC"), text("id DESC")),
        Index("ix_writing_audit_target", "target_type", "target_id", text("created_at DESC"), text("id DESC")),
    )
    id: int | None = Field(default=None, primary_key=True)
    admin_id: str = _fk("users.id", string=True)
    action: str = _text()
    target_type: str = _text()
    target_id: int
    reason: str = _text()
    created_at: datetime = _timestamp()


WRITING_TABLES = (Post.__table__, PostActivity.__table__, PostLike.__table__,
                  PostRead.__table__, Comment.__table__, Collection.__table__,
                  CollectionPost.__table__, Report.__table__, AdminAuditLog.__table__)
