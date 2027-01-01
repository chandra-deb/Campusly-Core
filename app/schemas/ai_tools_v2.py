"""Strict Pydantic schemas (`extra="forbid"`) and canonical hashing helpers for V2 Personal Assistant.

Conforms strictly to:
    - `campusly-ai-engine/docs/contracts/core-ai-tools-v2.md`
    - `campusly-ai-engine/docs/contracts/engine-api.md` (§5)
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import re
from typing import Annotated, Any, Literal, Optional, Sequence
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import (
    AcademicLevel,
    ActivityEntryMode,
    ActivityType,
    AttendanceMode,
    Department,
    PlatformType,
)
from app.services.power_catalog import POWER_CATALOG, POWER_PRESETS

_SIMPLE_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_FACTS_VERSION_RE = re.compile(r"^facts-[0-9a-f]{16}$")
_VALID_DEPARTMENTS: frozenset[str] = frozenset(d.value for d in Department)
_MAX_NOTICE_TITLE_BYTES = 360
_MAX_WIRE_TEXT_BYTES = 7600
_MAX_REASON_BYTES = 1500
_LOCAL_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_LOCAL_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

ProposalVariant = Literal["publish", "draft", "execute"]
ProposalOrigin = Literal["self", "member_request"]
ProposalEditSource = Literal["ai", "user_patch"]
ProposalStatus = Literal[
    "pending_approval",
    "superseded",
    "executing",
    "executed",
    "cancelled",
    "failed",
    "expired",
]

RelativeAnchorLiteral = Literal[
    "activity_start",
    "activity_end",
    "session_start",
    "session_end",
    "registration_open",
    "registration_close",
]
StalePolicyLiteral = Literal["pause_on_change", "auto_shift_only"]
ScheduledActionStatus = Literal[
    "waiting_parent",
    "pending",
    "running",
    "paused_stale",
    "succeeded",
    "failed",
    "cancelled",
]
ScheduledActionTriggerType = Literal["at_time", "relative_to_event", "after_schedule"]
ScheduledActionEventType = Literal[
    "created",
    "rescheduled",
    "edited",
    "paused_stale",
    "resumed",
    "attempted",
    "succeeded",
    "failed",
    "cancelled",
]


def _ensure_utc(dt: datetime, field_name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"'{field_name}' must be timezone-aware")
    return dt.astimezone(timezone.utc)


def _validate_uuid_str(value: str, field_name: str) -> str:
    try:
        return str(UUID(value.strip()))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"'{field_name}' must be a valid UUID string") from exc


def _validate_distinct_uuids(
    values: Sequence[str],
    field_name: str,
    *,
    min_len: int = 1,
    max_len: int = 10,
) -> list[str]:
    if not (min_len <= len(values) <= max_len):
        raise ValueError(f"'{field_name}' must contain between {min_len} and {max_len} UUIDs")
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in values:
        uid = _validate_uuid_str(raw, field_name)
        if uid in seen:
            raise ValueError(f"Duplicate UUID {uid!r} in '{field_name}'")
        seen.add(uid)
        cleaned.append(uid)
    return cleaned


def _clean_non_blank(
    value: str,
    field_name: str,
    *,
    min_len: int = 1,
    max_len: Optional[int] = None,
    max_bytes: Optional[int] = None,
) -> str:
    trimmed = value.strip()
    if len(trimmed) < min_len:
        raise ValueError(f"'{field_name}' must not be blank")
    if max_len is not None and len(trimmed) > max_len:
        raise ValueError(f"'{field_name}' must be at most {max_len} characters")
    if max_bytes is not None and len(trimmed.encode("utf-8")) > max_bytes:
        raise ValueError(f"'{field_name}' exceeds {max_bytes} UTF-8 bytes")
    return trimmed


def _clean_optional_non_blank(
    value: Optional[str],
    field_name: str,
    *,
    max_len: Optional[int] = None,
    max_bytes: Optional[int] = None,
) -> Optional[str]:
    if value is None:
        return None
    return _clean_non_blank(value, field_name, min_len=1, max_len=max_len, max_bytes=max_bytes)


def _clean_optional_display_title(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        return None
    if len(trimmed) > 64:
        raise ValueError("'display_title' must be at most 64 characters")
    return trimmed


def _validate_catalog_powers(values: Optional[list[str]]) -> Optional[list[str]]:
    if values is None:
        return None
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if not isinstance(raw, str) or raw not in POWER_CATALOG:
            raise ValueError(f"Unknown or non-grantable power: {raw!r}")
        if raw in seen:
            raise ValueError(f"Duplicate power {raw!r} in 'powers'")
        seen.add(raw)
        cleaned.append(raw)
    return cleaned


def _validate_preset_id(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    trimmed = value.strip()
    if trimmed not in POWER_PRESETS:
        raise ValueError(f"Unknown preset_id: {value!r}")
    return trimmed


def _validate_facts_version(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    trimmed = value.strip()
    if not _FACTS_VERSION_RE.fullmatch(trimmed):
        raise ValueError("'expected_facts_version' must match ^facts-[0-9a-f]{16}$")
    return trimmed


def _reject_bool_int(value: Any, field_name: str) -> Any:
    if isinstance(value, bool):
        raise ValueError(f"'{field_name}' must be an integer, not a boolean")
    return value


_LIVE_OR_UPCOMING_ACTIVITY_STATUSES: frozenset[str] = frozenset(
    {"DRAFT", "PUBLISHED", "ACTIVE"}
)
_RECENT_COMPLETED_ACTIVITY_WINDOW = timedelta(days=30)


def is_activity_recent_for_group(
    *,
    status: Any,
    end_date: Optional[datetime],
    updated_at: Optional[datetime],
    now_utc: datetime,
) -> bool:
    """Return True if a linked activity is live/upcoming or recently completed (<=30d)."""
    status_val = status.value if hasattr(status, "value") else str(status)
    if status_val in _LIVE_OR_UPCOMING_ACTIVITY_STATUSES:
        return True
    if status_val == "COMPLETED":
        ref_dt = end_date or updated_at
        if ref_dt is None:
            return False
        ref_aware = (
            ref_dt.replace(tzinfo=timezone.utc)
            if ref_dt.tzinfo is None
            else ref_dt.astimezone(timezone.utc)
        )
        now_aware = (
            now_utc.replace(tzinfo=timezone.utc)
            if now_utc.tzinfo is None
            else now_utc.astimezone(timezone.utc)
        )
        return ref_aware >= (now_aware - _RECENT_COMPLETED_ACTIVITY_WINDOW)
    return False


def format_campus_local_label(
    dt: Optional[datetime],
    tz_name: str = "Asia/Shanghai",
) -> Optional[str]:
    """Format an aware UTC timestamp into a concise campus local label (e.g. `Mon 28 Dec, 10:00`)."""
    if dt is None:
        return None
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    try:
        tz = ZoneInfo(tz_name or "Asia/Shanghai")
    except Exception:
        tz = ZoneInfo("Asia/Shanghai")
    local = aware.astimezone(tz)
    return (
        f"{_LOCAL_WEEKDAYS[local.weekday()]} {local.day} "
        f"{_LOCAL_MONTHS[local.month - 1]}, {local.hour:02d}:{local.minute:02d}"
    )


def format_notice_wire_text(title: Optional[str], text: str) -> str:
    """Build canonical plain-text wire body matching `core-command-center-v3-m2.md` §2."""
    if title:
        return f"**{title}**\n\n{text}"
    return text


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
        "parent_activity_id": getattr(activity, "parent_activity_id", None),
        "role_label": getattr(activity, "role_label", None),
        "team_size_min": getattr(activity, "team_size_min", None),
        "team_size_max": getattr(activity, "team_size_max", None),
        "max_teams": getattr(activity, "max_teams", None),
        "max_waitlisted_teams": getattr(activity, "max_waitlisted_teams", None),
        "team_grace_seconds": getattr(activity, "team_grace_seconds", None),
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


def compute_activity_facts_version(activity: Any, sessions: Sequence[Any]) -> str:
    """Compute stable public-facts hash `'facts-<16-hex>'` per `core-scheduler-v3.md` §1.4.

    Works identically across `DRAFT`, `PUBLISHED`, `ACTIVE`, and `COMPLETED` activities while
    excluding volatile status, signup counts, reviewer emails, and `updated_at`.
    """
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
        "title": activity.title,
        "description": activity.description,
        "category": activity.category,
        "type": _enum_val(activity.type),
        "entry_mode": _enum_val(activity.entry_mode),
        "registration_open": _iso(activity.registration_open),
        "registration_close": _iso(activity.registration_close),
        "start_date": _iso(activity.start_date),
        "end_date": _iso(activity.end_date),
        "sessions": [
            {
                "id": s.id,
                "session_number": s.session_number,
                "session_date": s.session_date.isoformat() if s.session_date else None,
                "location": s.location,
                "start_time": _iso(s.start_time),
                "end_time": _iso(s.end_time),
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
    return "facts-" + hashlib.sha256(canonical).hexdigest()[:16]


def compute_scheduled_payload_hash(action_payload: Mapping[str, Any]) -> str:
    """Compute canonical SHA-256 hex digest for `scheduled_actions.action_payload`."""
    canonical = json.dumps(
        action_payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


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


def _validate_registration_mode_fields(
    *,
    entry_mode: ActivityEntryMode,
    registration_mode: Literal["INDIVIDUAL", "TEAM"],
    max_participants: Optional[int],
    has_waitlist: bool,
    waitlist_max: Optional[int],
    team_size_min: Optional[int],
    team_size_max: Optional[int],
    max_teams: Optional[int],
    max_waitlisted_teams: Optional[int],
    team_grace_seconds: Optional[int],
    registration_open: Optional[datetime],
    registration_close: Optional[datetime],
    requires_approval: bool,
    questionnaire_schema: dict[str, Any],
    priority_departments: Sequence[str],
    priority_academic_levels: Sequence[Any],
) -> None:
    team_fields = (
        team_size_min,
        team_size_max,
        max_teams,
        max_waitlisted_teams,
        team_grace_seconds,
    )
    if registration_mode == "INDIVIDUAL":
        if any(v is not None for v in team_fields):
            raise ValueError("Individual activities cannot set team registration fields")
        if not has_waitlist and waitlist_max is not None:
            raise ValueError("Enable waitlist before setting waitlist_max")
    else:
        if entry_mode != ActivityEntryMode.REGISTERED:
            raise ValueError("TEAM registration_mode requires entry_mode='REGISTERED'")
        if team_size_min is None or team_size_max is None:
            raise ValueError("TEAM registration_mode requires team_size_min and team_size_max")
        if team_size_min > team_size_max:
            raise ValueError("team_size_min cannot exceed team_size_max")
        if max_participants is not None or waitlist_max is not None:
            raise ValueError(
                "TEAM registration_mode uses max_teams/max_waitlisted_teams; "
                "max_participants and waitlist_max must be null"
            )
        if not has_waitlist and max_waitlisted_teams is not None:
            raise ValueError("Enable waitlist before setting max_waitlisted_teams")
        if (
            requires_approval
            or bool(questionnaire_schema)
            or bool(priority_departments)
            or bool(priority_academic_levels)
        ):
            raise ValueError(
                "TEAM registration_mode cannot combine requires_approval, questionnaire, "
                "or priority allocation"
            )
    if (
        registration_open is not None
        and registration_close is not None
        and registration_open >= registration_close
    ):
        raise ValueError("registration_open must be before registration_close")


class LaunchNoticeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_ids: list[str] = Field(..., min_length=1, max_length=25)
    title: Optional[str] = Field(default=None, max_length=120)
    text: str = Field(..., min_length=1, max_length=2000)
    save_as_knowledge: bool = False
    knowledge_topic: Optional[str] = Field(default=None, max_length=120)
    knowledge_statement: Optional[str] = Field(default=None, max_length=1000)
    include_created_group: bool = False

    @field_validator("conversation_ids")
    @classmethod
    def _val_cids(cls, v: list[str]) -> list[str]:
        return _validate_distinct_uuids(v, "conversation_ids", min_len=1, max_len=25)

    @model_validator(mode="after")
    def _validate_notice(self) -> "LaunchNoticeSpec":
        if self.title is not None:
            trimmed_title = self.title.strip()
            if not trimmed_title:
                self.title = None
            else:
                self.title = _clean_non_blank(
                    trimmed_title, "title", min_len=1, max_len=120, max_bytes=_MAX_NOTICE_TITLE_BYTES
                )
        self.text = _clean_non_blank(self.text, "text", min_len=1, max_len=2000)
        wire = format_notice_wire_text(self.title, self.text)
        if len(wire.encode("utf-8")) > _MAX_WIRE_TEXT_BYTES:
            raise ValueError(
                f"Formatted notice text exceeds {_MAX_WIRE_TEXT_BYTES} UTF-8 bytes"
            )
        self.knowledge_topic = _clean_optional_non_blank(
            self.knowledge_topic, "knowledge_topic", max_len=120
        )
        self.knowledge_statement = _clean_optional_non_blank(
            self.knowledge_statement, "knowledge_statement", max_len=1000
        )
        if not self.save_as_knowledge and (
            self.knowledge_topic is not None or self.knowledge_statement is not None
        ):
            raise ValueError(
                "knowledge_topic and knowledge_statement must be omitted or null "
                "when save_as_knowledge is false"
            )
        return self


class RelatedRoleSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_label: str = Field(..., min_length=1, max_length=60)
    title: Optional[str] = Field(default=None, min_length=3, max_length=255)
    description: Optional[str] = None
    entry_mode: ActivityEntryMode = ActivityEntryMode.REGISTERED
    registration_mode: Literal["INDIVIDUAL", "TEAM"] = "INDIVIDUAL"
    max_participants: Optional[int] = Field(default=None, gt=0)
    has_waitlist: bool = False
    waitlist_max: Optional[int] = Field(default=None, gt=0)
    team_size_min: Optional[int] = Field(default=None, ge=1)
    team_size_max: Optional[int] = Field(default=None, ge=1)
    max_teams: Optional[int] = Field(default=None, gt=0)
    max_waitlisted_teams: Optional[int] = Field(default=None, gt=0)
    team_grace_seconds: Optional[int] = Field(default=None, gt=0)
    registration_open: Optional[datetime] = None
    registration_close: Optional[datetime] = None
    priority_departments: list[str] = Field(default_factory=list)
    priority_academic_levels: list[AcademicLevel] = Field(default_factory=list)
    required_platform_for_competition: Optional[PlatformType] = None
    requires_approval: bool = False
    questionnaire_schema: dict[str, Any] = Field(default_factory=dict)
    questionnaire_questions: Optional[list[QuestionnaireQuestion]] = None
    reviewer_emails: list[str] = Field(default_factory=list)
    eligible_session_numbers: Optional[list[int]] = None

    @field_validator(
        "max_participants",
        "waitlist_max",
        "team_size_min",
        "team_size_max",
        "max_teams",
        "max_waitlisted_teams",
        "team_grace_seconds",
        mode="before",
    )
    @classmethod
    def _no_bool_ints(cls, v: Any, info: Any) -> Any:
        return _reject_bool_int(v, str(info.field_name))

    @field_validator("role_label")
    @classmethod
    def _clean_role_label(cls, v: str) -> str:
        return _clean_non_blank(v, "role_label", min_len=1, max_len=60)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        t = v.strip()
        if len(t) < 3:
            raise ValueError("title must be at least 3 non-whitespace characters")
        return t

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

    @field_validator("eligible_session_numbers")
    @classmethod
    def _val_eligible_sessions(cls, v: Optional[list[int]]) -> Optional[list[int]]:
        if v is None:
            return None
        if len(v) == 0:
            raise ValueError("eligible_session_numbers must be non-empty when specified")
        seen: set[int] = set()
        out: list[int] = []
        for raw in v:
            if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
                raise ValueError("eligible_session_numbers must contain positive 1-based integers")
            if raw in seen:
                raise ValueError(f"Duplicate session number {raw} in eligible_session_numbers")
            seen.add(raw)
            out.append(raw)
        return out

    @model_validator(mode="after")
    def _validate_role(self) -> "RelatedRoleSpec":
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
        raw_qs = normalized_schema.get("questions", [])
        self.questionnaire_questions = [QuestionnaireQuestion.model_validate(q) for q in raw_qs]
        _validate_registration_mode_fields(
            entry_mode=self.entry_mode,
            registration_mode=self.registration_mode,
            max_participants=self.max_participants,
            has_waitlist=self.has_waitlist,
            waitlist_max=self.waitlist_max,
            team_size_min=self.team_size_min,
            team_size_max=self.team_size_max,
            max_teams=self.max_teams,
            max_waitlisted_teams=self.max_waitlisted_teams,
            team_grace_seconds=self.team_grace_seconds,
            registration_open=self.registration_open,
            registration_close=self.registration_close,
            requires_approval=self.requires_approval,
            questionnaire_schema=self.questionnaire_schema,
            priority_departments=self.priority_departments,
            priority_academic_levels=self.priority_academic_levels,
        )
        return self


class CreateActivityBundleAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["create_activity_bundle"]
    title: str = Field(..., min_length=3, max_length=255)
    activity_type: ActivityType
    description: Optional[str] = None
    category: Optional[str] = Field(default=None, max_length=100)
    entry_mode: ActivityEntryMode = ActivityEntryMode.REGISTERED
    registration_mode: Literal["INDIVIDUAL", "TEAM"] = "INDIVIDUAL"
    max_participants: Optional[int] = Field(default=None, gt=0)
    has_waitlist: bool = False
    waitlist_max: Optional[int] = Field(default=None, gt=0)
    team_size_min: Optional[int] = Field(default=None, ge=1)
    team_size_max: Optional[int] = Field(default=None, ge=1)
    max_teams: Optional[int] = Field(default=None, gt=0)
    max_waitlisted_teams: Optional[int] = Field(default=None, gt=0)
    team_grace_seconds: Optional[int] = Field(default=None, gt=0)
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
    role_label: Optional[str] = Field(default=None, max_length=60)
    publish_children: bool = True
    related_roles: list[RelatedRoleSpec] = Field(default_factory=list, max_length=8)
    post_publish_notice: Optional[LaunchNoticeSpec] = None

    @field_validator(
        "max_participants",
        "waitlist_max",
        "team_size_min",
        "team_size_max",
        "max_teams",
        "max_waitlisted_teams",
        "team_grace_seconds",
        mode="before",
    )
    @classmethod
    def _no_bool_ints(cls, v: Any, info: Any) -> Any:
        return _reject_bool_int(v, str(info.field_name))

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

    @field_validator("role_label")
    @classmethod
    def _clean_role_label(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        trimmed = v.strip()
        if not trimmed:
            return None
        if len(trimmed) > 60:
            raise ValueError("'role_label' must be at most 60 characters")
        return trimmed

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
        raw_qs = normalized_schema.get("questions", [])
        self.questionnaire_questions = [QuestionnaireQuestion.model_validate(q) for q in raw_qs]

        _validate_registration_mode_fields(
            entry_mode=self.entry_mode,
            registration_mode=self.registration_mode,
            max_participants=self.max_participants,
            has_waitlist=self.has_waitlist,
            waitlist_max=self.waitlist_max,
            team_size_min=self.team_size_min,
            team_size_max=self.team_size_max,
            max_teams=self.max_teams,
            max_waitlisted_teams=self.max_waitlisted_teams,
            team_grace_seconds=self.team_grace_seconds,
            registration_open=self.registration_open,
            registration_close=self.registration_close,
            requires_approval=self.requires_approval,
            questionnaire_schema=self.questionnaire_schema,
            priority_departments=self.priority_departments,
            priority_academic_levels=self.priority_academic_levels,
        )

        if self.related_roles:
            if self.role_label is None:
                self.role_label = "Participant"
            seen_labels: set[str] = {self.role_label.lower()}
            walk_in_count = 1 if self.entry_mode == ActivityEntryMode.WALK_IN else 0
            session_count = len(self.sessions)
            for r_idx, role in enumerate(self.related_roles):
                low = role.role_label.lower()
                if low in seen_labels:
                    raise ValueError(
                        f"Duplicate role_label {role.role_label!r} across host and related_roles"
                    )
                seen_labels.add(low)
                if role.entry_mode == ActivityEntryMode.WALK_IN:
                    walk_in_count += 1
                    if walk_in_count > 1:
                        raise ValueError(
                            "At most one WALK_IN role is allowed across host and related_roles"
                        )
                if role.eligible_session_numbers is not None:
                    invalid_nums = [
                        n for n in role.eligible_session_numbers if n < 1 or n > session_count
                    ]
                    if invalid_nums:
                        raise ValueError(
                            f"related_roles[{r_idx}].eligible_session_numbers {invalid_nums} "
                            f"must be within 1..{session_count}"
                        )

        if (
            self.post_publish_notice is not None
            and self.post_publish_notice.include_created_group
            and not self.create_group
        ):
            raise ValueError(
                "post_publish_notice.include_created_group requires create_group=true"
            )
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
    publish_children: bool = False
    post_publish_notice: Optional[LaunchNoticeSpec] = None

    @model_validator(mode="after")
    def _validate_publish_notice(self) -> "PublishActivityAction":
        if (
            self.post_publish_notice is not None
            and self.post_publish_notice.include_created_group
            and not self.create_group
        ):
            raise ValueError(
                "post_publish_notice.include_created_group requires create_group=true"
            )
        return self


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


# ------------------------------------------------------------------
# 15 New V3-M2 Command Center Actions (`extra="forbid"`)
# ------------------------------------------------------------------


class PostGroupNoticeAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["post_group_notice"]
    conversation_ids: list[str] = Field(..., min_length=1, max_length=25)
    title: Optional[str] = Field(default=None, max_length=120)
    text: str = Field(..., min_length=1, max_length=2000)
    save_as_knowledge: bool = False
    knowledge_topic: Optional[str] = Field(default=None, max_length=120)
    knowledge_statement: Optional[str] = Field(default=None, max_length=1000)
    knowledge_activity_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("conversation_ids")
    @classmethod
    def _val_cids(cls, v: list[str]) -> list[str]:
        return _validate_distinct_uuids(v, "conversation_ids", min_len=1, max_len=25)

    @model_validator(mode="after")
    def _validate_notice(self) -> "PostGroupNoticeAction":
        self.title = _clean_optional_non_blank(
            self.title, "title", max_len=120, max_bytes=_MAX_NOTICE_TITLE_BYTES
        )
        self.text = _clean_non_blank(self.text, "text", min_len=1, max_len=2000)
        wire = format_notice_wire_text(self.title, self.text)
        if len(wire.encode("utf-8")) > _MAX_WIRE_TEXT_BYTES:
            raise ValueError(
                f"Formatted notice text exceeds {_MAX_WIRE_TEXT_BYTES} UTF-8 bytes"
            )
        self.knowledge_topic = _clean_optional_non_blank(
            self.knowledge_topic, "knowledge_topic", max_len=120
        )
        self.knowledge_statement = _clean_optional_non_blank(
            self.knowledge_statement, "knowledge_statement", max_len=1000
        )
        if not self.save_as_knowledge and (
            self.knowledge_topic is not None
            or self.knowledge_statement is not None
            or self.knowledge_activity_id is not None
        ):
            raise ValueError(
                "knowledge_topic, knowledge_statement, and knowledge_activity_id must be "
                "omitted or null when save_as_knowledge is false"
            )
        return self


class AnswerGroupEscalationAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["answer_group_escalation"]
    group_id: str
    escalation_id: int = Field(..., ge=1)
    reply_text: str = Field(..., min_length=1, max_length=2000)
    post_reply_to_group: bool = True
    save_to_knowledge: bool = True
    knowledge_topic: Optional[str] = Field(default=None, max_length=120)
    knowledge_statement: Optional[str] = Field(default=None, max_length=1000)
    knowledge_activity_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("group_id")
    @classmethod
    def _val_gid(cls, v: str) -> str:
        return _validate_uuid_str(v, "group_id")

    @model_validator(mode="after")
    def _validate_answer(self) -> "AnswerGroupEscalationAction":
        self.reply_text = _clean_non_blank(
            self.reply_text,
            "reply_text",
            min_len=1,
            max_len=2000,
            max_bytes=_MAX_WIRE_TEXT_BYTES,
        )
        self.knowledge_topic = _clean_optional_non_blank(
            self.knowledge_topic, "knowledge_topic", max_len=120
        )
        self.knowledge_statement = _clean_optional_non_blank(
            self.knowledge_statement, "knowledge_statement", max_len=1000
        )
        if not self.save_to_knowledge and (
            self.knowledge_topic is not None
            or self.knowledge_statement is not None
            or self.knowledge_activity_id is not None
        ):
            raise ValueError(
                "knowledge_topic, knowledge_statement, and knowledge_activity_id must be "
                "omitted or null when save_to_knowledge is false"
            )
        return self


class ResolveGroupConflictAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["resolve_group_conflict"]
    group_id: str
    conflict_id: int = Field(..., ge=1)
    resolution_action: Literal["choose_item", "confirm_core"]
    winning_item_id: Optional[int] = Field(default=None, ge=1)
    post_clarification_to_group: bool = False
    clarification_text: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("group_id")
    @classmethod
    def _val_gid(cls, v: str) -> str:
        return _validate_uuid_str(v, "group_id")

    @model_validator(mode="after")
    def _validate_conflict(self) -> "ResolveGroupConflictAction":
        if self.resolution_action == "choose_item":
            if self.winning_item_id is None:
                raise ValueError(
                    "winning_item_id is required when resolution_action='choose_item'"
                )
        elif self.winning_item_id is not None:
            raise ValueError(
                "winning_item_id must be omitted when resolution_action='confirm_core'"
            )

        if self.post_clarification_to_group:
            if self.clarification_text is None:
                raise ValueError(
                    "clarification_text is required when post_clarification_to_group is true"
                )
            self.clarification_text = _clean_non_blank(
                self.clarification_text,
                "clarification_text",
                min_len=1,
                max_len=2000,
                max_bytes=_MAX_WIRE_TEXT_BYTES,
            )
        elif self.clarification_text is not None:
            raise ValueError(
                "clarification_text must be omitted or null when "
                "post_clarification_to_group is false"
            )
        return self


class DismissGroupEscalationAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["dismiss_group_escalation"]
    group_id: str
    escalation_id: int = Field(..., ge=1)

    @field_validator("group_id")
    @classmethod
    def _val_gid(cls, v: str) -> str:
        return _validate_uuid_str(v, "group_id")


class AddGroupKnowledgeAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["add_group_knowledge"]
    group_ids: list[str] = Field(..., min_length=1, max_length=10)
    topic: str = Field(..., min_length=1, max_length=120)
    statement: str = Field(..., min_length=1, max_length=1000)
    status: Literal["answer", "pending"] = "answer"
    activity_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("group_ids")
    @classmethod
    def _val_gids(cls, v: list[str]) -> list[str]:
        return _validate_distinct_uuids(v, "group_ids", min_len=1, max_len=10)

    @model_validator(mode="after")
    def _clean(self) -> "AddGroupKnowledgeAction":
        self.topic = _clean_non_blank(self.topic, "topic", min_len=1, max_len=120)
        self.statement = _clean_non_blank(self.statement, "statement", min_len=1, max_len=1000)
        return self


class UpdateGroupKnowledgeAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["update_group_knowledge"]
    group_id: str
    item_id: int = Field(..., ge=1)
    topic: Optional[str] = Field(default=None, max_length=120)
    statement: Optional[str] = Field(default=None, max_length=1000)
    status: Optional[Literal["answer", "pending"]] = None
    activity_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("group_id")
    @classmethod
    def _val_gid(cls, v: str) -> str:
        return _validate_uuid_str(v, "group_id")

    @model_validator(mode="after")
    def _validate_patch(self) -> "UpdateGroupKnowledgeAction":
        mutable = {"topic", "statement", "status", "activity_id"}
        if not (self.model_fields_set & mutable):
            raise ValueError("At least one of topic, statement, status, or activity_id is required")
        if "topic" in self.model_fields_set:
            if self.topic is None:
                raise ValueError("'topic' cannot be null")
            self.topic = _clean_non_blank(self.topic, "topic", min_len=1, max_len=120)
        if "statement" in self.model_fields_set:
            if self.statement is None:
                raise ValueError("'statement' cannot be null")
            self.statement = _clean_non_blank(self.statement, "statement", min_len=1, max_len=1000)
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("'status' cannot be null")
        return self


class RemoveGroupKnowledgeAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["remove_group_knowledge"]
    group_id: str
    item_id: int = Field(..., ge=1)

    @field_validator("group_id")
    @classmethod
    def _val_gid(cls, v: str) -> str:
        return _validate_uuid_str(v, "group_id")


class AddOrgMemberAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["add_org_member"]
    student_id: int = Field(..., ge=1)
    display_title: Optional[str] = Field(default=None, max_length=64)
    preset_id: Optional[str] = Field(default=None, max_length=64)
    powers: Optional[list[str]] = None
    expires_at: Optional[datetime] = None

    @field_validator("display_title")
    @classmethod
    def _val_title(cls, v: Optional[str]) -> Optional[str]:
        return _clean_optional_display_title(v)

    @field_validator("preset_id")
    @classmethod
    def _val_preset(cls, v: Optional[str]) -> Optional[str]:
        return _validate_preset_id(v)

    @field_validator("powers")
    @classmethod
    def _val_powers(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        return _validate_catalog_powers(v)

    @field_validator("expires_at")
    @classmethod
    def _val_expires(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v, "expires_at") if v is not None else None

    @model_validator(mode="after")
    def _check_exclusive(self) -> "AddOrgMemberAction":
        if self.preset_id is not None and self.powers is not None:
            raise ValueError("Cannot provide both 'preset_id' and 'powers'")
        return self


class UpdateOrgMemberPowersAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["update_org_member_powers"]
    student_id: int = Field(..., ge=1)
    mode: Literal["replace", "add", "revoke"] = "replace"
    preset_id: Optional[str] = Field(default=None, max_length=64)
    powers: Optional[list[str]] = None
    expires_at: Optional[datetime] = None

    @field_validator("preset_id")
    @classmethod
    def _val_preset(cls, v: Optional[str]) -> Optional[str]:
        return _validate_preset_id(v)

    @field_validator("powers")
    @classmethod
    def _val_powers(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        return _validate_catalog_powers(v)

    @field_validator("expires_at")
    @classmethod
    def _val_expires(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v, "expires_at") if v is not None else None

    @model_validator(mode="after")
    def _check_mode_matrix(self) -> "UpdateOrgMemberPowersAction":
        if self.mode == "replace":
            if (self.preset_id is None) == (self.powers is None):
                raise ValueError("mode='replace' requires exactly one of 'preset_id' or 'powers'")
        elif self.mode == "add":
            if (self.preset_id is None) == (self.powers is None):
                raise ValueError("mode='add' requires exactly one of 'preset_id' or 'powers'")
            if self.powers is not None and len(self.powers) < 1:
                raise ValueError("mode='add' with 'powers' requires at least 1 power")
        else:
            if self.powers is None or len(self.powers) < 1:
                raise ValueError("mode='revoke' requires non-empty 'powers'")
            if self.preset_id is not None:
                raise ValueError("mode='revoke' cannot specify 'preset_id'")
            if self.expires_at is not None:
                raise ValueError("mode='revoke' cannot specify 'expires_at'")
        return self


class UpdateOrgMemberTitleAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["update_org_member_title"]
    student_id: int = Field(..., ge=1)
    display_title: Optional[str] = Field(..., max_length=64)

    @field_validator("display_title")
    @classmethod
    def _val_title(cls, v: Optional[str]) -> Optional[str]:
        return _clean_optional_display_title(v)


class RemoveOrgMemberAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["remove_org_member"]
    student_id: int = Field(..., ge=1)


class AssignActingPresidentAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["assign_acting_president"]
    student_id: int = Field(..., ge=1)


class RevokeActingPresidentAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["revoke_acting_president"]
    student_id: int = Field(..., ge=1)


class AddOrgGroupLeaderAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["add_org_group_leader"]
    student_id: int = Field(..., ge=1)
    conversation_ids: list[str] = Field(..., min_length=1, max_length=10)

    @field_validator("conversation_ids")
    @classmethod
    def _val_cids(cls, v: list[str]) -> list[str]:
        return _validate_distinct_uuids(v, "conversation_ids", min_len=1, max_len=10)


class PublishActivityRequestPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["publish_activity"]
    activity_id: int = Field(..., ge=1)
    expected_version: str = Field(..., min_length=1, max_length=64)
    create_group: bool = True

    @field_validator("expected_version")
    @classmethod
    def _val_ver(cls, v: str) -> str:
        return _clean_non_blank(v, "expected_version", min_len=1, max_len=64)


class GrantPowerRequestPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["grant_org_member_powers"]
    preset_id: Optional[str] = Field(default=None, max_length=64)
    powers: Optional[list[str]] = None
    expires_at: Optional[datetime] = None

    @field_validator("preset_id")
    @classmethod
    def _val_preset(cls, v: Optional[str]) -> Optional[str]:
        return _validate_preset_id(v)

    @field_validator("powers")
    @classmethod
    def _val_powers(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        return _validate_catalog_powers(v)

    @field_validator("expires_at")
    @classmethod
    def _val_expires(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v, "expires_at") if v is not None else None

    @model_validator(mode="after")
    def _check_add_rules(self) -> "GrantPowerRequestPayload":
        if (self.preset_id is None) == (self.powers is None):
            raise ValueError("Provide exactly one of 'preset_id' or 'powers'")
        if self.powers is not None and len(self.powers) < 1:
            raise ValueError("'powers' must contain at least 1 power")
        return self


class GroupLeaderRequestPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["add_org_group_leader"]
    conversation_ids: list[str] = Field(..., min_length=1, max_length=10)

    @field_validator("conversation_ids")
    @classmethod
    def _val_cids(cls, v: list[str]) -> list[str]:
        return _validate_distinct_uuids(v, "conversation_ids", min_len=1, max_len=10)


class PostNoticeRequestPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["post_group_notice"]
    conversation_ids: list[str] = Field(..., min_length=1, max_length=10)
    title: Optional[str] = Field(default=None, max_length=120)
    text: str = Field(..., min_length=1, max_length=2000)
    save_as_knowledge: bool = False
    knowledge_topic: Optional[str] = Field(default=None, max_length=120)
    knowledge_statement: Optional[str] = Field(default=None, max_length=1000)
    knowledge_activity_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("conversation_ids")
    @classmethod
    def _val_cids(cls, v: list[str]) -> list[str]:
        return _validate_distinct_uuids(v, "conversation_ids", min_len=1, max_len=10)

    @model_validator(mode="after")
    def _validate_notice(self) -> "PostNoticeRequestPayload":
        self.title = _clean_optional_non_blank(
            self.title, "title", max_len=120, max_bytes=_MAX_NOTICE_TITLE_BYTES
        )
        self.text = _clean_non_blank(self.text, "text", min_len=1, max_len=2000)
        wire = format_notice_wire_text(self.title, self.text)
        if len(wire.encode("utf-8")) > _MAX_WIRE_TEXT_BYTES:
            raise ValueError(
                f"Formatted notice text exceeds {_MAX_WIRE_TEXT_BYTES} UTF-8 bytes"
            )
        self.knowledge_topic = _clean_optional_non_blank(
            self.knowledge_topic, "knowledge_topic", max_len=120
        )
        self.knowledge_statement = _clean_optional_non_blank(
            self.knowledge_statement, "knowledge_statement", max_len=1000
        )
        if not self.save_as_knowledge and (
            self.knowledge_topic is not None
            or self.knowledge_statement is not None
            or self.knowledge_activity_id is not None
        ):
            raise ValueError(
                "knowledge_topic, knowledge_statement, and knowledge_activity_id must be "
                "omitted or null when save_as_knowledge is false"
            )
        return self


class SchedulablePostNoticeRequestPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["post_group_notice"]
    conversation_ids: list[str] = Field(..., min_length=1, max_length=10)
    title: Optional[str] = Field(default=None, max_length=120)
    text: str = Field(..., min_length=1, max_length=2000)
    save_as_knowledge: bool = False
    knowledge_topic: Optional[str] = Field(default=None, max_length=120)
    knowledge_statement: Optional[str] = Field(default=None, max_length=1000)
    knowledge_activity_id: Optional[int] = Field(default=None, ge=1)
    linked_activity_id: Optional[int] = Field(default=None, ge=1)
    expected_facts_version: Optional[str] = Field(default=None, max_length=64)

    @field_validator("conversation_ids")
    @classmethod
    def _val_cids(cls, v: list[str]) -> list[str]:
        return _validate_distinct_uuids(v, "conversation_ids", min_len=1, max_len=10)

    @field_validator("linked_activity_id", mode="before")
    @classmethod
    def _val_laid_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "linked_activity_id")

    @field_validator("knowledge_activity_id", mode="before")
    @classmethod
    def _val_kaid_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "knowledge_activity_id")

    @field_validator("expected_facts_version")
    @classmethod
    def _val_facts_ver(cls, v: Optional[str]) -> Optional[str]:
        return _validate_facts_version(v)

    @model_validator(mode="after")
    def _validate_notice(self) -> "SchedulablePostNoticeRequestPayload":
        if self.title is not None:
            self.title = _clean_optional_non_blank(
                self.title, "title", max_len=120, max_bytes=_MAX_NOTICE_TITLE_BYTES
            )
        self.text = _clean_non_blank(self.text, "text", min_len=1, max_len=2000)
        wire = format_notice_wire_text(self.title, self.text)
        if len(wire.encode("utf-8")) > _MAX_WIRE_TEXT_BYTES:
            raise ValueError(f"Formatted notice text exceeds {_MAX_WIRE_TEXT_BYTES} UTF-8 bytes")
        if self.knowledge_topic is not None:
            self.knowledge_topic = _clean_optional_non_blank(
                self.knowledge_topic, "knowledge_topic", max_len=120
            )
        if self.knowledge_statement is not None:
            self.knowledge_statement = _clean_optional_non_blank(
                self.knowledge_statement, "knowledge_statement", max_len=1000
            )
        if not self.save_as_knowledge and (
            self.knowledge_topic is not None
            or self.knowledge_statement is not None
            or self.knowledge_activity_id is not None
        ):
            raise ValueError(
                "knowledge_topic, knowledge_statement, and knowledge_activity_id must be "
                "omitted or null when save_as_knowledge is false"
            )
        if self.linked_activity_id is not None:
            if self.expected_facts_version is None:
                raise ValueError(
                    "expected_facts_version is required when linked_activity_id is set"
                )
        elif self.expected_facts_version is not None:
            raise ValueError(
                "expected_facts_version must be omitted when linked_activity_id is null"
            )
        return self


# ------------------------------------------------------------------
# V3 Slice 1 Composable Scheduler Triggers & Actions (`extra="forbid"`)
# ------------------------------------------------------------------


class AtTimeTrigger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["at_time"]
    run_at: datetime

    @field_validator("run_at")
    @classmethod
    def _val_run_at(cls, v: datetime) -> datetime:
        return _ensure_utc(v, "run_at")


class RelativeToEventTrigger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["relative_to_event"]
    activity_id: int = Field(..., ge=1)
    session_id: Optional[int] = Field(default=None, ge=1)
    anchor: RelativeAnchorLiteral
    offset_minutes: int = Field(..., ge=-43200, le=43200)
    expected_resolved_run_at: datetime

    @field_validator("activity_id", mode="before")
    @classmethod
    def _val_aid_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "activity_id")

    @field_validator("session_id", mode="before")
    @classmethod
    def _val_sid_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "session_id")

    @field_validator("offset_minutes", mode="before")
    @classmethod
    def _val_offset_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "offset_minutes")

    @field_validator("expected_resolved_run_at")
    @classmethod
    def _val_expected_run_at(cls, v: datetime) -> datetime:
        return _ensure_utc(v, "expected_resolved_run_at")

    @model_validator(mode="after")
    def _validate_session_anchor(self) -> "RelativeToEventTrigger":
        if self.anchor in ("session_start", "session_end"):
            if self.session_id is None:
                raise ValueError(
                    "session_id is required when anchor is 'session_start' or 'session_end'"
                )
        elif self.session_id is not None:
            raise ValueError(
                "session_id must be omitted unless anchor is 'session_start' or 'session_end'"
            )
        return self


class AfterScheduleTrigger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["after_schedule"]
    depends_on_ref: str = Field(..., pattern=r"^[a-z0-9_-]{1,32}$")
    delay_minutes: int = Field(default=0, ge=0, le=10080)

    @field_validator("delay_minutes", mode="before")
    @classmethod
    def _val_delay_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "delay_minutes")


ScheduleTrigger = Annotated[
    AtTimeTrigger | RelativeToEventTrigger | AfterScheduleTrigger,
    Field(discriminator="type"),
]

EditableScheduleTrigger = Annotated[
    AtTimeTrigger | RelativeToEventTrigger,
    Field(discriminator="type"),
]


class SchedulablePostGroupNoticeAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["post_group_notice"]
    conversation_ids: list[str] = Field(default_factory=list, max_length=10)
    title: Optional[str] = Field(default=None, max_length=120)
    text: str = Field(..., min_length=1, max_length=2000)
    save_as_knowledge: bool = False
    knowledge_topic: Optional[str] = Field(default=None, max_length=120)
    knowledge_statement: Optional[str] = Field(default=None, max_length=1000)
    knowledge_activity_id: Optional[int] = Field(default=None, ge=1)
    linked_activity_id: Optional[int] = Field(default=None, ge=1)
    expected_facts_version: Optional[str] = Field(default=None, max_length=64)
    include_parent_created_group: bool = False

    @field_validator("conversation_ids")
    @classmethod
    def _val_cids(cls, v: list[str]) -> list[str]:
        return _validate_distinct_uuids(v, "conversation_ids", min_len=0, max_len=10)

    @field_validator("linked_activity_id", mode="before")
    @classmethod
    def _val_laid_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "linked_activity_id")

    @field_validator("knowledge_activity_id", mode="before")
    @classmethod
    def _val_kaid_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "knowledge_activity_id")

    @field_validator("expected_facts_version")
    @classmethod
    def _val_facts_ver(cls, v: Optional[str]) -> Optional[str]:
        return _validate_facts_version(v)

    @model_validator(mode="after")
    def _validate_notice(self) -> "SchedulablePostGroupNoticeAction":
        total_targets = len(self.conversation_ids) + (1 if self.include_parent_created_group else 0)
        if not (1 <= total_targets <= 10):
            raise ValueError(
                "Total notice targets (conversation_ids + include_parent_created_group) "
                "must be between 1 and 10"
            )
        if self.title is not None:
            self.title = _clean_optional_non_blank(
                self.title, "title", max_len=120, max_bytes=_MAX_NOTICE_TITLE_BYTES
            )
        self.text = _clean_non_blank(self.text, "text", min_len=1, max_len=2000)
        wire = format_notice_wire_text(self.title, self.text)
        if len(wire.encode("utf-8")) > _MAX_WIRE_TEXT_BYTES:
            raise ValueError(f"Formatted notice text exceeds {_MAX_WIRE_TEXT_BYTES} UTF-8 bytes")
        if self.knowledge_topic is not None:
            self.knowledge_topic = _clean_optional_non_blank(
                self.knowledge_topic, "knowledge_topic", max_len=120
            )
        if self.knowledge_statement is not None:
            self.knowledge_statement = _clean_optional_non_blank(
                self.knowledge_statement, "knowledge_statement", max_len=1000
            )
        if not self.save_as_knowledge and (
            self.knowledge_topic is not None
            or self.knowledge_statement is not None
            or self.knowledge_activity_id is not None
        ):
            raise ValueError(
                "knowledge_topic, knowledge_statement, and knowledge_activity_id must be "
                "omitted or null when save_as_knowledge is false"
            )
        if self.linked_activity_id is not None:
            if self.expected_facts_version is None:
                raise ValueError(
                    "expected_facts_version is required when linked_activity_id is set"
                )
        elif self.expected_facts_version is not None:
            raise ValueError(
                "expected_facts_version must be omitted when linked_activity_id is null"
            )
        return self


SchedulableAction = Annotated[
    SchedulablePostGroupNoticeAction
    | PublishActivityAction
    | UpdateActivityAction
    | AddSessionAction
    | UpdateSessionAction
    | CreateAttendanceWindowAction
    | ExtendAttendanceWindowAction
    | ActivateAttendanceWindowAction
    | DeactivateAttendanceWindowAction
    | AssignSessionVolunteersAction
    | RemoveSessionVolunteerAction
    | AddGroupKnowledgeAction
    | UpdateGroupKnowledgeAction
    | RemoveGroupKnowledgeAction,
    Field(discriminator="type"),
]

SCHEDULABLE_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "post_group_notice",
        "publish_activity",
        "update_activity",
        "add_session",
        "update_session",
        "create_attendance_window",
        "extend_attendance_window",
        "activate_attendance_window",
        "deactivate_attendance_window",
        "assign_session_volunteers",
        "remove_session_volunteer",
        "add_group_knowledge",
        "update_group_knowledge",
        "remove_group_knowledge",
    }
)
VERSIONED_SCHEDULE_ACTION_TYPES: frozenset[str] = frozenset(
    {"publish_activity", "update_activity", "add_session", "update_session"}
)
FACT_MUTATING_SCHEDULE_ACTION_TYPES: frozenset[str] = frozenset(
    {"update_activity", "add_session", "update_session"}
)


class ScheduleActionAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["schedule_action"]
    step_ref: Optional[str] = Field(default=None, pattern=r"^[a-z0-9_-]{1,32}$")
    title: str = Field(..., min_length=1, max_length=160)
    trigger: ScheduleTrigger
    action: SchedulableAction
    stale_policy: Optional[StalePolicyLiteral] = None

    @model_validator(mode="after")
    def _validate_schedule_action(self) -> "ScheduleActionAction":
        self.title = _clean_non_blank(self.title, "title", min_len=1, max_len=160)

        requires_pause = self.action.type in VERSIONED_SCHEDULE_ACTION_TYPES or (
            isinstance(self.action, SchedulablePostGroupNoticeAction)
            and self.action.linked_activity_id is not None
        )
        if requires_pause and self.stale_policy == "auto_shift_only":
            raise ValueError(
                "stale_policy='auto_shift_only' is not allowed for versioned activity actions "
                "or activity-linked notices"
            )
        if self.stale_policy is None:
            self.stale_policy = "pause_on_change" if requires_pause else "auto_shift_only"

        if (
            isinstance(self.action, PublishActivityAction)
            and self.action.post_publish_notice is not None
        ):
            raise ValueError(
                "Scheduled publish_activity cannot set post_publish_notice; "
                "chain a scheduled post_group_notice with after_schedule instead"
            )
        if isinstance(self.action, PublishActivityAction) and self.action.publish_children:
            raise ValueError(
                "Scheduled publish_activity does not support publish_children=true"
            )

        if (
            isinstance(self.trigger, RelativeToEventTrigger)
            and isinstance(self.action, CreateAttendanceWindowAction)
            and not self.action.is_live
        ):
            raise ValueError(
                "fixed_window_relative_unsupported: fixed attendance windows (is_live=false) "
                "cannot use relative_to_event triggers"
            )

        if (
            isinstance(self.action, SchedulablePostGroupNoticeAction)
            and self.action.include_parent_created_group
            and not isinstance(self.trigger, AfterScheduleTrigger)
        ):
            raise ValueError(
                "include_parent_created_group is only allowed when trigger.type='after_schedule'"
            )

        if isinstance(self.trigger, RelativeToEventTrigger):
            if isinstance(self.action, SchedulablePostGroupNoticeAction):
                if self.action.linked_activity_id != self.trigger.activity_id:
                    raise ValueError(
                        "activity_mismatch: post_group_notice with relative_to_event trigger "
                        "must set linked_activity_id equal to trigger.activity_id"
                    )
            else:
                inner_aid = getattr(self.action, "activity_id", None)
                if inner_aid is not None and inner_aid != self.trigger.activity_id:
                    raise ValueError(
                        "activity_mismatch: trigger.activity_id must match inner action activity_id"
                    )

        return self


class RescheduleScheduledActionAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["reschedule_scheduled_action"]
    scheduled_action_id: str
    expected_edit_rev: int = Field(..., ge=1)
    trigger: Optional[EditableScheduleTrigger] = None
    delay_minutes: Optional[int] = Field(default=None, ge=0, le=10080)
    updated_notice_title: Optional[str] = Field(default=None, max_length=120)
    updated_notice_text: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("scheduled_action_id")
    @classmethod
    def _val_sid(cls, v: str) -> str:
        return _validate_uuid_str(v, "scheduled_action_id")

    @field_validator("expected_edit_rev", mode="before")
    @classmethod
    def _val_rev_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "expected_edit_rev")

    @field_validator("delay_minutes", mode="before")
    @classmethod
    def _val_delay_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "delay_minutes")

    @model_validator(mode="after")
    def _validate_reschedule(self) -> "RescheduleScheduledActionAction":
        mutable = {"trigger", "delay_minutes", "updated_notice_title", "updated_notice_text"}
        if not (self.model_fields_set & mutable):
            raise ValueError(
                "At least one of trigger, delay_minutes, updated_notice_title, or "
                "updated_notice_text is required"
            )
        if "trigger" in self.model_fields_set and self.trigger is None:
            raise ValueError("'trigger' cannot be null")
        if "delay_minutes" in self.model_fields_set and self.delay_minutes is None:
            raise ValueError("'delay_minutes' cannot be null")
        if "updated_notice_text" in self.model_fields_set and self.updated_notice_text is None:
            raise ValueError("'updated_notice_text' cannot be null")
        if self.trigger is not None and self.delay_minutes is not None:
            raise ValueError("Cannot provide both 'trigger' and 'delay_minutes'")
        if self.updated_notice_title is not None:
            if not self.updated_notice_title.strip():
                self.updated_notice_title = None
            else:
                self.updated_notice_title = _clean_optional_non_blank(
                    self.updated_notice_title,
                    "updated_notice_title",
                    max_len=120,
                    max_bytes=_MAX_NOTICE_TITLE_BYTES,
                )
        if self.updated_notice_text is not None:
            self.updated_notice_text = _clean_non_blank(
                self.updated_notice_text,
                "updated_notice_text",
                min_len=1,
                max_len=2000,
                max_bytes=_MAX_WIRE_TEXT_BYTES,
            )
            wire = format_notice_wire_text(self.updated_notice_title, self.updated_notice_text)
            if len(wire.encode("utf-8")) > _MAX_WIRE_TEXT_BYTES:
                raise ValueError(
                    f"Formatted notice text exceeds {_MAX_WIRE_TEXT_BYTES} UTF-8 bytes"
                )
        return self


class CancelScheduledActionAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["cancel_scheduled_action"]
    scheduled_action_id: str
    expected_edit_rev: int = Field(..., ge=1)

    @field_validator("scheduled_action_id")
    @classmethod
    def _val_sid(cls, v: str) -> str:
        return _validate_uuid_str(v, "scheduled_action_id")

    @field_validator("expected_edit_rev", mode="before")
    @classmethod
    def _val_rev_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "expected_edit_rev")


class ResumeScheduledActionAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["resume_scheduled_action"]
    scheduled_action_id: str
    expected_edit_rev: int = Field(..., ge=1)
    trigger: Optional[EditableScheduleTrigger] = None
    updated_notice_title: Optional[str] = Field(default=None, max_length=120)
    updated_notice_text: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("scheduled_action_id")
    @classmethod
    def _val_sid(cls, v: str) -> str:
        return _validate_uuid_str(v, "scheduled_action_id")

    @field_validator("expected_edit_rev", mode="before")
    @classmethod
    def _val_rev_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "expected_edit_rev")

    @model_validator(mode="after")
    def _validate_resume(self) -> "ResumeScheduledActionAction":
        if "trigger" in self.model_fields_set and self.trigger is None:
            raise ValueError("'trigger' cannot be null")
        if "updated_notice_text" in self.model_fields_set and self.updated_notice_text is None:
            raise ValueError("'updated_notice_text' cannot be null")
        if self.updated_notice_title is not None:
            if not self.updated_notice_title.strip():
                self.updated_notice_title = None
            else:
                self.updated_notice_title = _clean_optional_non_blank(
                    self.updated_notice_title,
                    "updated_notice_title",
                    max_len=120,
                    max_bytes=_MAX_NOTICE_TITLE_BYTES,
                )
        if self.updated_notice_text is not None:
            self.updated_notice_text = _clean_non_blank(
                self.updated_notice_text,
                "updated_notice_text",
                min_len=1,
                max_len=2000,
                max_bytes=_MAX_WIRE_TEXT_BYTES,
            )
            wire = format_notice_wire_text(self.updated_notice_title, self.updated_notice_text)
            if len(wire.encode("utf-8")) > _MAX_WIRE_TEXT_BYTES:
                raise ValueError(
                    f"Formatted notice text exceeds {_MAX_WIRE_TEXT_BYTES} UTF-8 bytes"
                )
        return self


ScheduleActionRequestInnerAction = Annotated[
    PublishActivityRequestPayload | SchedulablePostNoticeRequestPayload,
    Field(discriminator="type"),
]


class ScheduleActionRequestPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["schedule_action"]
    title: str = Field(..., min_length=1, max_length=160)
    trigger: EditableScheduleTrigger
    action: ScheduleActionRequestInnerAction

    @model_validator(mode="after")
    def _validate_request(self) -> "ScheduleActionRequestPayload":
        self.title = _clean_non_blank(self.title, "title", min_len=1, max_len=160)
        if isinstance(self.trigger, RelativeToEventTrigger):
            if isinstance(self.action, PublishActivityRequestPayload):
                if self.action.activity_id != self.trigger.activity_id:
                    raise ValueError(
                        "activity_mismatch: trigger.activity_id must match "
                        "publish_activity.activity_id"
                    )
            elif self.action.linked_activity_id != self.trigger.activity_id:
                raise ValueError(
                    "activity_mismatch: post_group_notice with relative_to_event trigger "
                    "must set linked_activity_id equal to trigger.activity_id"
                )
        return self


MemberRequestInnerAction = Annotated[
    PublishActivityRequestPayload
    | GrantPowerRequestPayload
    | GroupLeaderRequestPayload
    | PostNoticeRequestPayload
    | ScheduleActionRequestPayload,
    Field(discriminator="type"),
]


class SubmitPresidentRequestAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["submit_president_request"]
    reason: str = Field(..., min_length=1, max_length=500)
    requested_action: MemberRequestInnerAction

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, v: str) -> str:
        return _clean_non_blank(v, "reason", min_len=1, max_len=500, max_bytes=_MAX_REASON_BYTES)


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
    | RemoveSessionVolunteerAction
    | PostGroupNoticeAction
    | AnswerGroupEscalationAction
    | ResolveGroupConflictAction
    | DismissGroupEscalationAction
    | AddGroupKnowledgeAction
    | UpdateGroupKnowledgeAction
    | RemoveGroupKnowledgeAction
    | AddOrgMemberAction
    | UpdateOrgMemberPowersAction
    | UpdateOrgMemberTitleAction
    | RemoveOrgMemberAction
    | AssignActingPresidentAction
    | RevokeActingPresidentAction
    | AddOrgGroupLeaderAction
    | SubmitPresidentRequestAction
    | ScheduleActionAction
    | RescheduleScheduledActionAction
    | CancelScheduledActionAction
    | ResumeScheduledActionAction,
    Field(discriminator="type"),
]

SOLE_ACTION_TYPES: frozenset[str] = frozenset(
    {"create_activity_bundle", "post_group_notice", "submit_president_request"}
)
EXTERNAL_GROUP_OPS_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "answer_group_escalation",
        "resolve_group_conflict",
        "dismiss_group_escalation",
        "add_group_knowledge",
        "update_group_knowledge",
        "remove_group_knowledge",
        "add_org_group_leader",
    }
)
SCHEDULE_CREATION_ACTION_TYPES: frozenset[str] = frozenset({"schedule_action"})
SCHEDULE_MANAGEMENT_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "reschedule_scheduled_action",
        "cancel_scheduled_action",
        "resume_scheduled_action",
    }
)
SCHEDULER_ACTION_TYPES: frozenset[str] = (
    SCHEDULE_CREATION_ACTION_TYPES | SCHEDULE_MANAGEMENT_ACTION_TYPES
)
EXTERNAL_EXECUTION_ACTION_TYPES: frozenset[str] = (
    EXTERNAL_GROUP_OPS_ACTION_TYPES | {"post_group_notice", "submit_president_request"}
)


def _serialize_schedulable_action(action: SchedulableAction) -> dict[str, Any]:
    """Serialize inner `SchedulableAction` preserving `exclude_unset=True` on PATCH actions."""
    if isinstance(action, UpdateActivityAction):
        return {
            "type": "update_activity",
            "activity_id": action.activity_id,
            "expected_version": action.expected_version,
            "patch": action.patch.model_dump(mode="json", exclude_unset=True),
        }
    if isinstance(action, UpdateGroupKnowledgeAction):
        dumped = action.model_dump(mode="json", exclude_unset=True)
        dumped["type"] = "update_group_knowledge"
        dumped["group_id"] = action.group_id
        dumped["item_id"] = action.item_id
        return dumped
    return action.model_dump(mode="json")


def serialize_v2_action(action: V2Action) -> dict[str, Any]:
    """Serialize a typed `V2Action` matching AI Engine's recursive `exclude_unset=True` C7 rules."""
    if isinstance(action, UpdateActivityAction):
        return {
            "type": "update_activity",
            "activity_id": action.activity_id,
            "expected_version": action.expected_version,
            "patch": action.patch.model_dump(mode="json", exclude_unset=True),
        }
    if isinstance(action, UpdateGroupKnowledgeAction):
        dumped = action.model_dump(mode="json", exclude_unset=True)
        dumped["type"] = "update_group_knowledge"
        dumped["group_id"] = action.group_id
        dumped["item_id"] = action.item_id
        return dumped
    if isinstance(action, ScheduleActionAction):
        dumped = action.model_dump(mode="json", exclude={"action"})
        dumped["action"] = _serialize_schedulable_action(action.action)
        return dumped
    if isinstance(action, RescheduleScheduledActionAction):
        dumped = action.model_dump(mode="json", exclude_unset=True)
        dumped["type"] = "reschedule_scheduled_action"
        dumped["scheduled_action_id"] = action.scheduled_action_id
        dumped["expected_edit_rev"] = action.expected_edit_rev
        if action.trigger is not None and isinstance(dumped.get("trigger"), dict):
            dumped["trigger"]["type"] = action.trigger.type
        return dumped
    if isinstance(action, ResumeScheduledActionAction):
        dumped = action.model_dump(mode="json", exclude_unset=True)
        dumped["type"] = "resume_scheduled_action"
        dumped["scheduled_action_id"] = action.scheduled_action_id
        dumped["expected_edit_rev"] = action.expected_edit_rev
        if action.trigger is not None and isinstance(dumped.get("trigger"), dict):
            dumped["trigger"]["type"] = action.trigger.type
        return dumped
    if isinstance(action, SubmitPresidentRequestAction) and isinstance(
        action.requested_action, ScheduleActionRequestPayload
    ):
        req = action.requested_action
        req_dumped = req.model_dump(mode="json", exclude_unset=True)
        req_dumped["type"] = "schedule_action"
        req_dumped["title"] = req.title
        trig_dumped = req.trigger.model_dump(mode="json", exclude_unset=True)
        trig_dumped["type"] = req.trigger.type
        req_dumped["trigger"] = trig_dumped
        inner_dumped = req.action.model_dump(mode="json", exclude_unset=True)
        inner_dumped["type"] = req.action.type
        req_dumped["action"] = inner_dumped
        return {
            "type": "submit_president_request",
            "reason": action.reason,
            "requested_action": req_dumped,
        }
    return action.model_dump(mode="json")


def _validate_schedule_creation_bundle(items: Sequence[ScheduleActionAction]) -> None:
    steps_by_ref: dict[str, ScheduleActionAction] = {}
    children_per_parent: dict[str, int] = {}
    versioned_activity_ids: set[int] = set()
    messaging_targets: set[str] = set()

    for item in items:
        if item.step_ref is not None and item.step_ref in steps_by_ref:
            raise ValueError(
                f"duplicate_step_ref: duplicate step_ref {item.step_ref!r} in schedule bundle"
            )

        if isinstance(item.trigger, AfterScheduleTrigger):
            parent_ref = item.trigger.depends_on_ref
            parent = steps_by_ref.get(parent_ref)
            if parent is None:
                raise ValueError(
                    f"invalid_depends_on_ref: depends_on_ref {parent_ref!r} must reference an "
                    "earlier step_ref in this bundle"
                )
            if isinstance(parent.trigger, AfterScheduleTrigger):
                raise ValueError(
                    f"chain_depth_exceeded: depends_on_ref {parent_ref!r} cannot chain off "
                    "another after_schedule step (max chain depth is 1)"
                )
            children_per_parent[parent_ref] = children_per_parent.get(parent_ref, 0) + 1
            if children_per_parent[parent_ref] > 5:
                raise ValueError(
                    f"chain_children_limit_exceeded: parent step {parent_ref!r} may have at "
                    "most 5 chained child steps"
                )

            if isinstance(item.action, SchedulablePostGroupNoticeAction):
                if item.action.include_parent_created_group:
                    if not (
                        isinstance(parent.action, PublishActivityAction)
                        and parent.action.create_group
                    ):
                        raise ValueError(
                            "invalid_parent_created_group: include_parent_created_group requires "
                            "parent step to be publish_activity with create_group=true"
                        )
                    if item.action.linked_activity_id != parent.action.activity_id:
                        raise ValueError(
                            "activity_mismatch: post_group_notice with "
                            "include_parent_created_group=true must set linked_activity_id equal "
                            "to parent publish_activity.activity_id"
                        )
                if (
                    item.action.linked_activity_id is not None
                    and parent.action.type in FACT_MUTATING_SCHEDULE_ACTION_TYPES
                    and getattr(parent.action, "activity_id", None)
                    == item.action.linked_activity_id
                ):
                    raise ValueError(
                        "cannot_chain_notice_after_fact_mutation: cannot chain an activity-linked "
                        "post_group_notice after update_activity/add_session/update_session on "
                        "the same activity"
                    )

        if item.action.type in VERSIONED_SCHEDULE_ACTION_TYPES:
            aid = getattr(item.action, "activity_id", None)
            if isinstance(aid, int):
                if aid in versioned_activity_ids:
                    raise ValueError(
                        f"duplicate_activity_mutation_in_bundle: at most one versioned "
                        f"activity/session mutation per activity_id ({aid}) is allowed"
                    )
                versioned_activity_ids.add(aid)

        if isinstance(item.action, SchedulablePostGroupNoticeAction):
            messaging_targets.update(item.action.conversation_ids)
            if item.action.include_parent_created_group and isinstance(
                item.trigger, AfterScheduleTrigger
            ):
                messaging_targets.add(f"parent_created:{item.trigger.depends_on_ref}")
        elif isinstance(item.action, AddGroupKnowledgeAction):
            messaging_targets.update(item.action.group_ids)
        elif isinstance(item.action, (UpdateGroupKnowledgeAction, RemoveGroupKnowledgeAction)):
            messaging_targets.add(item.action.group_id)

        if item.step_ref is not None:
            steps_by_ref[item.step_ref] = item

    if len(messaging_targets) > 10:
        raise ValueError(
            "bundle_target_limit_exceeded: schedule bundle may reference at most 10 distinct "
            "Messaging targets"
        )


def _validate_schedule_management_bundle(
    items: Sequence[
        RescheduleScheduledActionAction | CancelScheduledActionAction | ResumeScheduledActionAction
    ],
) -> None:
    seen_ids: set[str] = set()
    for item in items:
        if item.scheduled_action_id in seen_ids:
            raise ValueError(
                f"duplicate_schedule_target: duplicate scheduled_action_id "
                f"{item.scheduled_action_id!r} in schedule management bundle"
            )
        seen_ids.add(item.scheduled_action_id)


# ------------------------------------------------------------------
# `/ai-tools/v2/*` Response & Request DTOs (`extra="forbid"`)
# ------------------------------------------------------------------


class OrganizerOrgContextOut(BaseModel):
    """Wire DTO for `GET /ai-tools/v2/users/{user_id}/context` (V3-M2 widened)."""

    model_config = ConfigDict(extra="forbid")

    org_id: int
    name: str
    role: Literal["PRESIDENT", "MEMBER", "ADMIN"]
    is_acting: bool
    display_title: Optional[str] = None
    powers: list[str]
    can_manage_members: bool = False
    can_manage_acting_presidents: bool = False


class OrgGroupSummaryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str
    conversation_id: str
    name: str
    activity_id: Optional[int] = None
    assistant_enabled: bool
    linked_activity_ids: list[int] = Field(default_factory=list)
    member_count: Optional[int] = None
    caller_is_member: bool
    caller_role: Optional[Literal["manager", "member"]] = None
    can_post_notice: bool
    can_manage_assistant: bool
    membership_lookup_failed: bool = False
    group_kind: Literal["org", "activity"] = "org"
    activity_title: Optional[str] = None
    is_recent_activity_group: bool = False
    created_at: Optional[datetime] = None


class OrgGroupsListOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: int
    groups: list[OrgGroupSummaryOut] = Field(default_factory=list)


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
    parent_activity_id: Optional[int] = None
    role_label: Optional[str] = None
    related_role_count: int = 0
    team_size_min: Optional[int] = None
    team_size_max: Optional[int] = None
    max_teams: Optional[int] = None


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


class OrganizerRelatedRoleOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    activity_id: int
    role_label: str
    title: str
    status: str
    entry_mode: str
    registration_mode: str
    max_participants: Optional[int] = None
    has_waitlist: bool = False
    waitlist_max: Optional[int] = None
    team_size_min: Optional[int] = None
    team_size_max: Optional[int] = None
    max_teams: Optional[int] = None
    max_waitlisted_teams: Optional[int] = None
    team_grace_seconds: Optional[int] = None
    registered_count: int = 0
    waitlist_count: int = 0
    eligible_session_numbers: list[int] = Field(default_factory=list)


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
    parent_activity_id: Optional[int] = None
    role_label: Optional[str] = None
    related_roles: list[OrganizerRelatedRoleOut] = Field(default_factory=list)
    team_size_min: Optional[int] = None
    team_size_max: Optional[int] = None
    max_teams: Optional[int] = None
    max_waitlisted_teams: Optional[int] = None
    team_grace_seconds: Optional[int] = None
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
    facts_version: str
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
        for sole_type in SOLE_ACTION_TYPES:
            if any(action.type == sole_type for action in self.actions) and len(self.actions) != 1:
                raise ValueError(f"{sole_type} must be the sole action in a proposal")
        has_schedule_creation = any(
            action.type in SCHEDULE_CREATION_ACTION_TYPES for action in self.actions
        )
        has_schedule_management = any(
            action.type in SCHEDULE_MANAGEMENT_ACTION_TYPES for action in self.actions
        )
        has_external = any(
            action.type in EXTERNAL_GROUP_OPS_ACTION_TYPES for action in self.actions
        )
        has_core_db = any(
            action.type not in EXTERNAL_GROUP_OPS_ACTION_TYPES
            and action.type not in SOLE_ACTION_TYPES
            and action.type not in SCHEDULER_ACTION_TYPES
            for action in self.actions
        )
        active_categories = sum(
            bool(flag)
            for flag in (
                has_schedule_creation,
                has_schedule_management,
                has_external,
                has_core_db,
            )
        )
        if active_categories > 1:
            raise ValueError(
                "mixed_execution_bundle: cannot mix Core DB actions, external group/messaging "
                "actions, schedule creation actions, or schedule management actions in one proposal"
            )
        if has_schedule_creation:
            sched_items = [a for a in self.actions if isinstance(a, ScheduleActionAction)]
            _validate_schedule_creation_bundle(sched_items)
        elif has_schedule_management:
            mgmt_items = [
                a
                for a in self.actions
                if isinstance(
                    a,
                    (
                        RescheduleScheduledActionAction,
                        CancelScheduledActionAction,
                        ResumeScheduledActionAction,
                    ),
                )
            ]
            _validate_schedule_management_bundle(mgmt_items)
        launch_notice_count = sum(
            1
            for a in self.actions
            if isinstance(a, (CreateActivityBundleAction, PublishActivityAction))
            and a.post_publish_notice is not None
        )
        if launch_notice_count > 1:
            raise ValueError(
                "At most one action in a proposal may specify post_publish_notice"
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
    facts_version: Optional[str] = None


class HydratedSessionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    activity_id: int
    session_number: int
    session_date: date
    start_time: datetime
    end_time: datetime
    location: Optional[str] = None


class HydratedGroupOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str
    conversation_id: str
    name: str
    activity_id: Optional[int] = None
    assistant_enabled: bool
    member_count: Optional[int] = None
    group_kind: Literal["org", "activity"] = "org"
    activity_title: Optional[str] = None
    is_recent_activity_group: bool = False
    created_at: Optional[datetime] = None


class HydratedEscalationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    group_id: str
    conversation_id: str
    kind: Literal["question", "conflict"]
    topic: str
    summary: str
    message_seq: Optional[int] = None


class HydratedKnowledgeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    group_id: str
    conversation_id: str
    topic: str
    statement: str


class HydratedOrgMemberOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: int
    display_title: Optional[str] = None
    is_acting_president: bool = False
    direct_powers: list[str] = Field(default_factory=list)
    effective_powers: list[str] = Field(default_factory=list)


class HydratedPowerPresetOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    direct_powers: list[str] = Field(default_factory=list)
    effective_powers: list[str] = Field(default_factory=list)


class HydratedScheduledActionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    edit_rev: int
    action_type: str
    status: ScheduledActionStatus
    trigger_type: ScheduledActionTriggerType
    run_at: Optional[datetime] = None
    run_at_local_label: Optional[str] = None
    linked_activity_id: Optional[int] = None
    pause_reason: Optional[str] = None


class HydratedEntitiesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    activities: list[HydratedActivityOut] = Field(default_factory=list)
    sessions: list[HydratedSessionOut] = Field(default_factory=list)
    students: list[StudentSearchItemOut] = Field(default_factory=list)
    groups: list[HydratedGroupOut] = Field(default_factory=list)
    escalations: list[HydratedEscalationOut] = Field(default_factory=list)
    knowledge_items: list[HydratedKnowledgeOut] = Field(default_factory=list)
    org_members: list[HydratedOrgMemberOut] = Field(default_factory=list)
    presets: list[HydratedPowerPresetOut] = Field(default_factory=list)
    scheduled_actions: list[HydratedScheduledActionOut] = Field(default_factory=list)


class ValidateProposalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valid: bool
    allowed_variants: list[ProposalVariant] = Field(default_factory=list)
    publish_blockers: list[str] = Field(default_factory=list)
    errors: list[ProposalValidationErrorItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    expected_versions: dict[str, str] = Field(default_factory=dict)
    expected_facts_versions: dict[str, str] = Field(default_factory=dict)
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
    can_manage_members: bool = False
    can_manage_acting_presidents: bool = False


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


class GroupDeliveryItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str
    conversation_id: str
    name: str
    message_id: Optional[str] = None
    seq: Optional[int] = None
    knowledge_saved: Optional[bool] = None
    knowledge_item_id: Optional[int] = None
    knowledge_error: Optional[str] = None


class GroupDeliveryErrorOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str
    conversation_id: str
    name: str
    error_code: str
    error: str


class CreatedRoleActivityOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    activity_id: int
    role_label: str
    status: str


class ProposalDecisionOverrides(BaseModel):
    model_config = ConfigDict(extra="forbid")

    send_notice: Optional[bool] = None
    selected_notice_conversation_ids: Optional[list[str]] = None
    save_as_knowledge: Optional[bool] = None
    create_group: Optional[bool] = None
    publish_children: Optional[bool] = None

    @field_validator(
        "send_notice",
        "save_as_knowledge",
        "create_group",
        "publish_children",
        mode="before",
    )
    @classmethod
    def _strict_optional_bool(cls, v: Any, info: Any) -> Any:
        if v is None:
            return None
        if not isinstance(v, bool):
            raise ValueError(f"'{info.field_name}' must be a boolean")
        return v

    @field_validator("selected_notice_conversation_ids")
    @classmethod
    def _val_selected_cids(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        if v is None:
            return None
        return _validate_distinct_uuids(
            v, "selected_notice_conversation_ids", min_len=0, max_len=25
        )


def normalize_decision_overrides(
    overrides: Optional[ProposalDecisionOverrides],
) -> Optional[ProposalDecisionOverrides]:
    """Return None when all override fields are unset/None, else a normalized copy."""
    if overrides is None:
        return None
    if (
        overrides.send_notice is None
        and overrides.selected_notice_conversation_ids is None
        and overrides.save_as_knowledge is None
        and overrides.create_group is None
        and overrides.publish_children is None
    ):
        return None
    return overrides


class ProposalExecutionResultOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    activity_id: Optional[int] = None
    activity_status: Optional[str] = None
    created_role_activity_ids: list[CreatedRoleActivityOut] = Field(default_factory=list)
    created_session_ids: list[int] = Field(default_factory=list)
    created_window_ids: list[int] = Field(default_factory=list)
    assigned_volunteer_student_ids: list[int] = Field(default_factory=list)
    group_conversation_id: Optional[str] = None
    delivered_groups: list[GroupDeliveryItemOut] = Field(default_factory=list)
    failed_groups: list[GroupDeliveryErrorOut] = Field(default_factory=list)
    affected_student_ids: list[int] = Field(default_factory=list)
    closed_escalation_ids: list[int] = Field(default_factory=list)
    closed_conflict_ids: list[int] = Field(default_factory=list)
    knowledge_item_ids: list[int] = Field(default_factory=list)
    handed_off_proposal_id: Optional[str] = None
    follow_up_suggestions: list[str] = Field(default_factory=list, max_length=3)
    scheduled_action_ids: list[str] = Field(default_factory=list)
    cancelled_scheduled_action_ids: list[str] = Field(default_factory=list)
    resumed_scheduled_action_ids: list[str] = Field(default_factory=list)
    applied_overrides: Optional[ProposalDecisionOverrides] = None


# ------------------------------------------------------------------
# V3 Slice 1 Scheduled Actions Read & H5 REST DTOs (`core-scheduler-v3.md` §3, §5)
# ------------------------------------------------------------------


class ScheduledActionSummaryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    org_id: int
    org_name: str
    title: str
    edit_rev: int
    action_type: str
    action_payload: dict[str, Any]
    trigger_type: ScheduledActionTriggerType
    run_at: Optional[datetime] = None
    run_at_local_label: Optional[str] = None
    display_timezone: str
    linked_activity_id: Optional[int] = None
    linked_activity_title: Optional[str] = None
    linked_session_id: Optional[int] = None
    relative_anchor: Optional[RelativeAnchorLiteral] = None
    offset_minutes: Optional[int] = None
    depends_on_schedule_id: Optional[str] = None
    depends_on_title: Optional[str] = None
    delay_minutes: int = 0
    stale_policy: StalePolicyLiteral
    status: ScheduledActionStatus
    pause_reason: Optional[str] = None
    attempts: int
    max_attempts: int
    execution_result: Optional[ProposalExecutionResultOut] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    executed_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    created_at: datetime


class ScheduledActionEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    event_type: ScheduledActionEventType
    edit_rev: int
    from_status: Optional[ScheduledActionStatus] = None
    to_status: ScheduledActionStatus
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ScheduledActionDetailOut(ScheduledActionSummaryOut):
    model_config = ConfigDict(extra="forbid")

    events: list[ScheduledActionEventOut] = Field(default_factory=list)


class ScheduledActionsListOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ScheduledActionSummaryOut] = Field(default_factory=list)
    total: int


class PatchScheduledActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_edit_rev: int = Field(..., ge=1)
    trigger: Optional[EditableScheduleTrigger] = None
    delay_minutes: Optional[int] = Field(default=None, ge=0, le=10080)
    updated_notice_title: Optional[str] = Field(default=None, max_length=120)
    updated_notice_text: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("expected_edit_rev", mode="before")
    @classmethod
    def _val_rev_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "expected_edit_rev")

    @field_validator("delay_minutes", mode="before")
    @classmethod
    def _val_delay_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "delay_minutes")

    @model_validator(mode="after")
    def _validate_patch(self) -> "PatchScheduledActionRequest":
        mutable = {"trigger", "delay_minutes", "updated_notice_title", "updated_notice_text"}
        if not (self.model_fields_set & mutable):
            raise ValueError(
                "At least one of trigger, delay_minutes, updated_notice_title, or "
                "updated_notice_text is required"
            )
        if "trigger" in self.model_fields_set and self.trigger is None:
            raise ValueError("'trigger' cannot be null")
        if "delay_minutes" in self.model_fields_set and self.delay_minutes is None:
            raise ValueError("'delay_minutes' cannot be null")
        if "updated_notice_text" in self.model_fields_set and self.updated_notice_text is None:
            raise ValueError("'updated_notice_text' cannot be null")
        if self.trigger is not None and self.delay_minutes is not None:
            raise ValueError("Cannot provide both 'trigger' and 'delay_minutes'")
        if self.updated_notice_title is not None:
            if not self.updated_notice_title.strip():
                self.updated_notice_title = None
            else:
                self.updated_notice_title = _clean_optional_non_blank(
                    self.updated_notice_title,
                    "updated_notice_title",
                    max_len=120,
                    max_bytes=_MAX_NOTICE_TITLE_BYTES,
                )
        if self.updated_notice_text is not None:
            self.updated_notice_text = _clean_non_blank(
                self.updated_notice_text,
                "updated_notice_text",
                min_len=1,
                max_len=2000,
                max_bytes=_MAX_WIRE_TEXT_BYTES,
            )
            wire = format_notice_wire_text(self.updated_notice_title, self.updated_notice_text)
            if len(wire.encode("utf-8")) > _MAX_WIRE_TEXT_BYTES:
                raise ValueError(
                    f"Formatted notice text exceeds {_MAX_WIRE_TEXT_BYTES} UTF-8 bytes"
                )
        return self


class ResumeScheduledActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_edit_rev: int = Field(..., ge=1)
    trigger: Optional[EditableScheduleTrigger] = None
    updated_notice_title: Optional[str] = Field(default=None, max_length=120)
    updated_notice_text: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("expected_edit_rev", mode="before")
    @classmethod
    def _val_rev_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "expected_edit_rev")

    @model_validator(mode="after")
    def _validate_resume(self) -> "ResumeScheduledActionRequest":
        if "trigger" in self.model_fields_set and self.trigger is None:
            raise ValueError("'trigger' cannot be null")
        if "updated_notice_text" in self.model_fields_set and self.updated_notice_text is None:
            raise ValueError("'updated_notice_text' cannot be null")
        if self.updated_notice_title is not None:
            if not self.updated_notice_title.strip():
                self.updated_notice_title = None
            else:
                self.updated_notice_title = _clean_optional_non_blank(
                    self.updated_notice_title,
                    "updated_notice_title",
                    max_len=120,
                    max_bytes=_MAX_NOTICE_TITLE_BYTES,
                )
        if self.updated_notice_text is not None:
            self.updated_notice_text = _clean_non_blank(
                self.updated_notice_text,
                "updated_notice_text",
                min_len=1,
                max_len=2000,
                max_bytes=_MAX_WIRE_TEXT_BYTES,
            )
            wire = format_notice_wire_text(self.updated_notice_title, self.updated_notice_text)
            if len(wire.encode("utf-8")) > _MAX_WIRE_TEXT_BYTES:
                raise ValueError(
                    f"Formatted notice text exceeds {_MAX_WIRE_TEXT_BYTES} UTF-8 bytes"
                )
        return self


class CancelScheduledActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_edit_rev: int = Field(..., ge=1)

    @field_validator("expected_edit_rev", mode="before")
    @classmethod
    def _val_rev_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "expected_edit_rev")


class RunNowScheduledActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_edit_rev: int = Field(..., ge=1)

    @field_validator("expected_edit_rev", mode="before")
    @classmethod
    def _val_rev_not_bool(cls, v: Any) -> Any:
        return _reject_bool_int(v, "expected_edit_rev")


class ProposalErrorOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str


class ProposalEditMetaOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edit_source: ProposalEditSource = "ai"
    ai_baseline_revision: int = Field(..., ge=1)
    user_edited_paths: list[str] = Field(default_factory=list)


class ProposalDetailOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_id: str
    conversation_id: str
    org_id: int
    org_name: str
    revision: int
    status: ProposalStatus
    origin: ProposalOrigin = "self"
    requested_by_user_id: Optional[str] = None
    requested_by_name: Optional[str] = None
    request_reason: Optional[str] = None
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
    edit_meta: Optional[ProposalEditMetaOut] = None


class ProposalDraftPatchRequest(BaseModel):
    """Strict request body for PATCH /api/messaging/assistant/proposals/{proposal_id}/draft."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(..., ge=1)
    actions: Optional[list[dict[str, Any]]] = None
    preferred_variant: Optional[ProposalVariant] = None
    reset_to_ai_baseline: bool = False

    @model_validator(mode="after")
    def _validate_patch_mode(self) -> "ProposalDraftPatchRequest":
        if self.reset_to_ai_baseline:
            if self.actions is not None:
                raise ValueError(
                    "'actions' must be omitted when 'reset_to_ai_baseline' is true"
                )
            if self.preferred_variant is not None:
                raise ValueError(
                    "'preferred_variant' must be omitted when 'reset_to_ai_baseline' is true"
                )
        else:
            if self.actions is None:
                raise ValueError(
                    "Either 'actions' or 'reset_to_ai_baseline: true' must be supplied"
                )
            if not (1 <= len(self.actions) <= 10):
                raise ValueError("'actions' must contain between 1 and 10 items")
        return self


class ProposalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(..., ge=1)
    decision: Literal["approve", "cancel"]
    variant: Optional[ProposalVariant] = None
    overrides: Optional[ProposalDecisionOverrides] = None

    @model_validator(mode="after")
    def _validate_decision_variant(self) -> "ProposalDecisionRequest":
        if self.decision == "approve" and self.variant is None:
            raise ValueError("'variant' is required when decision is 'approve'")
        if self.decision == "cancel" and self.variant is not None:
            raise ValueError("'variant' must be omitted or null when decision is 'cancel'")
        if self.decision == "cancel" and self.overrides is not None:
            raise ValueError("'overrides' is only allowed when decision is 'approve'")
        self.overrides = normalize_decision_overrides(self.overrides)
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
    origin: ProposalOrigin = "self"
    requested_by_user_id: Optional[str] = None
    requested_by_name: Optional[str] = None
    request_reason: Optional[str] = None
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
