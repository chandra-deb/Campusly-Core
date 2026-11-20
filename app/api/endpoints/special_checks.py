"""
Special Student Check endpoints - activity-wide "special" marks.

Roles and their endpoints:
- President:   open/close the special check window, view status + marks
- Student:     activate their rotating QR, view their "Marked Special" history
- Volunteer:   scan a student's QR, mark manually, check window status
"""
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.activities import ActivityPermissionVerifier, get_activity_verifier
from app.api.dependencies.auth import get_current_user, get_student_profile
from app.api.dependencies.core import get_session
from app.api.dependencies.special_check import get_activity_special_volunteer
from app.models import Activity, SessionVolunteer, Student, User
from app.schemas.special_check import (
    ActivateSpecialQrResponse,
    BulkSpecialMarkRequest,
    BulkSpecialMarkResponse,
    ManualSpecialMarkRequest,
    MySpecialChecksResponse,
    PreviewSpecialQrResponse,
    ScanSpecialQrRequest,
    ScanSpecialQrResponse,
    SpecialCheckWindowCloseResponse,
    SpecialCheckWindowOpenResponse,
    SpecialCheckWindowResponse,
    SpecialChecksListResponse,
    VolunteerSpecialStatusResponse,
)
from app.schemas.volunteer import StudentSearchResponse
from app.services.special_check_service import SpecialCheckService
from app.services.volunteer_service import VolunteerService

# All activity-scoped routes live under /activities/{activity_id}/special-checks
activity_router = APIRouter(prefix="/activities", tags=["Special Checks"])

# Student history lives under /me
me_router = APIRouter(prefix="/me", tags=["Special Checks"])


# ==================== President: window lifecycle ====================

@activity_router.post(
    "/{activity_id}/special-checks/window/open",
    response_model=SpecialCheckWindowOpenResponse,
    status_code=201,
    summary="Open the special check window",
    responses={
        409: {"description": "A window is already open for this activity"},
    },
)
async def open_special_check_window(
    activity_id: int,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Open the activity-wide special check window (**president only**).

    While open:
    - Registered students can activate and display their rotating QR (30s)
    - On-shift volunteers can scan QRs or mark students manually

    Closing the window later immediately invalidates every student QR.
    """
    activity = await verifier.verify_modification_permission(activity_id)
    return await SpecialCheckService.open_window(
        session=db,
        activity=activity,
        opened_by_user_id=current_user.id,
    )


@activity_router.post(
    "/{activity_id}/special-checks/window/close",
    response_model=SpecialCheckWindowCloseResponse,
    summary="Close the special check window",
    responses={
        400: {"description": "No open window for this activity"},
    },
)
async def close_special_check_window(
    activity_id: int,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Close the activity's open special check window (**president only**).

    All outstanding student QR secrets are cleared, so every rotating QR
    shown right now becomes invalid instantly. The marks are kept.
    """
    activity = await verifier.verify_modification_permission(activity_id)
    return await SpecialCheckService.close_window(session=db, activity=activity)


@activity_router.get(
    "/{activity_id}/special-checks/window",
    response_model=SpecialCheckWindowResponse,
    summary="Get special check window status",
)
async def get_special_check_window_status(
    activity_id: int,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Get the special check window status (**president only**):
    whether it is open, when it opened/closed, and how many students
    have been marked special so far.
    """
    activity = await verifier.verify_modification_permission(activity_id)
    return await SpecialCheckService.get_window_status(session=db, activity=activity)


# ==================== President: marks list ====================

@activity_router.get(
    "/{activity_id}/special-checks",
    response_model=SpecialChecksListResponse,
    summary="List students marked special",
)
async def list_special_checks(
    activity_id: int,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    List every student marked special for this activity (**president only**),
    newest first, including who marked them and how (QR scan or manual).
    """
    activity = await verifier.verify_modification_permission(activity_id)
    return await SpecialCheckService.list_special_checks(session=db, activity=activity)


@activity_router.post(
    "/{activity_id}/special-checks/bulk-mark",
    response_model=BulkSpecialMarkResponse,
    summary="President: mark students special in bulk by student ID",
    responses={
        403: {"description": "Not the president of this activity's organization"},
    },
)
async def bulk_mark_special(
    activity_id: int,
    request: BulkSpecialMarkRequest,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
    http_request: Request,
):
    """
    Mark registered students as special in bulk (**president only**).

    Works at any time: no special check window needs to be open, and it is
    allowed even if no window has ever been created. Pass university student
    ID strings (not internal numeric IDs). The operation is idempotent —
    each requested ID gets its own `MARKED` / `ALREADY_MARKED` / `NOT_FOUND` /
    `NOT_REGISTERED` result. Existing volunteer QR/manual marks are unchanged.
    """
    activity = await verifier.verify_modification_permission(activity_id)

    # Presidents are students; record their student id as the auditor, matching
    # the volunteer manual-mark path. Admin overrides may have no student
    # profile, in which case the auditor stays null.
    president_student = (
        await db.exec(select(Student).where(Student.user_id == current_user.id))
    ).first()

    return await SpecialCheckService.bulk_mark(
        session=db,
        activity=activity,
        president_student_id=president_student.id if president_student else None,
        request=request,
        device_info=http_request.headers.get("user-agent"),
    )


# ==================== Volunteer: scanning ====================

@activity_router.get(
    "/{activity_id}/special-checks/volunteer/status",
    response_model=VolunteerSpecialStatusResponse,
    summary="Volunteer: special check status",
    responses={
        403: {"description": "Volunteer assignment deactivated"},
        404: {"description": "Not assigned as a volunteer for this activity"},
    },
)
async def get_volunteer_special_status(
    context: Annotated[tuple[Activity, SessionVolunteer], Depends(get_activity_special_volunteer)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Your view of the special check feature for this activity (**volunteer only**).

    Poll this (e.g., every 10 seconds) to know whether the president has
    opened the special window and whether you are on shift. Use `server_time`
    to keep the rotating-QR validation in sync.
    """
    activity, volunteer = context
    return await SpecialCheckService.get_volunteer_status(
        session=db,
        activity=activity,
        volunteer_student_id=volunteer.student_id,
        is_on_shift=True,  # dependency guarantees on-shift
    )


@activity_router.post(
    "/{activity_id}/special-checks/preview",
    response_model=PreviewSpecialQrResponse,
    summary="Volunteer: resolve a student's special QR without marking",
    responses={
        400: {"description": "Window closed, QR expired/invalid, or student not registered"},
    },
)
async def preview_special_qr(
    activity_id: int,
    request: ScanSpecialQrRequest,
    context: Annotated[tuple[Activity, SessionVolunteer], Depends(get_activity_special_volunteer)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Resolve the raw QR payload into student details WITHOUT creating a mark.

    Intended as a confirmation step: call this on QR decode, show a confirm
    popup with the returned `student`, and only on confirmation call
    `POST .../scan` with the SAME raw `qr_payload` to create the mark.

    Validation, auth and errors are identical to `POST .../scan`, except that
    `status` is `"ELIGIBLE"` (no mark yet) or `"ALREADY_MARKED"` (already on the
    list). No `method` field is returned.
    """
    activity, _volunteer = context
    return await SpecialCheckService.preview_qr(
        session=db,
        activity=activity,
        request=request,
    )


@activity_router.post(
    "/{activity_id}/special-checks/scan",
    response_model=ScanSpecialQrResponse,
    summary="Volunteer: scan a student's special QR",
    responses={
        400: {"description": "Window closed, QR expired/invalid, or student not registered"},
    },
)
async def scan_special_qr(
    activity_id: int,
    request: ScanSpecialQrRequest,
    context: Annotated[tuple[Activity, SessionVolunteer], Depends(get_activity_special_volunteer)],
    db: Annotated[AsyncSession, Depends(get_session)],
    http_request: Request,
):
    """
    Scan the rotating QR shown on the student's phone (**volunteer only**).

    Send the raw payload you decoded: `"{student_id}:{activity_id}:{token}"`.

    - `status=MARKED`: the student is now marked special for the activity
    - `status=ALREADY_MARKED`: duplicate; the response includes the original
      mark so you can tell the student they are already on the list

    Tokens rotate every 30 seconds (+30s grace), so expired codes must be
    refreshed by the student.
    """
    activity, volunteer = context
    assert volunteer.student_id is not None, "Volunteer must have a student ID"

    return await SpecialCheckService.scan_qr(
        session=db,
        activity=activity,
        volunteer_student_id=volunteer.student_id,
        request=request,
        device_info=http_request.headers.get("user-agent"),
    )


@activity_router.post(
    "/{activity_id}/special-checks/mark-manual",
    response_model=ScanSpecialQrResponse,
    summary="Volunteer: manually mark a registered student",
    responses={
        400: {"description": "Window closed or student not registered"},
        404: {"description": "No student with that student ID"},
    },
)
async def mark_special_manual(
    activity_id: int,
    request: ManualSpecialMarkRequest,
    context: Annotated[tuple[Activity, SessionVolunteer], Depends(get_activity_special_volunteer)],
    db: Annotated[AsyncSession, Depends(get_session)],
    http_request: Request,
):
    """
    Manually mark a registered student as special (**volunteer only**).

    Use this when the student cannot show a QR (dead phone, broken camera,
    no network). Enter their university student ID; only students REGISTERED
    for the activity can be marked. Audited as `method=MANUAL`.
    """
    activity, volunteer = context
    assert volunteer.student_id is not None, "Volunteer must have a student ID"

    return await SpecialCheckService.mark_manual(
        session=db,
        activity=activity,
        volunteer_student_id=volunteer.student_id,
        request=request,
        device_info=http_request.headers.get("user-agent"),
    )


@activity_router.get(
    "/{activity_id}/special-checks/volunteer/registered-students",
    response_model=StudentSearchResponse,
    summary="Volunteer: search students registered for the activity",
)
async def search_registered_students_special(
    activity_id: int,
    context: Annotated[tuple[Activity, SessionVolunteer], Depends(get_activity_special_volunteer)],
    db: Annotated[AsyncSession, Depends(get_session)],
    q: Annotated[str, Query(min_length=2, description="Student number or name")],
    limit: Annotated[int, Query(ge=1, le=50, description="Maximum results (default 20)")] = 20,
):
    """
    Search students **registered for this activity** so the volunteer can
    manually mark one as special (**volunteer only**). Matches university
    student number or name. Unregistered students never appear.
    """
    return await VolunteerService.search_registered_students(
        session=db,
        activity_id=activity_id,
        query=q,
        limit=limit,
    )


# ==================== Student: rotating QR + history ====================

@activity_router.post(
    "/{activity_id}/special-checks/my-qr",
    response_model=ActivateSpecialQrResponse,
    summary="Student: activate your rotating special QR",
    responses={
        400: {"description": "Window not open or you are not registered for the activity"},
    },
)
async def activate_my_special_qr(
    activity_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    db: Annotated[AsyncSession, Depends(get_session)],
    user_agent: Annotated[Optional[str], Header()] = None,
):
    """
    Activate (or refresh) your rotating QR for this activity's special check
    (**student only**).

    Requirements:
    - The president has the special check window open
    - You are registered for the activity

    The response contains the `secret_key` your device uses to render the
    rotating QR (30-second rotation, see the response docstring for the exact
    algorithm). Re-activating issues a fresh secret, so any previously shown
    QR stops working.
    """
    activity = await db.get(Activity, activity_id)
    if not activity:
        from app.exceptions import NotFoundError
        raise NotFoundError(f"Activity with id {activity_id} not found")

    return await SpecialCheckService.activate_student_qr(
        session=db,
        activity=activity,
        student=student,
        device_info=user_agent,
    )


@me_router.get(
    "/special-checks",
    response_model=MySpecialChecksResponse,
    summary="Your 'Marked Special' history",
)
async def get_my_special_checks(
    student: Annotated[Student, Depends(get_student_profile)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Every activity where you were marked special (**student only**),
    newest first, with the marking volunteer's name.
    """
    return await SpecialCheckService.get_my_special_checks(session=db, student=student)
