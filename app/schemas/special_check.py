"""
Schemas for the Special Student Check feature (activity-wide).

Flow recap:
- President opens/closes a special check window on an ACTIVITY
- Registered students activate + display a rotating (30s) QR on their phones
- On-shift session volunteers scan the QR (or mark manually by student
  number/name) to flag the student as SPECIAL for the activity
- Being special is a FLAG ONLY - it never affects stamps
"""
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


# ==================== President: window management ====================

class SpecialCheckWindowResponse(BaseModel):
    """State of the activity's special check window."""
    id: int = Field(..., description="SpecialCheckWindow ID")
    activity_id: int = Field(..., description="Activity ID")
    is_open: bool = Field(..., description="True while scanning is allowed")
    opened_at: datetime = Field(..., description="When the president opened it")
    closed_at: Optional[datetime] = Field(None, description="When it was closed")
    opened_by_user_id: Optional[str] = Field(None, description="President who opened it")
    total_marked: int = Field(0, description="Students marked special so far")


class SpecialCheckWindowOpenResponse(BaseModel):
    """Response for POST .../special-checks/window/open."""
    message: str = Field(..., description="Human-readable confirmation")
    window: SpecialCheckWindowResponse = Field(..., description="The opened window")


class SpecialCheckWindowCloseResponse(BaseModel):
    """Response for POST .../special-checks/window/close."""
    message: str = Field(..., description="Human-readable confirmation")
    window: SpecialCheckWindowResponse = Field(..., description="The closed window")
    total_marked: int = Field(..., description="Total students marked during the window")


# ==================== President: marks list ====================

class SpecialCheckInfo(BaseModel):
    """One student marked special for the activity."""
    special_check_id: int = Field(..., description="SpecialCheck record ID")
    student_id: int = Field(..., description="Internal student ID (NOT the university ID)")
    university_id: str = Field(..., description="University student ID (e.g., STU-2023-0042)")
    name: str = Field(..., description="Student's full name")
    department: str = Field(..., description="Student's department")
    year: int = Field(..., description="Student's year")
    method: str = Field(..., description="How they were marked: QR_SCAN or MANUAL")
    marked_at: datetime = Field(..., description="When they were marked")
    marked_by_name: Optional[str] = Field(
        None, description="Name of the volunteer who marked them (if resolved)"
    )
    is_valid: bool = Field(True, description="False if the mark was invalidated")


class SpecialChecksListResponse(BaseModel):
    """All special marks for an activity (president view)."""
    activity_id: int = Field(..., description="Activity ID")
    activity_title: str = Field(..., description="Activity title")
    window_open: bool = Field(..., description="Whether the window is currently open")
    total: int = Field(..., description="Number of students marked")
    checks: list[SpecialCheckInfo] = Field(..., description="Marks, newest first")


# ==================== Student: rotating QR ====================

class ActivateSpecialQrResponse(BaseModel):
    """
    Response for POST /activities/{id}/special-checks/my-qr.

    IMPORTANT FOR QR GENERATION (frontend):
    - secret_key is used for HMAC token generation - keep it in memory only
    - payload  = f"{student_id}:{activity_id}:{interval}"
    - token    = first 16 hex chars of HMAC-SHA256(secret_key, payload)
    - QR payload (what you encode into the QR image) =
          f"{student_id}:{activity_id}:{token}"
    - Rotate every `rotation_interval_seconds` (30) using server_time to sync
    """
    student_id: int = Field(..., description="USE THIS for QR payload + token generation")
    activity_id: int = Field(..., description="Activity the QR is for")
    activity_title: str = Field(..., description="Activity title")
    secret_key: str = Field(..., description="64-char HMAC secret - keep private")
    rotation_interval_seconds: int = Field(
        30, description="QR rotation interval in seconds (always 30)"
    )
    server_time: int = Field(..., description="Current server Unix timestamp (UTC)")
    window_opened_at: datetime = Field(..., description="When the special window opened")


class MySpecialCheckInfo(BaseModel):
    """One "Marked Special" entry in the student's history."""
    activity_id: int = Field(..., description="Activity ID")
    activity_title: str = Field(..., description="Activity title")
    method: str = Field(..., description="QR_SCAN or MANUAL")
    marked_at: datetime = Field(..., description="When they were marked")
    marked_by_name: Optional[str] = Field(
        None, description="Name of the volunteer who marked them"
    )


class MySpecialChecksResponse(BaseModel):
    """The student's "Marked Special" history (GET /me/special-checks)."""
    total: int = Field(..., description="Number of activities they were marked special for")
    checks: list[MySpecialCheckInfo] = Field(..., description="Marks, newest first")


# ==================== Volunteer: scanning ====================

class ScanSpecialQrRequest(BaseModel):
    """Volunteer submits the raw QR payload after scanning a student's phone."""
    qr_payload: str = Field(
        ...,
        min_length=10,
        max_length=100,
        description=(
            "Raw QR payload from the student's phone, "
            'format "{student_id}:{activity_id}:{token}"'
        ),
    )


class SpecialStudentInfo(BaseModel):
    """Identifying info of the student involved in a scan/manual mark."""
    student_id: int = Field(..., description="Internal student ID")
    university_id: str = Field(..., description="University student ID")
    name: str = Field(..., description="Student's full name")
    department: str = Field(..., description="Student's department")
    year: int = Field(..., description="Student's year")


class ScanSpecialQrResponse(BaseModel):
    """
    Result of scanning a student's special QR.

    - status=MARKED: the student was just marked special
    - status=ALREADY_MARKED: duplicate scan; show `marked_at`/`marked_by_name`
      so the volunteer can tell the student they're already on the list
    """
    status: Literal["MARKED", "ALREADY_MARKED"] = Field(
        ..., description="Whether this scan created a new mark"
    )
    message: str = Field(..., description="Volunteer-friendly message")
    student: SpecialStudentInfo = Field(..., description="Who was scanned")
    method: str = Field(..., description="QR_SCAN or MANUAL")
    marked_at: datetime = Field(..., description="When they were marked (may be earlier for duplicates)")
    marked_by_name: Optional[str] = Field(
        None, description="Volunteer who marked them (earlier mark, for duplicates)"
    )


class PreviewSpecialQrResponse(BaseModel):
    """
    Result of resolving a student's special QR WITHOUT creating a mark.

    Used as a confirmation step before the volunteer commits via the scan
    endpoint. Intentionally distinct from ScanSpecialQrResponse: `marked_at`
    is null for ELIGIBLE and there is no `method` field.
    """
    status: Literal["ELIGIBLE", "ALREADY_MARKED"] = Field(
        ..., description="Whether the student can still be marked special"
    )
    message: str = Field(..., description="Volunteer-friendly message")
    student: SpecialStudentInfo = Field(..., description="Who was resolved")
    marked_at: Optional[datetime] = Field(
        None, description="Original mark time when ALREADY_MARKED, else null"
    )
    marked_by_name: Optional[str] = Field(
        None, description="Original marking volunteer when ALREADY_MARKED, else null"
    )


class ManualSpecialMarkRequest(BaseModel):
    """Volunteer manually marks a registered student by university student ID."""
    student_number: str = Field(
        ...,
        min_length=1,
        max_length=50,
        description="University student ID of the registered student (e.g., STU-2023-0042)",
    )


# ==================== President: bulk marking (window-independent) ====================

class BulkSpecialMarkRequest(BaseModel):
    """President marks many registered students special by university student ID."""
    student_numbers: list[str] = Field(
        ...,
        min_length=1,
        max_length=500,
        description="University student IDs (e.g. STU-2023-0042); duplicates are ignored",
    )


BulkSpecialMarkStatus = Literal[
    "MARKED", "ALREADY_MARKED", "NOT_FOUND", "NOT_REGISTERED"
]


class BulkSpecialMarkResult(BaseModel):
    """Outcome for one requested student ID in a bulk mark."""
    student_number: str = Field(..., description="The ID exactly as requested")
    status: BulkSpecialMarkStatus = Field(..., description="Per-ID outcome")
    message: str = Field(..., description="Human-readable outcome")
    student: Optional[SpecialStudentInfo] = Field(
        None, description="Resolved student, when the ID was found"
    )
    marked_at: Optional[datetime] = Field(
        None, description="Existing mark time when ALREADY_MARKED"
    )
    marked_by_name: Optional[str] = Field(
        None, description="Who made the existing mark when ALREADY_MARKED"
    )


class BulkSpecialMarkResponse(BaseModel):
    """Aggregate + per-ID results for a president bulk mark."""
    total: int = Field(..., description="Number of distinct IDs processed")
    marked: int = Field(..., description="New marks created")
    already_marked: int = Field(..., description="Students already on the list")
    failed: int = Field(..., description="Unknown or unregistered IDs")
    results: list[BulkSpecialMarkResult] = Field(
        ..., description="Per-ID outcomes in request order"
    )


class VolunteerSpecialStatusResponse(BaseModel):
    """
    Volunteer's view of the special check feature for an activity.

    Poll this (e.g., every 10s) to know whether the president has the
    special window open and whether your shift covers scanning.
    """
    is_on_shift: bool = Field(
        ..., description="Whether you have an active shift on a session of this activity"
    )
    window_open: bool = Field(
        ..., description="Whether the president has the special window open"
    )
    activity_id: int = Field(..., description="Activity ID")
    activity_title: str = Field(..., description="Activity title")
    server_time: int = Field(..., description="Current server Unix timestamp (UTC)")
    total_marked: int = Field(..., description="Students marked special so far")
