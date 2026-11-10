"""Independent academic allocation. All mutations serialize on the activity row.

Redis receipts/streams are deliberately not allocation inputs for this mode.
See docs/decisions/0023-academic-priority-allocation.md.
"""
from datetime import datetime, timedelta, timezone

from sqlmodel import select, func
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.constants import WITHDRAWAL_LOCKDOWN_HOURS
from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.academic_priority_application import AcademicPriorityApplication as Application
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.competition import CompetitionProfile
from app.models.enums import (
    ActivityStatus, RegistrationStatus, WaitlistStatus,
    UserRegistrationState, ActivityRegistrationState,
)
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.student import Student
from app.models.user import User
from app.schemas.activity import (
    StudentRegistrationStatusResponse, RegistrationStatusActions, RegistrationStatusDeadlines,
)
from app.schemas.registration import (
    RegistrationAtomicResponse, AcademicPriorityApplicationResponse,
    WithdrawResponse, LeaveWaitlistResponse, CancelRegistrationResponse,
)
from app.utils.datetime_utils import ensure_timezone_aware as aware


class AcademicPriorityService:
    @staticmethod
    async def lock_activity(session: AsyncSession, activity_id: int) -> Activity:
        activity = (await session.exec(
            select(Activity).where(Activity.id == activity_id).with_for_update()
            .execution_options(populate_existing=True)
        )).one_or_none()
        if activity is None:
            raise NotFoundError("Activity not found")
        return activity

    @staticmethod
    def validate_configuration(activity: Activity) -> None:
        if not activity.priority_academic_levels:
            return
        if activity.priority_departments or activity.requires_approval:
            raise ValidationError("Academic allocation cannot combine major priority or manual approval")
        if not activity.registration_open or not activity.registration_close:
            raise ValidationError("Academic allocation requires a registration opening and closing time")
        if aware(activity.registration_open) >= aware(activity.registration_close):
            raise ValidationError("Registration must close after it opens")
        if activity.start_date and aware(activity.registration_close) > AcademicPriorityService.deadline(activity):
            raise ValidationError("Academic registration must close before the withdrawal/waitlist deadline")

    @staticmethod
    def deadline(activity: Activity):
        return (aware(activity.start_date) - timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)
                if activity.start_date else None)

    @staticmethod
    def effective_status(activity: Activity, status: str) -> str:
        deadline = AcademicPriorityService.deadline(activity)
        if status == "WAITLISTED" and deadline and datetime.now(timezone.utc) >= deadline:
            return "EXPIRED"
        return status

    @staticmethod
    async def application(session, activity_id, student_id):
        return (await session.exec(select(Application).where(
            Application.activity_id == activity_id, Application.student_id == student_id,
        ))).one_or_none()

    @staticmethod
    async def submit(session: AsyncSession, redis_client, activity_id: int, student_id: int,
                     invite_token: str | None = None) -> RegistrationAtomicResponse:
        from app.services.block_service import BlockService

        activity = await AcademicPriorityService.lock_activity(session, activity_id)
        if not activity.priority_academic_levels:
            raise ValidationError("Activity does not use academic-level allocation")
        AcademicPriorityService.validate_configuration(activity)
        if invite_token:
            raise ValidationError("Member invite priority is not available for academic-level allocation")
        existing = await AcademicPriorityService.application(session, activity_id, student_id)
        if existing:
            if existing.status in {"WITHDRAWN", "CANCELLED"}:
                raise ConflictError("This application has been withdrawn or cancelled; it cannot be resubmitted")
            response = await AcademicPriorityService.receipt(session, activity, existing)
            await session.commit()
            return response

        # Evaluate time AFTER acquiring the activity lock, including across close-time races.
        now = datetime.now(timezone.utc)
        if (activity.status != ActivityStatus.PUBLISHED or activity.academic_priority_finalized_at
                or now < aware(activity.registration_open) or now >= aware(activity.registration_close)):
            raise ValidationError("Registration is not currently open")
        await BlockService.assert_not_blocked(session, redis_client, activity.org_id, student_id)
        student = await session.get(Student, student_id)
        if student is None:
            raise NotFoundError("Student not found")
        if activity.required_platform_for_competition:
            profile = (await session.exec(select(CompetitionProfile).where(
                CompetitionProfile.student_id == student_id,
                CompetitionProfile.platform == activity.required_platform_for_competition,
            ))).first()
            if not profile:
                raise ValidationError("Link the required competition platform profile before applying")
        level = student.academic_level
        submitted_at = datetime.now(timezone.utc)
        if submitted_at >= aware(activity.registration_close):
            raise ValidationError("Registration has closed")
        application = Application(
            activity_id=activity_id, student_id=student_id,
            academic_level=level.value if level else None,
            is_priority=level in activity.priority_academic_levels,
            submitted_at=submitted_at,
        )
        session.add(application)
        await session.flush()
        response = await AcademicPriorityService.receipt(session, activity, application)
        await session.commit()
        return response

    @staticmethod
    async def receipt(session, activity, application):
        status = AcademicPriorityService.effective_status(activity, application.status)
        position = None
        if status == "WAITLISTED":
            position = await AcademicPriorityService.waitlist_position(
                session, activity.id, application.student_id)
        return RegistrationAtomicResponse(
            status="WAITLIST" if status == "WAITLISTED" else status,
            ticket_number=application.id, registered_at=application.submitted_at,
            activity_id=activity.id, student_id=application.student_id,
            waitlist_position=position, is_priority_activity=True,
            is_student_priority=application.is_priority,
            final_position_at=activity.registration_close,
            message=AcademicPriorityService.message(activity, status),
        )

    @staticmethod
    def message(activity, status):
        if status == "PENDING_PRIORITY":
            return (f"Application pending priority allocation after {aware(activity.registration_close).isoformat()}. "
                    "You do not have a confirmed seat yet. All academic levels may apply.")
        return {
            "REGISTERED": "Your registration is confirmed. Priority allocation will not revoke this seat.",
            "WAITLISTED": "Allocation is complete. You are waitlisted; a seat is not confirmed.",
            "NOT_SELECTED": "Allocation is complete. No seat or waitlist place was available.",
            "EXPIRED": "Your waitlist place has expired.",
            "WITHDRAWN": "Your application or registration has been withdrawn.",
            "CANCELLED": "Your registration has been cancelled.",
        }.get(status, "All academic levels may apply. Results become final after registration closes.")

    @staticmethod
    async def finalize(session: AsyncSession, activity_id: int) -> dict:
        activity = await AcademicPriorityService.lock_activity(session, activity_id)
        now = datetime.now(timezone.utc)
        if (not activity.priority_academic_levels or activity.academic_priority_finalized_at
                or activity.status not in {ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE}
                or not activity.registration_close or now < aware(activity.registration_close)):
            await session.commit()
            return {"skipped": True, "activity_id": activity_id}
        AcademicPriorityService.validate_configuration(activity)
        applications = (await session.exec(select(Application).where(
            Application.activity_id == activity_id, Application.status == "PENDING_PRIORITY",
        ).order_by(Application.is_priority.desc(), Application.submitted_at, Application.id))).all()
        confirmed = (await session.exec(select(func.count()).select_from(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED,
        ))).one()
        waiting = (await session.exec(select(func.count()).select_from(RegistrationWaitlist).where(
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.status == WaitlistStatus.WAITING,
        ))).one()
        deadline = AcademicPriorityService.deadline(activity)
        waitlist_open = deadline is None or now < deadline
        ended = bool(activity.end_date and now >= aware(activity.end_date))
        totals = {"registered": 0, "waitlisted": 0, "not_selected": 0}
        for rank, application in enumerate(applications, 1):
            application.allocation_rank = rank
            if not ended and (activity.max_participants is None or confirmed < activity.max_participants):
                session.add(ActivityRegistration(
                    activity_id=activity_id, student_id=application.student_id,
                    registered_at=application.submitted_at, is_priority=application.is_priority,
                ))
                application.status = "REGISTERED"
                confirmed += 1
                totals["registered"] += 1
            elif not ended and waitlist_open and activity.has_waitlist and (
                activity.waitlist_max is None or waiting < activity.waitlist_max
            ):
                session.add(RegistrationWaitlist(
                    activity_id=activity_id, student_id=application.student_id,
                    joined_at=application.submitted_at,
                ))
                application.status = "WAITLISTED"
                waiting += 1
                totals["waitlisted"] += 1
            else:
                application.status = "NOT_SELECTED"
                totals["not_selected"] += 1
            session.add(application)
        activity.academic_priority_finalized_at = now
        session.add(activity)
        await session.commit()
        return {"activity_id": activity_id, **totals}

    @staticmethod
    async def waiting(session, activity_id, limit=None):
        statement = (select(RegistrationWaitlist, Application)
            .join(Application, (Application.activity_id == RegistrationWaitlist.activity_id)
                  & (Application.student_id == RegistrationWaitlist.student_id))
            .where(RegistrationWaitlist.activity_id == activity_id,
                   RegistrationWaitlist.status == WaitlistStatus.WAITING)
            .order_by(Application.allocation_rank, Application.id))
        if limit is not None:
            statement = statement.limit(limit)
        return (await session.exec(statement)).all()

    @staticmethod
    async def waitlist_position(session, activity_id, student_id):
        join_condition = ((Application.activity_id == RegistrationWaitlist.activity_id)
                          & (Application.student_id == RegistrationWaitlist.student_id))
        rank = (await session.exec(
            select(Application.allocation_rank).join(RegistrationWaitlist, join_condition).where(
                Application.activity_id == activity_id, Application.student_id == student_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING,
            )
        )).one_or_none()
        if rank is None:
            return None
        return (await session.exec(
            select(func.count()).select_from(RegistrationWaitlist).join(Application, join_condition).where(
                RegistrationWaitlist.activity_id == activity_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING,
                Application.allocation_rank <= rank,
            )
        )).one()

    @staticmethod
    async def promote(session, activity):
        # Caller holds the activity lock and has flushed the removed registration.
        now = datetime.now(timezone.utc)
        deadline = AcademicPriorityService.deadline(activity)
        if not activity.academic_priority_finalized_at or (deadline and now >= deadline):
            return None
        count = (await session.exec(select(func.count()).select_from(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity.id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED,
        ))).one()
        if activity.max_participants is not None and count >= activity.max_participants:
            return None
        queue = await AcademicPriorityService.waiting(session, activity.id, limit=1)
        if not queue:
            return None
        entry, application = queue[0]
        entry.status = WaitlistStatus.PROMOTED
        entry.promoted_at = now
        application.status = "REGISTERED"
        session.add(entry)
        session.add(application)
        registration = ActivityRegistration(
            activity_id=activity.id, student_id=entry.student_id,
            registered_at=application.submitted_at, is_priority=application.is_priority,
        )
        session.add(registration)
        return registration

    @staticmethod
    async def remove(session, activity_id, student_id, *, leave_waitlist=False,
                     cancelled_by=None, reason=None):
        activity = await AcademicPriorityService.lock_activity(session, activity_id)
        now = datetime.now(timezone.utc)
        deadline = AcademicPriorityService.deadline(activity)
        if not cancelled_by and (activity.status not in {ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE}
                                 or (deadline and now >= deadline)):
            raise ValidationError("Withdrawal/waitlist deadline has passed or activity is unavailable")
        application = await AcademicPriorityService.application(session, activity_id, student_id)
        if application is None:
            raise NotFoundError("No academic application found")
        registration_id = 0
        waitlist_id = 0
        promoted = None
        if leave_waitlist:
            if application.status != "WAITLISTED":
                raise ValidationError("You are not on the waitlist")
            entry = (await session.exec(select(RegistrationWaitlist).where(
                RegistrationWaitlist.activity_id == activity_id,
                RegistrationWaitlist.student_id == student_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING,
            ))).one()
            entry.status = WaitlistStatus.CANCELLED
            waitlist_id = entry.id
            session.add(entry)
        elif application.status == "REGISTERED":
            registration = (await session.exec(select(ActivityRegistration).where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.student_id == student_id,
                ActivityRegistration.status == RegistrationStatus.REGISTERED,
            ))).one()
            registration_id = registration.id
            if cancelled_by:
                registration.status = RegistrationStatus.CANCELLED
                registration.cancelled_by = cancelled_by
                registration.cancelled_at = now
                registration.cancellation_reason = reason
            else:
                registration.status = RegistrationStatus.WITHDRAWN
                registration.withdrawn_at = now
            session.add(registration)
            await session.flush()
            promoted = await AcademicPriorityService.promote(session, activity)
        elif application.status != "PENDING_PRIORITY":
            raise ConflictError("No active academic application or registration to remove")
        application.status = "CANCELLED" if cancelled_by else "WITHDRAWN"
        session.add(application)
        await session.commit()
        if promoted:
            from app.services.notification_service import notify_waitlist_promoted_background
            notify_waitlist_promoted_background(promoted.student_id, activity_id)
        if cancelled_by:
            return CancelRegistrationResponse(
                registration_id=registration_id, student_id=student_id,
                cancelled_by=cancelled_by, reason=reason, message="Academic application or registration cancelled.",
            )
        if leave_waitlist:
            return LeaveWaitlistResponse(waitlist_entry_id=waitlist_id)
        return WithdrawResponse(registration_id=registration_id)

    @staticmethod
    async def list_applications(session, *, activity_id=None, student_id=None):
        stmt = select(Application, User.name, Student.student_id, Activity).join(
            Student, Student.id == Application.student_id).join(User, User.id == Student.user_id).join(
            Activity, Activity.id == Application.activity_id)
        if activity_id is not None:
            stmt = stmt.where(Application.activity_id == activity_id)
        if student_id is not None:
            stmt = stmt.where(Application.student_id == student_id)
        rows = (await session.exec(stmt.order_by(Application.submitted_at, Application.id))).all()
        return [AcademicPriorityApplicationResponse(
            **{**application.model_dump(), "status": AcademicPriorityService.effective_status(activity, application.status)},
            student_name=name, student_university_id=university_id,
        ) for application, name, university_id, activity in rows]

    @staticmethod
    async def student_status(session, activity, student_id):
        now = datetime.now(timezone.utc)
        application = await AcademicPriorityService.application(session, activity.id, student_id)
        student = await session.get(Student, student_id)
        status = AcademicPriorityService.effective_status(activity, application.status) if application else None
        user_state = {
            "WITHDRAWN": UserRegistrationState.PREVIOUSLY_WITHDRAWN,
            "CANCELLED": UserRegistrationState.PREVIOUSLY_WITHDRAWN,
        }.get(status, UserRegistrationState(status) if status not in {None, "WITHDRAWN", "CANCELLED"}
              else UserRegistrationState.NOT_REGISTERED)
        deadline = AcademicPriorityService.deadline(activity)
        available = activity.status in {ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE}
        if not available:
            activity_state = ActivityRegistrationState.NOT_AVAILABLE
        elif activity.end_date and now >= aware(activity.end_date):
            activity_state = ActivityRegistrationState.ACTIVITY_ENDED
        elif activity.registration_open and now < aware(activity.registration_open):
            activity_state = ActivityRegistrationState.REGISTRATION_NOT_STARTED
        elif activity.registration_close and now >= aware(activity.registration_close):
            activity_state = ActivityRegistrationState.REGISTRATION_CLOSED
        else:
            activity_state = ActivityRegistrationState.REGISTRATION_OPEN
        can_submit = (application is None and activity.status == ActivityStatus.PUBLISHED
                      and activity_state == ActivityRegistrationState.REGISTRATION_OPEN
                      and not activity.academic_priority_finalized_at)
        can_remove = available and (deadline is None or now < deadline)
        position = (await AcademicPriorityService.waitlist_position(session, activity.id, student_id)
                    if user_state == UserRegistrationState.WAITLISTED else None)
        level = application.academic_level if application else student.academic_level if student else None
        return StudentRegistrationStatusResponse(
            user_state=user_state, activity_state=activity_state, waitlist_position=position,
            actions=RegistrationStatusActions(
                can_register=can_submit, can_join_waitlist=False,
                can_withdraw=can_remove and status in {"PENDING_PRIORITY", "REGISTERED"},
                can_leave_waitlist=can_remove and status == "WAITLISTED",
            ),
            deadlines=RegistrationStatusDeadlines(withdrawal_deadline=deadline if application else None),
            is_priority_activity=True, is_student_priority=application.is_priority if application else
            level in activity.priority_academic_levels,
            final_position_at=activity.registration_close, prioritization_mode=activity.prioritization_mode,
            academic_level=level, allocation_finalized=bool(activity.academic_priority_finalized_at),
            status_message=AcademicPriorityService.message(activity, user_state.value if user_state == UserRegistrationState.EXPIRED else status),
        )
