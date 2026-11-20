"""
Special Student Check Service - activity-wide "special" marks via student QR.

Business Rules (design decisions locked with the product owner):
1. Being marked SPECIAL is a FLAG ONLY - it never affects stamps or attendance
2. Any ON-SHIFT session volunteer of the activity can scan (no new assignment)
3. The president opens/closes the special check window manually (no fixed times)
4. Anti-cheat = 30s rotating QR + the volunteer's own eyes
5. Students see "Marked Special" in their history

The student shows a rotating QR (30s, HMAC per app/utils/special_qr_token.py)
and the volunteer scans it - the mirror image of the existing volunteer flow.
"""
from datetime import datetime, timezone
from typing import Literal, Optional

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import selectinload
from sqlmodel import select, func
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.models import (
    Activity,
    ActivityRegistration,
    SpecialCheck,
    SpecialCheckWindow,
    SpecialQrKey,
    Student,
)
from app.models.enums import RegistrationStatus, SpecialCheckMethod
from app.schemas.special_check import (
    ActivateSpecialQrResponse,
    BulkSpecialMarkRequest,
    BulkSpecialMarkResponse,
    BulkSpecialMarkResult,
    ManualSpecialMarkRequest,
    MySpecialCheckInfo,
    MySpecialChecksResponse,
    PreviewSpecialQrResponse,
    ScanSpecialQrRequest,
    ScanSpecialQrResponse,
    SpecialCheckInfo,
    SpecialCheckWindowCloseResponse,
    SpecialCheckWindowOpenResponse,
    SpecialCheckWindowResponse,
    SpecialChecksListResponse,
    SpecialStudentInfo,
    VolunteerSpecialStatusResponse,
)
from app.utils.special_qr_token import (
    ROTATION_INTERVAL_SECONDS,
    parse_qr_payload,
    generate_secret_key,
    validate_token,
)
from app.utils.volunteer_token import get_server_time


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _student_info(student: Student) -> SpecialStudentInfo:
    """Build identifying info from a Student with its User eagerly loaded."""
    assert student.id is not None, "Student ID should not be None for existing student"
    return SpecialStudentInfo(
        student_id=student.id,
        university_id=student.student_id,
        name=student.user.name,
        department=student.department.value,
        year=student.year,
    )


def _window_response(
    window: SpecialCheckWindow,
    total_marked: int,
) -> SpecialCheckWindowResponse:
    assert window.id is not None, "Window ID should not be None for existing window"
    return SpecialCheckWindowResponse(
        id=window.id,
        activity_id=window.activity_id,
        is_open=window.is_open,
        opened_at=window.opened_at,
        closed_at=window.closed_at,
        opened_by_user_id=window.opened_by_user_id,
        total_marked=total_marked,
    )


async def _get_open_window(
    session: AsyncSession,
    activity_id: int,
    *,
    lock: Optional[Literal["shared", "exclusive"]] = None,
) -> Optional[SpecialCheckWindow]:
    stmt = select(SpecialCheckWindow).where(
        SpecialCheckWindow.activity_id == activity_id,
        SpecialCheckWindow.is_open == True,  # noqa: E712
    )
    if lock:
        # Mutations hold a shared lock until commit; closing takes an exclusive
        # lock before clearing keys. Refresh any previously loaded window state.
        stmt = stmt.with_for_update(read=lock == "shared").execution_options(
            populate_existing=True
        )
    return (await session.exec(stmt)).first()


async def _require_open_window(
    session: AsyncSession,
    activity_id: int,
) -> SpecialCheckWindow:
    """Keep the window open until this mutation commits or rolls back."""
    window = await _get_open_window(session, activity_id, lock="shared")
    if not window:
        raise ValidationError(
            "The special check window is not open for this activity. "
            "Ask the president to open it."
        )
    return window


async def _require_registered(
    session: AsyncSession,
    activity_id: int,
    student_id: int,
) -> None:
    stmt = select(ActivityRegistration).where(
        ActivityRegistration.activity_id == activity_id,
        ActivityRegistration.student_id == student_id,
        ActivityRegistration.status == RegistrationStatus.REGISTERED,
    )
    registration = (await session.exec(stmt)).first()
    if not registration:
        raise ValidationError("Student is not registered for this activity")


async def _get_existing_check(
    session: AsyncSession,
    activity_id: int,
    student_id: int,
) -> Optional[SpecialCheck]:
    stmt = (
        select(SpecialCheck)
        .options(selectinload(SpecialCheck.student).selectinload(Student.user))
        .where(
            SpecialCheck.activity_id == activity_id,
            SpecialCheck.student_id == student_id,
        )
    )
    return (await session.exec(stmt)).first()


async def _get_student_with_user(
    session: AsyncSession,
    student_id: int,
) -> Student:
    stmt = (
        select(Student)
        .options(selectinload(Student.user))
        .where(Student.id == student_id)
    )
    student = (await session.exec(stmt)).first()
    if not student:
        raise NotFoundError(f"Student with id {student_id} not found")
    return student


async def _mark_details(
    session: AsyncSession,
    existing: SpecialCheck,
) -> tuple[datetime, Optional[str]]:
    """Resolve an existing mark's time + marking volunteer name."""
    marked_by_student: Optional[Student] = None
    if existing.marked_by_student_id:
        stmt = (
            select(Student)
            .options(selectinload(Student.user))
            .where(Student.id == existing.marked_by_student_id)
        )
        marked_by_student = (await session.exec(stmt)).first()

    return existing.marked_at, (
        marked_by_student.user.name if marked_by_student else None
    )


async def _already_marked_response(
    session: AsyncSession,
    existing: SpecialCheck,
) -> ScanSpecialQrResponse:
    """
    Build the friendly ALREADY_MARKED response for an existing mark.

    Used for both an existing mark and a concurrent insert that wins the race.
    """
    marked_at, marked_by_name = await _mark_details(session, existing)
    return ScanSpecialQrResponse(
        status="ALREADY_MARKED",
        message=(
            f"{existing.student.user.name} was already marked special "
            "for this activity."
        ),
        student=_student_info(existing.student),
        method=existing.method.value,
        marked_at=marked_at,
        marked_by_name=marked_by_name,
    )


async def _validate_scan_context(
    session: AsyncSession,
    activity: Activity,
    request: ScanSpecialQrRequest,
) -> tuple[Student, int, SpecialCheckWindow]:
    """
    Validate a QR scan/resolve context for both scan_qr and preview_qr.

    Checks, in order (messages intentionally identical for both endpoints):
    1. The special check window is open
    2. The QR payload is well-formed
    3. The student has an active secret for THIS activity
    4. The HMAC token matches (30s window + 1 grace interval)
    5. The student is registered for the activity

    Returns (student with user eagerly loaded, matched token interval, window).
    Performs no writes.
    """
    assert activity.id is not None, "Activity must have an ID"
    window = await _require_open_window(session, activity.id)

    parsed = parse_qr_payload(request.qr_payload)
    if not parsed:
        raise ValidationError(
            "Invalid QR payload format. Expected 'student_id:activity_id:token'."
        )
    qr_student_id, qr_activity_id, token = parsed

    if qr_activity_id != activity.id:
        raise ValidationError(
            "This QR code is for a different activity. "
            "Make sure you selected the correct activity before scanning."
        )

    key_stmt = select(SpecialQrKey).where(
        SpecialQrKey.activity_id == activity.id,
        SpecialQrKey.student_id == qr_student_id,
        SpecialQrKey.window_id == window.id,
    )
    qr_key = (await session.exec(key_stmt)).first()
    if not qr_key or not qr_key.secret_key or not qr_key.is_active:
        raise ValidationError(
            "Invalid or expired QR code. Ask the student to refresh it "
            "on their phone."
        )

    matched_interval = validate_token(
        secret_key=qr_key.secret_key,
        student_id=qr_student_id,
        activity_id=activity.id,
        provided_token=token,
    )
    if matched_interval is None:
        raise ValidationError(
            "QR code has expired (rotates every 30 seconds). "
            "Ask the student to show the refreshed code."
        )

    await _require_registered(session, activity.id, qr_student_id)
    student = await _get_student_with_user(session, qr_student_id)
    return student, matched_interval, window


async def _insert_check(
    session: AsyncSession,
    check: SpecialCheck,
) -> Optional[SpecialCheck]:
    """Insert once without aborting the transaction when another marker wins."""
    stmt = (
        insert(SpecialCheck)
        .values(**check.model_dump(exclude={"id"}))
        .on_conflict_do_nothing(constraint="uq_special_checks_activity_student")
        .returning(SpecialCheck)
    )
    created = (await session.exec(stmt)).scalar_one_or_none()
    await session.commit()
    return created


def _check_info(check: SpecialCheck) -> SpecialCheckInfo:
    """Build SpecialCheckInfo from a SpecialCheck with relations eagerly loaded."""
    assert check.id is not None
    assert check.student.id is not None
    return SpecialCheckInfo(
        special_check_id=check.id,
        student_id=check.student_id,
        university_id=check.student.student_id,
        name=check.student.user.name,
        department=check.student.department.value,
        year=check.student.year,
        method=check.method.value,
        marked_at=check.marked_at,
        marked_by_name=check.marked_by.user.name if check.marked_by and check.marked_by.user else None,
        is_valid=check.is_valid,
    )


class SpecialCheckService:
    """Activity-wide special student checking (president / student / volunteer)."""

    # ==================== President: window lifecycle ====================

    @staticmethod
    async def open_window(
        session: AsyncSession,
        activity: Activity,
        opened_by_user_id: str,
    ) -> SpecialCheckWindowOpenResponse:
        """
        Open the activity's special check window (president only).

        Raises:
            ConflictError: If a window is already open for this activity
        """
        existing = await _get_open_window(session, activity.id)
        if existing:
            raise ConflictError(
                "A special check window is already open for this activity"
            )

        window = SpecialCheckWindow(
            activity_id=activity.id,
            opened_by_user_id=opened_by_user_id,
            opened_at=_now_utc(),
            is_open=True,
        )
        stmt = (
            insert(SpecialCheckWindow)
            .values(**window.model_dump(exclude={"id"}))
            .on_conflict_do_nothing(
                index_elements=[SpecialCheckWindow.activity_id],
                index_where=SpecialCheckWindow.is_open,
            )
            .returning(SpecialCheckWindow)
        )
        window = (await session.exec(stmt)).scalar_one_or_none()
        if window is None:
            raise ConflictError(
                "A special check window is already open for this activity"
            )
        count_stmt = select(func.count(SpecialCheck.id)).where(
            SpecialCheck.activity_id == activity.id
        )
        total = (await session.exec(count_stmt)).one()
        await session.commit()

        return SpecialCheckWindowOpenResponse(
            message="Special check window opened. Students can now show their QR codes.",
            window=_window_response(window, total_marked=total),
        )

    @staticmethod
    async def close_window(
        session: AsyncSession,
        activity: Activity,
    ) -> SpecialCheckWindowCloseResponse:
        """
        Close the activity's open special check window (president only).

        Also clears all student QR secrets for the activity, so every
        outstanding rotating QR becomes invalid immediately.
        """
        window = await _get_open_window(session, activity.id, lock="exclusive")
        if not window:
            raise ValidationError("There is no open special check window for this activity")

        now = _now_utc()
        window.is_open = False
        window.closed_at = now
        session.add(window)

        # Invalidate every outstanding student QR secret (like end_shift)
        await session.exec(
            update(SpecialQrKey)
            .where(
                SpecialQrKey.activity_id == activity.id,
                SpecialQrKey.is_active == True,  # noqa: E712
            )
            .values(secret_key=None, is_active=False, deactivated_at=now)
        )

        # Total marks for this activity (all-time - there is one window at a time)
        count_stmt = select(func.count(SpecialCheck.id)).where(
            SpecialCheck.activity_id == activity.id
        )
        total = (await session.exec(count_stmt)).first() or 0

        await session.commit()

        return SpecialCheckWindowCloseResponse(
            message="Special check window closed. All student QR codes were invalidated.",
            window=_window_response(window, total_marked=total),
            total_marked=total,
        )

    @staticmethod
    async def get_window_status(
        session: AsyncSession,
        activity: Activity,
    ) -> SpecialCheckWindowResponse:
        """
        Get the activity's special check window status (president view).
        Returns the open window, or the most recent closed one if none is open.
        """
        window = await _get_open_window(session, activity.id)
        if not window:
            stmt = (
                select(SpecialCheckWindow)
                .where(SpecialCheckWindow.activity_id == activity.id)
                .order_by(SpecialCheckWindow.opened_at.desc())
            )
            window = (await session.exec(stmt)).first()

        if not window:
            # No window was ever created - report a synthetic "never opened" state,
            # but still count activity-wide marks (e.g. president bulk marks made
            # before any window existed) so this response agrees with the marks
            # list and the bulk-mark result.
            assert activity.id is not None
            count_stmt = select(func.count(SpecialCheck.id)).where(
                SpecialCheck.activity_id == activity.id
            )
            total = (await session.exec(count_stmt)).first() or 0
            return SpecialCheckWindowResponse(
                id=0,
                activity_id=activity.id,
                is_open=False,
                opened_at=_now_utc(),
                closed_at=None,
                opened_by_user_id=None,
                total_marked=total,
            )

        count_stmt = select(func.count(SpecialCheck.id)).where(
            SpecialCheck.activity_id == activity.id
        )
        total = (await session.exec(count_stmt)).first() or 0
        return _window_response(window, total_marked=total)

    # ==================== President: marks list ====================

    @staticmethod
    async def list_special_checks(
        session: AsyncSession,
        activity: Activity,
    ) -> SpecialChecksListResponse:
        """
        List every student marked special for the activity (president view).
        Newest first, with the marking volunteer's name.
        """
        stmt = (
            select(SpecialCheck)
            .options(
                selectinload(SpecialCheck.student).selectinload(Student.user),
                selectinload(SpecialCheck.marked_by).selectinload(Student.user),
            )
            .where(SpecialCheck.activity_id == activity.id)
            .order_by(SpecialCheck.marked_at.desc())
        )
        checks = (await session.exec(stmt)).all()

        window = await _get_open_window(session, activity.id)

        assert activity.id is not None
        return SpecialChecksListResponse(
            activity_id=activity.id,
            activity_title=activity.title,
            window_open=window is not None,
            total=len(checks),
            checks=[_check_info(check) for check in checks],
        )

    # ==================== President: window-independent bulk marking ====================

    @staticmethod
    async def bulk_mark(
        session: AsyncSession,
        activity: Activity,
        president_student_id: Optional[int],
        request: BulkSpecialMarkRequest,
        device_info: Optional[str] = None,
    ) -> BulkSpecialMarkResponse:
        """
        Mark many registered students special in one request (president only).

        Unlike scan/manual marks, this needs NO open window: the president may
        add people at any time, even before a window has ever been opened. Such
        rows have window_id=NULL and method=MANUAL, with the president's student
        id as the auditor. The operation is idempotent: unknown IDs, unregistered
        students and already-marked students get a per-ID result instead of
        aborting the whole batch.
        """
        assert activity.id is not None, "Activity must have an ID"

        # Normalise and de-duplicate while keeping request order.
        requested: list[str] = []
        seen: set[str] = set()
        for raw in request.student_numbers:
            number = raw.strip()
            if not number or number in seen:
                continue
            seen.add(number)
            requested.append(number)
        if not requested:
            raise ValidationError("No student IDs were provided")

        students_stmt = (
            select(Student)
            .options(selectinload(Student.user))
            .where(Student.student_id.in_(requested))
        )
        students = (await session.exec(students_stmt)).all()
        by_number = {student.student_id: student for student in students}
        student_ids = [
            student.id for student in students if student.id is not None
        ]

        registered_ids: set[int] = set()
        existing_by_student: dict[int, SpecialCheck] = {}
        if student_ids:
            reg_stmt = select(ActivityRegistration.student_id).where(
                ActivityRegistration.activity_id == activity.id,
                ActivityRegistration.student_id.in_(student_ids),
                ActivityRegistration.status == RegistrationStatus.REGISTERED,
            )
            registered_ids = {
                int(row[0]) if hasattr(row, "__getitem__") else int(row)
                for row in (await session.exec(reg_stmt)).all()
            }

            existing_stmt = (
                select(SpecialCheck)
                .options(
                    selectinload(SpecialCheck.student).selectinload(Student.user),
                    selectinload(SpecialCheck.marked_by).selectinload(Student.user),
                )
                .where(
                    SpecialCheck.activity_id == activity.id,
                    SpecialCheck.student_id.in_(student_ids),
                )
            )
            existing_by_student = {
                check.student_id: check
                for check in (await session.exec(existing_stmt)).all()
            }

        president_name: Optional[str] = None
        if president_student_id is not None:
            president = await _get_student_with_user(session, president_student_id)
            president_name = president.user.name

        # One INSERT ... ON CONFLICT DO NOTHING for the whole batch so a
        # concurrent volunteer mark cannot fail the president's request.
        new_values: list[dict] = []
        inserted_at_by_student: dict[int, datetime] = {}
        for number in requested:
            student = by_number.get(number)
            if not student or student.id is None:
                continue
            if student.id not in registered_ids or student.id in existing_by_student:
                continue
            marked_at = _now_utc()
            inserted_at_by_student[student.id] = marked_at
            new_values.append(
                dict(
                    activity_id=activity.id,
                    student_id=student.id,
                    window_id=None,
                    marked_by_student_id=president_student_id,
                    method=SpecialCheckMethod.MANUAL,
                    marked_at=marked_at,
                    device_info=device_info,
                )
            )

        inserted_ids: set[int] = set()
        if new_values:
            stmt = (
                insert(SpecialCheck)
                .values(new_values)
                .on_conflict_do_nothing(
                    constraint="uq_special_checks_activity_student"
                )
                .returning(SpecialCheck.student_id)
            )
            inserted_ids = {
                int(row[0]) if hasattr(row, "__getitem__") else int(row)
                for row in (await session.exec(stmt)).all()
            }
        await session.commit()

        results: list[BulkSpecialMarkResult] = []
        marked = already = failed = 0
        for number in requested:
            student = by_number.get(number)
            if not student or student.id is None:
                failed += 1
                results.append(
                    BulkSpecialMarkResult(
                        student_number=number,
                        status="NOT_FOUND",
                        message=f"No student found with student ID '{number}'",
                    )
                )
                continue

            if student.id not in registered_ids:
                failed += 1
                results.append(
                    BulkSpecialMarkResult(
                        student_number=number,
                        status="NOT_REGISTERED",
                        message=f"{student.user.name} is not registered for this activity",
                        student=_student_info(student),
                    )
                )
                continue

            if student.id in inserted_ids:
                marked += 1
                results.append(
                    BulkSpecialMarkResult(
                        student_number=number,
                        status="MARKED",
                        message=(
                            f"{student.user.name} is now marked special "
                            "for this activity."
                        ),
                        student=_student_info(student),
                        marked_at=inserted_at_by_student[student.id],
                        marked_by_name=president_name,
                    )
                )
                continue

            # Already marked (possibly inserted by a concurrent request).
            existing = existing_by_student.get(student.id) or await _get_existing_check(
                session, activity.id, student.id
            )
            already += 1
            if existing:
                marked_at, marked_by_name = await _mark_details(session, existing)
                results.append(
                    BulkSpecialMarkResult(
                        student_number=number,
                        status="ALREADY_MARKED",
                        message=(
                            f"{student.user.name} was already marked special "
                            "for this activity."
                        ),
                        student=_student_info(student),
                        marked_at=marked_at,
                        marked_by_name=marked_by_name,
                    )
                )
            else:
                # Defensive: a conflict with no visible row should be retried.
                raise ConflictError("Could not record the bulk mark. Please try again.")

        return BulkSpecialMarkResponse(
            total=len(requested),
            marked=marked,
            already_marked=already,
            failed=failed,
            results=results,
        )

    # ==================== Student: rotating QR ====================

    @staticmethod
    async def activate_student_qr(
        session: AsyncSession,
        activity: Activity,
        student: Student,
        device_info: Optional[str] = None,  # noqa: ARG004 (kept for parity/auditing later)
    ) -> ActivateSpecialQrResponse:
        """
        Activate (or refresh) the student's rotating QR for this activity.

        Requires:
        - The special check window is open
        - The student is REGISTERED for the activity

        Each activation issues a FRESH secret (upsert), so re-activating
        invalidates any previously shown QR - safe if the student switches
        phones mid-window.
        """
        assert student.id is not None, "Student ID should not be None for authenticated student"
        assert activity.id is not None, "Activity must have an ID"

        window = await _require_open_window(session, activity.id)
        await _require_registered(session, activity.id, student.id)

        secret_key = generate_secret_key()
        now = _now_utc()

        values = dict(
            activity_id=activity.id,
            student_id=student.id,
            window_id=window.id,
            secret_key=secret_key,
            is_active=True,
            activated_at=now,
            deactivated_at=None,
        )
        stmt = (
            insert(SpecialQrKey)
            .values(**values)
            .on_conflict_do_update(
                constraint="uq_special_qr_keys_activity_student",
                set_=values,
            )
            .returning(SpecialQrKey)
            .execution_options(populate_existing=True)
        )
        (await session.exec(stmt)).scalar_one()
        await session.commit()

        return ActivateSpecialQrResponse(
            student_id=student.id,
            activity_id=activity.id,
            activity_title=activity.title,
            secret_key=secret_key,
            rotation_interval_seconds=ROTATION_INTERVAL_SECONDS,
            server_time=get_server_time(),
            window_opened_at=window.opened_at,
        )

    @staticmethod
    async def get_my_special_checks(
        session: AsyncSession,
        student: Student,
    ) -> MySpecialChecksResponse:
        """
        The student's "Marked Special" history across all activities.
        """
        assert student.id is not None
        stmt = (
            select(SpecialCheck)
            .options(
                selectinload(SpecialCheck.activity),
                selectinload(SpecialCheck.marked_by).selectinload(Student.user),
            )
            .where(SpecialCheck.student_id == student.id)
            .order_by(SpecialCheck.marked_at.desc())
        )
        checks = (await session.exec(stmt)).all()

        return MySpecialChecksResponse(
            total=len(checks),
            checks=[
                MySpecialCheckInfo(
                    activity_id=check.activity_id,
                    activity_title=check.activity.title,
                    method=check.method.value,
                    marked_at=check.marked_at,
                    marked_by_name=(
                        check.marked_by.user.name
                        if check.marked_by and check.marked_by.user
                        else None
                    ),
                )
                for check in checks
            ],
        )

    # ==================== Volunteer: scan & manual mark ====================

    @staticmethod
    async def scan_qr(
        session: AsyncSession,
        activity: Activity,
        volunteer_student_id: int,
        request: ScanSpecialQrRequest,
        device_info: Optional[str] = None,
    ) -> ScanSpecialQrResponse:
        """
        Volunteer scans a student's rotating QR -> mark them special.

        Validates, in order:
        1. The special check window is open
        2. The QR payload is well-formed
        3. The student has an active secret for THIS activity
        4. The HMAC token matches (30s window + 1 grace interval)
        5. The student is registered for the activity

        Duplicate (activity, student) marks are NOT errors: the volunteer gets
        status=ALREADY_MARKED with the original mark details.
        """
        student, matched_interval, window = await _validate_scan_context(
            session, activity, request
        )
        assert student.id is not None
        qr_student_id = student.id

        # Duplicate -> friendly ALREADY_MARKED, never an error
        existing = await _get_existing_check(session, activity.id, qr_student_id)
        if existing:
            return await _already_marked_response(session, existing)

        check = SpecialCheck(
            activity_id=activity.id,
            student_id=qr_student_id,
            window_id=window.id,
            marked_by_student_id=volunteer_student_id,
            method=SpecialCheckMethod.QR_SCAN,
            device_info=device_info,
            token_interval=matched_interval,
        )
        check = await _insert_check(session, check)
        if check is None:
            existing = await _get_existing_check(session, activity.id, qr_student_id)
            if not existing:
                raise ConflictError(
                    "Could not record the scan. Please try again."
                )
            return await _already_marked_response(session, existing)

        volunteer = await _get_student_with_user(session, volunteer_student_id)

        return ScanSpecialQrResponse(
            status="MARKED",
            message=f"{student.user.name} is now marked special for this activity.",
            student=_student_info(student),
            method=SpecialCheckMethod.QR_SCAN.value,
            marked_at=check.marked_at,
            marked_by_name=volunteer.user.name,
        )

    @staticmethod
    async def preview_qr(
        session: AsyncSession,
        activity: Activity,
        request: ScanSpecialQrRequest,
    ) -> PreviewSpecialQrResponse:
        """
        Resolve a student's special QR for a confirmation popup WITHOUT marking.

        Uses the same validation as scan_qr (identical 400 errors), then reports
        whether the student is still ELIGIBLE or was ALREADY_MARKED. Pure read:
        no SpecialCheck insert and no commit that changes marks.
        """
        student, _matched_interval, _window = await _validate_scan_context(
            session, activity, request
        )
        assert student.id is not None

        existing = await _get_existing_check(session, activity.id, student.id)
        if existing:
            marked_at, marked_by_name = await _mark_details(session, existing)
            return PreviewSpecialQrResponse(
                status="ALREADY_MARKED",
                message=(
                    f"{student.user.name} was already marked special "
                    "for this activity."
                ),
                student=_student_info(student),
                marked_at=marked_at,
                marked_by_name=marked_by_name,
            )

        return PreviewSpecialQrResponse(
            status="ELIGIBLE",
            message=f"{student.user.name} can be marked special for this activity.",
            student=_student_info(student),
            marked_at=None,
            marked_by_name=None,
        )

    @staticmethod
    async def mark_manual(
        session: AsyncSession,
        activity: Activity,
        volunteer_student_id: int,
        request: ManualSpecialMarkRequest,
        device_info: Optional[str] = None,
    ) -> ScanSpecialQrResponse:
        """
        Volunteer manually marks a registered student as special by their
        university student ID (dead phone, broken camera, no network...).
        """
        assert activity.id is not None, "Activity must have an ID"
        window = await _require_open_window(session, activity.id)

        # Find the student by their university student ID
        stmt = (
            select(Student)
            .options(selectinload(Student.user))
            .where(Student.student_id == request.student_number.strip())
        )
        student = (await session.exec(stmt)).first()
        if not student:
            raise NotFoundError(
                f"No student found with student ID '{request.student_number}'"
            )
        assert student.id is not None

        await _require_registered(session, activity.id, student.id)

        existing = await _get_existing_check(session, activity.id, student.id)
        if existing:
            return await _already_marked_response(session, existing)

        check = SpecialCheck(
            activity_id=activity.id,
            student_id=student.id,
            window_id=window.id,
            marked_by_student_id=volunteer_student_id,
            method=SpecialCheckMethod.MANUAL,
            device_info=device_info,
        )
        check = await _insert_check(session, check)
        if check is None:
            existing = await _get_existing_check(session, activity.id, student.id)
            if not existing:
                raise ConflictError(
                    "Could not record the mark. Please try again."
                )
            return await _already_marked_response(session, existing)

        volunteer = await _get_student_with_user(session, volunteer_student_id)

        return ScanSpecialQrResponse(
            status="MARKED",
            message=f"{student.user.name} is now marked special for this activity.",
            student=_student_info(student),
            method=SpecialCheckMethod.MANUAL.value,
            marked_at=check.marked_at,
            marked_by_name=volunteer.user.name,
        )

    # ==================== Volunteer: status ====================

    @staticmethod
    async def get_volunteer_status(
        session: AsyncSession,
        activity: Activity,
        volunteer_student_id: int,
        is_on_shift: bool,
    ) -> VolunteerSpecialStatusResponse:
        """
        Volunteer's view of the special check feature for the activity.
        The volunteer polls this to know whether the president opened the window.
        """
        assert activity.id is not None
        window = await _get_open_window(session, activity.id)

        count_stmt = select(func.count(SpecialCheck.id)).where(
            SpecialCheck.activity_id == activity.id
        )
        total = (await session.exec(count_stmt)).first() or 0

        return VolunteerSpecialStatusResponse(
            is_on_shift=is_on_shift,
            window_open=window is not None,
            activity_id=activity.id,
            activity_title=activity.title,
            server_time=get_server_time(),
            total_marked=total,
        )
