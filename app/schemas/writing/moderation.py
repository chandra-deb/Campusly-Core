"""Privileged inspections stay masked; reveal has its own response type."""
from typing import Literal
from pydantic import StrictStr
from app.schemas.writing.common import WritingDTO, PositiveId, NonNegativeInt, UTCDateTime
from app.schemas.writing.posts import PublicPostDetail
from app.schemas.writing.comments import CommentResponse

ReportCategory = Literal["SPAM", "HARASSMENT", "INAPPROPRIATE", "OTHER"]
ReportStatus = Literal["OPEN", "RESOLVED"]
ReportResolution = Literal["ACTION_TAKEN", "NO_ACTION"]
TargetType = Literal["POST", "COMMENT", "REPORT"]
AuditAction = Literal["REVEAL_POST_AUTHOR", "HIDE_POST", "RESTORE_POST", "HIDE_COMMENT", "RESTORE_COMMENT", "RESOLVE_REPORT"]


class CreateReportRequest(WritingDTO):
    category: Literal["SPAM", "HARASSMENT", "INAPPROPRIATE", "OTHER"]
    details: StrictStr = ""


class ReasonRequest(WritingDTO):
    reason: StrictStr


class ResolveReportRequest(ReasonRequest):
    resolution: ReportResolution


class ReportReceipt(WritingDTO):
    report_id: PositiveId
    status: ReportStatus


class ResolvedReportReceipt(ReportReceipt):
    resolution: ReportResolution


class ReportTarget(WritingDTO):
    type: Literal["POST", "COMMENT"]
    id: PositiveId
    post_id: PositiveId


class ReportSummary(WritingDTO):
    id: PositiveId
    category: Literal["SPAM", "HARASSMENT", "INAPPROPRIATE", "OTHER"]
    details: str
    status: ReportStatus
    target: ReportTarget
    created_at: UTCDateTime
    resolved_at: UTCDateTime | None
    resolution: ReportResolution | None
    resolution_reason: str | None


class PostModeration(WritingDTO):
    hidden_at: UTCDateTime | None
    hidden_by_admin_id: str | None
    hidden_reason: str | None
    deleted_at: UTCDateTime | None
    can_hide: bool
    can_restore: bool
    can_reveal: bool


class CommentModeration(WritingDTO):
    deleted_at: UTCDateTime | None
    author_hidden_at: UTCDateTime | None
    admin_hidden_at: UTCDateTime | None
    admin_hidden_by: str | None
    admin_hidden_reason: str | None
    can_hide: bool
    can_restore: bool


class AdminPostInspection(WritingDTO):
    content: PublicPostDetail
    moderation: PostModeration


class AdminCommentInspection(WritingDTO):
    content: CommentResponse
    moderation: CommentModeration


class ReportDetail(ReportSummary):
    inspection: AdminPostInspection | AdminCommentInspection
    resolved_by_admin_id: str | None


class PostVisibilityResponse(WritingDTO):
    post_id: PositiveId
    hidden: bool
    hidden_at: UTCDateTime | None


class CommentVisibilityResponse(WritingDTO):
    comment_id: PositiveId
    admin_hidden: bool
    comment_count: NonNegativeInt


class RevealedAuthor(WritingDTO):
    student_id: PositiveId
    user_id: str
    name: str


class RevealAuthorResponse(WritingDTO):
    post_id: PositiveId
    author: RevealedAuthor
    audit_id: PositiveId
    revealed_at: UTCDateTime


class AuditLogResponse(WritingDTO):
    id: PositiveId
    admin_id: str
    action: AuditAction
    target_type: TargetType
    target_id: PositiveId
    reason: str
    created_at: UTCDateTime
