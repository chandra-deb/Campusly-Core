"""Strict Pydantic schemas (`extra="forbid"`) and canonical hashing helpers for V2 Personal Assistant.

Conforms strictly to:
    - `campusly-ai-engine/docs/contracts/core-ai-tools-v2.md`
    - `campusly-ai-engine/docs/contracts/engine-api.md` (§5)
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import math
import re
from typing import Annotated, Any, Literal, Optional, Sequence
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import (
    AcademicLevel,
    ActivityEntryMode,
    ActivityType,
    AttendanceMode,
    Department,
    PlatformType,
)

_SIMPLE_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_VALID_DEPARTMENTS: frozenset[str] = frozenset(d.value for d in Department)

ProposalVariant = Literal["publish", "draft", "execute"]
ProposalStatus = Literal[
    "pending_approval",
    "superseded",
    "executing",
    "executed",
    "cancelled",
    "failed",
    "expired",
]


def _ensure_utc(dt: datetime, field_name: str) -> datetime:
    if dt.tzinfo is None:
        raise ValueError(f"'{field_name}' must be timezone-aware")
    return dt.astimezone(timezone.utc)


def _normalize_departments(values: Sequence[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    invalid: list[str] = []
    for raw in values:
        if not isinstance(raw, str):
            invalid.append(str(raw))
            continue
        val = raw.strip().upper()
        if val not in _VALID_DEPARTMENTS:
            invalid.append(raw)
            continue
        if val not in seen:
            seen.add(val)
            cleaned.append(val)
    if invalid:
        raise ValueError(
            f"Invalid department(s): {invalid}. Valid options: {sorted(_VALID_DEPARTMENTS)}"
        )
    return cleaned


def _normalize_reviewer_emails(values: Sequence[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if not isinstance(raw, str):
            raise ValueError("reviewer_emails must contain strings")
        val = raw.strip().lower()
        if not val or len(val) > 255 or not _SIMPLE_EMAIL_RE.fullmatch(val):
            raise ValueError(f"Invalid reviewer email: {raw!r}")
        if val not in seen:
            seen.add(val)
            cleaned.append(val)
    if len(cleaned) > 50:
        raise ValueError("At most 50 reviewer_emails are allowed")
    return cleaned


# ------------------------------------------------------------------
# Canonical C7 Content Hash & Optimistic Activity Version Helpers
# ------------------------------------------------------------------


def compute_proposal_content_hash(
    *,
    proposal_id: str | UUID,
    revision: int,
    org_id: int,
    variant: str,
    actions: Sequence[dict[str, Any]],
) -> str:
    """Compute canonical SHA-256 hex digest per `core-ai-tools-v2.md` §1."""
    payload = {
        "proposal_id": str(proposal_id),
        "revision": int(revision),
        "org_id": int(org_id),
        "variant": variant,
        "actions": list(actions),
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def build_receipt_idempotency_key(
    *,
    proposal_id: str | UUID,
    revision: int,
    variant: Optional[str],
) -> str:
    """Build deterministic C10 idempotency key `f'{proposal_id}:{revision}:{variant or \"cancel\"}'`."""
    return f"{proposal_id}:{revision}:{variant or 'cancel'}"


def compute_activity_version(activity: Any, sessions: Sequence[Any]) -> str:
    """Compute deterministic optimistic concurrency token `'act-<16-hex>'`."""
    def _iso(dt: Optional[datetime]) -> Optional[str]:
        if dt is None:
            return None
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc).isoformat()
        return dt.astimezone(timezone.utc).isoformat()

    def _enum_val(val: Any) -> Any:
        return val.value if hasattr(val, "value") else val

    ordered_sessions = sorted(
        sessions,
        key=lambda s: (s.id or 0, s.session_number),
    )
    snapshot = {
        "id": activity.id,
        "org_id": activity.org_id,
        "status": _enum_val(activity.status),
        "updated_at": _iso(activity.updated_at),
        "title": activity.title,
        "description": activity.description,
        "category": activity.category,
        "type": _enum_val(activity.type),
        "entry_mode": _enum_val(activity.entry_mode),
        "registration_mode": activity.registration_mode,
        "max_participants": activity.max_participants,
        "has_waitlist": bool(activity.has_waitlist),
        "waitlist_max": activity.waitlist_max,
        "registration_open": _iso(activity.registration_open),
        "registration_close": _iso(activity.registration_close),
        "start_date": _iso(activity.start_date),
        "end_date": _iso(activity.end_date),
        "priority_departments": list(activity.priority_departments or []),
        "priority_academic_levels": [
            _enum_val(lv) for lv in (activity.priority_academic_levels or [])
        ],
        "required_platform_for_competition": _enum_val(
            activity.required_platform_for_competition
        ),
        "requires_approval": bool(activity.requires_approval),
        "questionnaire_schema": activity.questionnaire_schema or {},
        "reviewer_emails": list(activity.reviewer_emails or []),
        "sessions": [
            {
                "id": s.id,
                "session_number": s.session_number,
                "session_date": s.session_date.isoformat() if s.session_date else None,
                "start_time": _iso(s.start_time),
                "end_time": _iso(s.end_time),
                "location": s.location,
                "status": _enum_val(s.status),
            }
            for s in ordered_sessions
        ],
    }
    canonical = json.dumps(
        snapshot,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return "act-" + hashlib.sha256(canonical).hexdigest()[:16]


# ------------------------------------------------------------------
# Questionnaire, Session & Activity Patch Models
# ------------------------------------------------------------------


class QuestionnaireQuestion(BaseModel):
    """Strict application questionnaire item aligned with `RegistrationService._validate_questionnaire_answers`."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=64)
    type: Literal["text", "single_choice", "multiple_choice", "boolean", "url", "number"]
    label: str = Field(..., min_length=1, max_length=500)
    required: bool = True
    max_length: Optional[int] = Field(default=None, ge=1, le=5000)
    options: Optional[list[str]] = None
    min: Optional[int | float] = None
    max: Optional[int | float] = None

    @field_validator("id", "label")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("must not be blank")
        return trimmed

    @field_validator("min", "max", mode="before")
    @classmethod
    def _reject_bool_bounds(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("min/max must be a finite number, not a boolean")
        return value

    @model_validator(mode="after")
    def _validate_by_type(self) -> "QuestionnaireQuestion":
        if self.type in ("single_choice", "multiple_choice"):
            if not self.options or not (2 <= len(self.options) <= 20):
                raise ValueError(
                    f"Question '{self.id}' of type '{self.type}' requires 2..20 distinct non-blank options"
                )
            cleaned: list[str] = []
            seen: set[str] = set()
            for opt in self.options:
                if not isinstance(opt, str) or not opt.strip():
                    raise ValueError(f"Question '{self.id}' options must be non-blank strings")
                t = opt.strip()
                if t in seen:
                    raise ValueError(f"Question '{self.id}' contains duplicate option {t!r}")
                seen.add(t)
                cleaned.append(t)
            self.options = cleaned
        else:
            if self.options is not None:
                raise ValueError(
                    f"Question '{self.id}' of type '{self.type}' must not specify options"
                )

        if self.type != "text" and self.max_length is not None:
            raise ValueError(
                f"Question '{self.id}' of type '{self.type}' cannot set max_length"
            )

        if self.type != "number" and (self.min is not None or self.max is not None):
            raise ValueError(
                f"Question '{self.id}' of type '{self.type}' cannot set min/max"
            )
        for bound_name, bound_val in (("min", self.min), ("max", self.max)):
            if bound_val is not None:
                if isinstance(bound_val, bool) or not math.isfinite(float(bound_val)):
                    raise ValueError(
                        f"Question '{self.id}' {bound_name} must be a finite number"
                    )
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"Question '{self.id}' min cannot exceed max")

        return self


def validate_questionnaire_schema(raw: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Validate and normalize a V2 questionnaire schema (`{}` or `{"questions": [...]}`)."""
    if raw is None or raw == {}:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("questionnaire_schema must be an object")
    extra_keys = set(raw.keys()) - {"questions"}
    if extra_keys:
        raise ValueError(f"Unexpected questionnaire_schema key(s): {sorted(extra_keys)}")
    raw_questions = raw.get("questions")
    if raw_questions is None:
        return {}
    if not isinstance(raw_questions, list):
        raise ValueError("questionnaire_schema.questions must be a list")
    if len(raw_questions) > 50:
        raise ValueError("questionnaire_schema may contain at most 50 questions")
    if not raw_questions:
        return {}

    validated: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in raw_questions:
        q = QuestionnaireQuestion.model_validate(item)
        if q.id in seen_ids:
            raise ValueError(f"Duplicate questionnaire question id: {q.id!r}")
        seen_ids.add(q.id)
        validated.append(q.model_dump(mode="json"))
    return {"questions": validated}


class SessionSpec(BaseModel):
    """Canonical session specification for V2 activity creation and session edits."""

    model_config = ConfigDict(extra="forbid")

    session_date: date
    start_time: datetime
    end_time: datetime
    location: Optional[str] = Field(default=None, max_length=500)

    @field_validator("start_time")
    @classmethod
    def _val_start(cls, v: datetime) -> datetime:
        return _ensure_utc(v, "start_time")

    @field_validator("end_time")
    @classmethod
    def _val_end(cls, v: datetime) -> datetime:
        return _ensure_utc(v, "end_time")

    @field_validator("location")
    @classmethod
    def _clean_location(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        stripped = v.strip()
        return stripped or None

    @model_validator(mode="after")
    def _check_order(self) -> "SessionSpec":
        if self.end_time <= self.start_time:
            raise ValueError("session end_time must be after start_time")
        return self


class ActivityUpdateRequest(BaseModel):
    """Strict partial update schema for `PATCH /api/activities/{activity_id}` and `update_activity`."""

    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, max_length=255)
    role_label: Optional[str] = Field(default=None, max_length=60)
    description: Optional[str] = None
    category: Optional[str] = Field(default=None, max_length=100)
    type: Optional[ActivityType] = None
    entry_mode: Optional[ActivityEntryMode] = None
    max_participants: Optional[int] = Field(default=None, gt=0)
    has_waitlist: Optional[bool] = None
    waitlist_max: Optional[int] = Field(default=None, gt=0)
    registration_open: Optional[datetime] = None
    registration_close: Optional[datetime] = None
    priority_departments: Optional[list[str]] = None
    priority_academic_levels: Optional[list[AcademicLevel]] = None
    required_platform_for_competition: Optional[PlatformType] = None
    requires_approval: Optional[bool] = None
    questionnaire_schema: Optional[dict[str, Any]] = None
    reviewer_emails: Optional[list[str]] = None

    @field_validator("registration_open")
    @classmethod
    def _val_reg_open(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v, "registration_open") if v is not None else None

    @field_validator("registration_close")
    @classmethod
    def _val_reg_close(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v, "registration_close") if v is not None else None

    @field_validator("priority_departments")
    @classmethod
    def _val_depts(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        if v is None:
            return None
        return _normalize_departments(v)

    @field_validator("priority_academic_levels")
    @classmethod
    def _val_levels(cls, v: Optional[list[AcademicLevel]]) -> Optional[list[AcademicLevel]]:
        if v is None:
            return None
        return list(dict.fromkeys(v))

    @field_validator("reviewer_emails")
    @classmethod
    def _val_reviewers(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        if v is None:
            return None
        return _normalize_reviewer_emails(v)

    @field_validator("questionnaire_schema")
    @classmethod
    def _val_questionnaire(cls, v: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if v is None:
            return None
        return validate_questionnaire_schema(v)

    @model_validator(mode="after")
    def _validate_non_empty_and_non_null(self) -> "ActivityUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one editable field must be provided")

        if "title" in self.model_fields_set:
            if self.title is None or len(self.title.strip()) < 3:
                raise ValueError("'title' must be between 3 and 255 characters")
            self.title = self.title.strip()

        if "role_label" in self.model_fields_set and self.role_label is not None:
            trimmed_role = self.role_label.strip()
            if not trimmed_role or len(trimmed_role) > 60:
                raise ValueError("'role_label' must be between 1 and 60 non-blank characters")
            self.role_label = trimmed_role

        for non_nullable in ("type", "entry_mode", "has_waitlist", "requires_approval"):
            if non_nullable in self.model_fields_set and getattr(self, non_nullable) is None:
                raise ValueError(f"'{non_nullable}' cannot be null")

        if "category" in self.model_fields_set and self.category is not None:
            self.category = self.category.strip() or None

        return self


# ------------------------------------------------------------------
# 12 Typed V2 Actions (`extra="forbid"`, discriminated by `type`)
# ------------------------------------------------------------------


class CreateActivityBundleAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["create_activity_bundle"]
    title: str = Field(..., min_length=3, max_length=255)
    activity_type: ActivityType
    description: Optional[str] = None
    category: Optional[str] = Field(default=None, max_length=100)
    entry_mode: ActivityEntryMode = ActivityEntryMode.REGISTERED
    max_participants: Optional[int] = Field(default=None, gt=0)
    has_waitlist: bool = False
    waitlist_max: Optional[int] = Field(default=None, gt=0)
    registration_open: Optional[datetime] = None
    registration_close: Optional[datetime] = None
    priority_departments: list[str] = Field(default_factory=list)
    priority_academic_levels: list[AcademicLevel] = Field(default_factory=list)
    required_platform_for_competition: Optional[PlatformType] = None
    requires_approval: bool = False
    questionnaire_schema: dict[str, Any] = Field(default_factory=dict)
    questionnaire_questions: Optional[list[QuestionnaireQuestion]] = None
    reviewer_emails: list[str] = Field(default_factory=list)
    sessions: list[SessionSpec] = Field(default_factory=list, max_length=20)
    create_group: bool = True
    cloned_from_activity_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, v: str) -> str:
        t = v.strip()
        if len(t) < 3:
            raise ValueError("title must be at least 3 non-whitespace characters")
        return t

    @field_validator("category")
    @classmethod
    def _clean_cat(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return v.strip() or None

    @field_validator("registration_open")
    @classmethod
    def _val_open(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v, "registration_open") if v is not None else None

    @field_validator("registration_close")
    @classmethod
    def _val_close(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v, "registration_close") if v is not None else None

    @field_validator("priority_departments")
    @classmethod
    def _val_depts(cls, v: list[str]) -> list[str]:
        return _normalize_departments(v)

    @field_validator("priority_academic_levels")
    @classmethod
    def _val_levels(cls, v: list[AcademicLevel]) -> list[AcademicLevel]:
        return list(dict.fromkeys(v))

    @field_validator("reviewer_emails")
    @classmethod
    def _val_reviewers(cls, v: list[str]) -> list[str]:
        return _normalize_reviewer_emails(v)

    @model_validator(mode="after")
    def _reconcile_questionnaire(self) -> "CreateActivityBundleAction":
        normalized_schema = validate_questionnaire_schema(self.questionnaire_schema)
        if self.questionnaire_questions is not None:
            q_from_list = validate_questionnaire_schema(
                {"questions": [q.model_dump(mode="json") for q in self.questionnaire_questions]}
            )
            if normalized_schema and q_from_list and normalized_schema != q_from_list:
                raise ValueError(
                    "questionnaire_schema and questionnaire_questions conflict"
                )
            normalized_schema = q_from_list or normalized_schema
        self.questionnaire_schema = normalized_schema
        return self


class UpdateActivityAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["update_activity"]
    activity_id: int = Field(..., ge=1)
    expected_version: str = Field(..., min_length=1, max_length=64)
    patch: ActivityUpdateRequest


class PublishActivityAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["publish_activity"]
    activity_id: int = Field(..., ge=1)
    expected_version: str = Field(..., min_length=1, max_length=64)
    create_group: bool = True


class AddSessionAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["add_session"]
    activity_id: int = Field(..., ge=1)
    expected_version: str = Field(..., min_length=1, max_length=64)
    session: SessionSpec


class UpdateSessionAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["update_session"]
    activity_id: int = Field(..., ge=1)
    session_id: int = Field(..., ge=1)
    expected_version: str = Field(..., min_length=1, max_length=64)
    session: SessionSpec


class DeleteSessionAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["delete_session"]
    activity_id: int = Field(..., ge=1)
    session_id: int = Field(..., ge=1)
    expected_version: str = Field(..., min_length=1, max_length=64)


class CreateAttendanceWindowAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["create_attendance_window"]
    activity_id: int = Field(..., ge=1)
    session_id: int = Field(..., ge=1)
    attendance_mode: AttendanceMode
    is_live: bool
    duration_minutes: Optional[int] = Field(default=None, ge=1, le=60)
    opens_at: Optional[datetime] = None
    closes_at: Optional[datetime] = None

    @field_validator("opens_at")
    @classmethod
    def _val_opens(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v, "opens_at") if v is not None else None

    @field_validator("closes_at")
    @classmethod
    def _val_closes(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v, "closes_at") if v is not None else None

    @model_validator(mode="after")
    def _validate_mode_times(self) -> "CreateAttendanceWindowAction":
        if self.is_live:
            if self.duration_minutes is None:
                raise ValueError("duration_minutes (1..60) is required when is_live=true")
            if self.opens_at is not None or self.closes_at is not None:
                raise ValueError("opens_at/closes_at must be omitted when is_live=true")
        else:
            if self.opens_at is None or self.closes_at is None:
                raise ValueError("opens_at and closes_at are required when is_live=false")
            if self.duration_minutes is not None:
                raise ValueError("duration_minutes must be omitted when is_live=false")
            if self.closes_at <= self.opens_at:
                raise ValueError("closes_at must be after opens_at")
        return self


class ExtendAttendanceWindowAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["extend_attendance_window"]
    activity_id: int = Field(..., ge=1)
    window_id: int = Field(..., ge=1)
    additional_minutes: int = Field(..., ge=1, le=120)


class ActivateAttendanceWindowAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["activate_attendance_window"]
    activity_id: int = Field(..., ge=1)
    window_id: int = Field(..., ge=1)


class DeactivateAttendanceWindowAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["deactivate_attendance_window"]
    activity_id: int = Field(..., ge=1)
    window_id: int = Field(..., ge=1)


class AssignSessionVolunteersAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["assign_session_volunteers"]
    activity_id: int = Field(..., ge=1)
    session_id: int = Field(..., ge=1)
    student_ids: list[int] = Field(..., min_length=1, max_length=50)

    @field_validator("student_ids")
    @classmethod
    def _validate_distinct_positive(cls, values: list[int]) -> list[int]:
        seen: set[int] = set()
        for sid in values:
            if isinstance(sid, bool) or not isinstance(sid, int) or sid < 1:
                raise ValueError("student_ids must contain positive integers")
            if sid in seen:
                raise ValueError(f"Duplicate student_id {sid} in student_ids")
            seen.add(sid)
        return values


class RemoveSessionVolunteerAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["remove_session_volunteer"]
    activity_id: int = Field(..., ge=1)
    session_id: int = Field(..., ge=1)
    student_id: int = Field(..., ge=1)


V2Action = Annotated[
    CreateActivityBundleAction
    | UpdateActivityAction
    | PublishActivityAction
    | AddSessionAction
    | UpdateSessionAction
    | DeleteSessionAction
    | CreateAttendanceWindowAction
    | ExtendAttendanceWindowAction
    | ActivateAttendanceWindowAction
    | DeactivateAttendanceWindowAction
    | AssignSessionVolunteersAction
    | RemoveSessionVolunteerAction,
    Field(discriminator="type"),
]


# ------------------------------------------------------------------
# `/ai-tools/v2/*` Response & Request DTOs (`extra="forbid"`)
# ------------------------------------------------------------------


class OrganizerOrgContextOut(BaseModel):
    """Wire DTO for `GET /ai-tools/v2/users/{user_id}/context` (V3-M1b widened)."""

    model_config = ConfigDict(extra="forbid")

    org_id: int
    name: str
    role: Literal["PRESIDENT", "MEMBER", "ADMIN"]
    is_acting: bool
    display_title: Optional[str] = None
    powers: list[str]


class OrganizerContextOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str
    name: str
    eligible: bool
    is_admin: bool
    default_timezone: str
    organizations: list[OrganizerOrgContextOut] = Field(default_factory=list)


class OrgActivityListItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    org_id: int
    title: str
    type: str
    category: Optional[str] = None
    status: str
    entry_mode: str
    registration_mode: str
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    max_participants: Optional[int] = None
    registered_count: int
    session_count: int
    next_session_at: Optional[datetime] = None
    updated_at: datetime


class OrgActivitiesListOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: int
    activities: list[OrgActivityListItemOut] = Field(default_factory=list)


class OrganizerSessionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    session_number: int
    session_date: date
    start_time: datetime
    end_time: datetime
    location: Optional[str] = None
    status: str
    window_count: int
    volunteer_count: int


class OrganizerActivityDetailOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    org_id: int
    org_name: str
    title: str
    description: Optional[str] = None
    category: Optional[str] = None
    type: str
    status: str
    entry_mode: str
    registration_mode: str
    max_participants: Optional[int] = None
    has_waitlist: bool
    waitlist_max: Optional[int] = None
    registration_open: Optional[datetime] = None
    registration_close: Optional[datetime] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    priority_departments: list[str] = Field(default_factory=list)
    priority_academic_levels: list[str] = Field(default_factory=list)
    required_platform_for_competition: Optional[str] = None
    requires_approval: bool
    questionnaire_schema: dict[str, Any] = Field(default_factory=dict)
    reviewer_emails: list[str] = Field(default_factory=list)
    published_at: Optional[datetime] = None
    updated_at: datetime
    registered_count: int
    waitlist_count: int
    pending_approval_count: int
    version: str
    sessions: list[OrganizerSessionOut] = Field(default_factory=list)
    linked_group_conversation_id: Optional[UUID] = None


class AttendanceCompletionStatsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    completed_all: int
    completed_partial: int
    completed_none: int


class AttendanceReportWindowOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    window_id: int
    window_number: int
    attendance_mode: str
    opens_at: datetime
    closes_at: datetime
    is_active: bool
    is_expired: bool
    total_scanned: int
    scan_percentage: float


class AttendanceReportVolunteerOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: int
    university_id: str
    name: str
    is_active: bool
    is_on_shift: bool
    total_scans: int


class AttendanceReportSessionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: int
    session_number: int
    session_date: date
    location: Optional[str] = None
    start_time: datetime
    end_time: datetime
    status: str
    total_windows: int
    completion_stats: AttendanceCompletionStatsOut
    windows: list[AttendanceReportWindowOut] = Field(default_factory=list)
    volunteers: list[AttendanceReportVolunteerOut] = Field(default_factory=list)


class UnscannedStudentOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: int
    student_number: str
    name: str


class ActivityAttendanceReportOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    activity_id: int
    org_id: int
    title: str
    status: str
    entry_mode: str
    total_registered: int
    sessions: list[AttendanceReportSessionOut] = Field(default_factory=list)
    unscanned_students: Optional[list[UnscannedStudentOut]] = None


class OrgAttendanceReportOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: int
    session_date: Optional[date] = None
    reports: list[ActivityAttendanceReportOut] = Field(default_factory=list)


class StudentSearchItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: int
    university_id: str
    name: str
    department: str
    year: int


class StudentSearchOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    results: list[StudentSearchItemOut] = Field(default_factory=list)
    total: int


class ValidateProposalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: int = Field(..., ge=1)
    actions: list[V2Action] = Field(..., min_length=1, max_length=10)

    @model_validator(mode="after")
    def _validate_bundle_composition(self) -> "ValidateProposalInput":
        has_create_bundle = any(
            isinstance(action, CreateActivityBundleAction) for action in self.actions
        )
        if has_create_bundle and len(self.actions) != 1:
            raise ValueError(
                "create_activity_bundle must be the sole action in a proposal"
            )
        return self


class ProposalValidationErrorItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_index: int
    field: Optional[str] = None
    code: str
    message: str


class HydratedActivityOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    title: str
    status: str


class HydratedSessionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    activity_id: int
    session_number: int
    session_date: date
    start_time: datetime
    end_time: datetime
    location: Optional[str] = None


class HydratedEntitiesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    activities: list[HydratedActivityOut] = Field(default_factory=list)
    sessions: list[HydratedSessionOut] = Field(default_factory=list)
    students: list[StudentSearchItemOut] = Field(default_factory=list)


class ValidateProposalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valid: bool
    allowed_variants: list[ProposalVariant] = Field(default_factory=list)
    publish_blockers: list[str] = Field(default_factory=list)
    errors: list[ProposalValidationErrorItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    expected_versions: dict[str, str] = Field(default_factory=dict)
    hydrated_entities: HydratedEntitiesOut = Field(default_factory=HydratedEntitiesOut)


# ------------------------------------------------------------------
# `H5 -> Core` Personal Assistant & Proposal Schemas (`extra="forbid"`)
# ------------------------------------------------------------------


class PersonalDmRequest(BaseModel):
    """Empty optional body for `POST /api/messaging/assistant/personal-dm`."""

    model_config = ConfigDict(extra="forbid")


class PersonalDmOrgOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: int
    name: str
    role: Literal["PRESIDENT", "MEMBER", "ADMIN"]
    is_acting: bool
    display_title: Optional[str] = None
    powers: list[str] = Field(default_factory=list)


class PersonalDmOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eligible: bool
    conversation_id: Optional[str] = None
    agent_sub: Optional[str] = None
    assistant_name: Optional[str] = None
    default_timezone: str
    organizations: list[PersonalDmOrgOut] = Field(default_factory=list)


class ProposalClonedFromOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    activity_id: int
    title: str


class ProposalDecisionSummaryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "cancel"]
    variant: Optional[ProposalVariant] = None
    decided_at: datetime


class ProposalExecutionResultOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    activity_id: Optional[int] = None
    activity_status: Optional[str] = None
    created_session_ids: list[int] = Field(default_factory=list)
    created_window_ids: list[int] = Field(default_factory=list)
    assigned_volunteer_student_ids: list[int] = Field(default_factory=list)
    group_conversation_id: Optional[str] = None


class ProposalErrorOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str


class ProposalDetailOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_id: str
    conversation_id: str
    org_id: int
    org_name: str
    revision: int
    status: ProposalStatus
    kind: str
    title: str
    summary: str
    cloned_from: Optional[ProposalClonedFromOut] = None
    changes_from_previous: list[str] = Field(default_factory=list)
    allowed_variants: list[ProposalVariant] = Field(default_factory=list)
    preferred_variant: ProposalVariant
    publish_blockers: list[str] = Field(default_factory=list)
    missing_powers: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    expires_at: datetime
    created_at: datetime
    updated_at: datetime
    actions: list[dict[str, Any]] = Field(default_factory=list)
    hydrated_entities: HydratedEntitiesOut = Field(default_factory=HydratedEntitiesOut)
    decision: Optional[ProposalDecisionSummaryOut] = None
    execution_result: Optional[ProposalExecutionResultOut] = None
    error: Optional[ProposalErrorOut] = None


class ProposalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(..., ge=1)
    decision: Literal["approve", "cancel"]
    variant: Optional[ProposalVariant] = None

    @model_validator(mode="after")
    def _validate_decision_variant(self) -> "ProposalDecisionRequest":
        if self.decision == "approve" and self.variant is None:
            raise ValueError("'variant' is required when decision is 'approve'")
        if self.decision == "cancel" and self.variant is not None:
            raise ValueError("'variant' must be omitted or null when decision is 'cancel'")
        return self


class AIBeginDecisionOut(BaseModel):
    """Canonical payload returned by AI Engine `POST /v1/proposals/{id}/begin-decision`."""

    model_config = ConfigDict(extra="forbid")

    proposal_id: str
    owner_user_id: str
    conversation_id: str
    org_id: int = Field(..., ge=1)
    revision: int = Field(..., ge=1)
    status: ProposalStatus
    decision: Literal["approve", "cancel"]
    variant: Optional[ProposalVariant] = None
    content_hash: Optional[str] = None
    actions: list[dict[str, Any]] = Field(default_factory=list)
    expected_versions: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_hash_for_approve(self) -> "AIBeginDecisionOut":
        if self.decision == "approve":
            if self.variant is None:
                raise ValueError("variant is required when decision is 'approve'")
            if not self.content_hash or len(self.content_hash) != 64:
                raise ValueError("64-char content_hash is required when decision is 'approve'")
            if not self.actions:
                raise ValueError("actions must be non-empty when decision is 'approve'")
        return self
