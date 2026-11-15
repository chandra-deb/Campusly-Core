"""Sanitized canonical wire examples for all endpoint result families.

These are test-only data; no production fixture/bypass is imported by services.
F0 may mirror these in shared client fixtures without real author mappings.
"""
import json
from pathlib import Path

from app.schemas.writing import common, posts, comments, collections, moderation

SHARED_FIXTURE_DIR = Path(__file__).resolve().parents[2] / "docs/specs/fixtures/writing"
SHARED_NORMALIZATION = json.loads((SHARED_FIXTURE_DIR / "normalization.json").read_text())
SHARED_PRIVACY = json.loads((SHARED_FIXTURE_DIR / "privacy.json").read_text())

NOW = "2026-11-15T00:30:00Z"
NEXT = "2026-11-16T00:00:00Z"
AUTHOR = {"student_id": 7, "name": "Example Student"}
VIEWER = {"has_liked": False, "can_edit": False, "can_delete": False, "can_hide_comments": False}
COMMENT_VIEWER = {"can_delete": False, "can_hide": False, "can_restore": False}
ANONYMOUS_POST = dict(id=11, excerpt="Example plain text.", body_char_count=19,
    is_anonymous=True, author=None, activities=[], published_at=NOW, edited_at=None,
    like_count=0, read_count=0, comment_count=1, viewer=VIEWER)
POST_DETAIL = {**ANONYMOUS_POST, "body": "Example plain text.", "read_threshold_seconds": 10}
AUTHOR_REPLY = dict(id=31, post_id=11, parent_id=30, body="Example author reply.",
    author=None, author_label="AUTHOR", is_post_author=True, created_at=NOW,
    unavailable=False, reply_count=0, viewer=COMMENT_VIEWER)
TOMBSTONE = {**AUTHOR_REPLY, "id": 30, "parent_id": None, "body": None,
    "author_label": "UNAVAILABLE", "is_post_author": False, "unavailable": True, "reply_count": 1}
OWNER_DRAFT = dict(id=12, body="", body_char_count=0, status="DRAFT", is_anonymous=True,
    activity_ids=[], activities=[], created_at=NOW, updated_at=NOW, published_at=None,
    edited_at=None, hidden_at=None, hidden_reason=None, version=1, like_count=0, read_count=0,
    comment_count=0, can_publish=False, next_post_available_at=NEXT)
HIDDEN_INSPECTION = {"content": POST_DETAIL, "moderation": {"hidden_at": NOW,
    "hidden_by_admin_id": "example-admin", "hidden_reason": "A moderation reason.",
    "deleted_at": None, "can_hide": False, "can_restore": True, "can_reveal": True}}
COMMENT_INSPECTION = {"content": AUTHOR_REPLY, "moderation": {"deleted_at": None,
    "author_hidden_at": None, "admin_hidden_at": None, "admin_hidden_by": None,
    "admin_hidden_reason": None, "can_hide": True, "can_restore": False}}
COLLECTION = dict(id=9, name="Campus essays", description="", author=AUTHOR,
    visible_post_count=0, created_at=NOW, updated_at=NOW)
REPORT = dict(id=4, category="OTHER", details="", status="OPEN",
    target={"type": "POST", "id": 11, "post_id": 11}, created_at=NOW, resolved_at=None,
    resolution=None, resolution_reason=None)

# Every non-204 response family has a concrete validating example.
SUCCESS_FIXTURES = [
    (common.WritingConfig, {"enabled": False, "limits": common.WritingLimits().model_dump(), "read_chars_per_minute": 600}),
    (common.WritingState, {"server_now": NOW, "can_publish": False, "next_post_available_at": NEXT, "limits": common.WritingLimits().model_dump()}),
    (common.EligibleActivity, {"activity_id": 3, "title": "Campus activity"}),
    (posts.PublicPostSummary, ANONYMOUS_POST), (posts.PublicPostDetail, POST_DETAIL),
    (posts.OwnerPostDetail, OWNER_DRAFT),
    (posts.WritingProfile, {"author": AUTHOR, "published_post_count": 0, "collection_count": 1}),
    (posts.LikeResponse, {"post_id": 11, "has_liked": False, "like_count": 0}),
    (posts.ReadResponse, {"post_id": 11, "counted": False, "read_count": 0}),
    (comments.CommentResponse, AUTHOR_REPLY), (comments.CommentResponse, TOMBSTONE),
    (comments.HiddenCommentResponse, {**AUTHOR_REPLY, "author_hidden_at": NOW}),
    (comments.AuthorHideResponse, {"comment_id": 31, "author_hidden": True, "comment_count": 0}),
    (collections.CollectionResponse, COLLECTION),
    (collections.CollectionMembershipResponse, {"collection_id": 9, "post_id": 13, "position": None}),
    (moderation.ReportReceipt, {"report_id": 4, "status": "OPEN"}),
    (moderation.ResolvedReportReceipt, {"report_id": 4, "status": "RESOLVED", "resolution": "NO_ACTION"}),
    (moderation.ReportSummary, REPORT),
    (moderation.ReportDetail, {**REPORT, "inspection": HIDDEN_INSPECTION, "resolved_by_admin_id": None}),
    (moderation.AdminPostInspection, HIDDEN_INSPECTION),
    (moderation.AdminCommentInspection, COMMENT_INSPECTION),
    (moderation.PostVisibilityResponse, {"post_id": 11, "hidden": True, "hidden_at": NOW}),
    (moderation.CommentVisibilityResponse, {"comment_id": 31, "admin_hidden": True, "comment_count": 0}),
    (moderation.RevealAuthorResponse, {"post_id": 11, "author": {**AUTHOR, "user_id": "example-only"}, "audit_id": 1, "revealed_at": NOW}),
    (moderation.AuditLogResponse, {"id": 1, "admin_id": "example-admin", "action": "HIDE_POST", "target_type": "POST", "target_id": 11, "reason": "A moderation reason.", "created_at": NOW}),
    (common.Page[posts.PublicPostSummary], {"items": [ANONYMOUS_POST], "next_cursor": None, "has_more": False}),
    (common.ActivitySummary, {"activity_id": None, "title": "Activity unavailable", "unavailable": True}),
]
ERROR_FIXTURE = {"error": "Conflict Error", "message": "You have already published a post in this UTC day.",
    "details": {"code": "DAILY_POST_LIMIT_REACHED", "next_post_available_at": NEXT, "server_now": NOW}}
