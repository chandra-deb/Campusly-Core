"""
Unit Tests for ActivityService

📚 LEARNING NOTE:
-----------------
Unit tests focus on testing ONE function/method at a time.
We're testing the SERVICE directly, not through HTTP.

Benefits:
- Fast (no HTTP overhead)
- Easy to test edge cases
- Clear what's being tested
"""
import pytest
from datetime import datetime, timedelta, timezone

from sqlmodel.ext.asyncio.session import AsyncSession

# Import what we're testing
from app.services.activity_service import ActivityService
from app.schemas.activity import ActivityCreateRequest
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.enums import (
    ActivityStatus, 
    ActivityType, 
    ActivityCategory,
    RegistrationStatus,
    WaitlistStatus,
    UserRegistrationState,
    ActivityRegistrationState,
)
from app.exceptions import NotFoundError, ValidationError
from app.core.constants import WITHDRAWAL_LOCKDOWN_HOURS


class TestCreateActivity:
    """
    Test cases for ActivityService.create_activity()
    
    📚 LEARNING:
    Grouping tests in a class helps organize related tests.
    The class name should describe WHAT you're testing.
    """
    
    @pytest.mark.asyncio
    async def test_create_activity_success(
        self,
        session: AsyncSession,
        test_organization,  # ← Fixture injected automatically!
        test_admin_user     # ← Fixture injected automatically!
    ):
        """
        Test: Creating an activity with valid data should succeed.
        
        This is the "happy path" — everything works correctly.
        """
        # =====================================================================
        # ARRANGE — Set up test data
        # =====================================================================
        request = ActivityCreateRequest(
            org_id=test_organization.id,
            title="Python Workshop",
            description="Learn Python basics",
            location="Room 101",
            category=ActivityCategory.ACADEMIC,
            type=ActivityType.GENERAL,
            start_date=datetime.now(timezone.utc) + timedelta(days=7),
            end_date=datetime.now(timezone.utc) + timedelta(days=7),
            registration_open=datetime.now(timezone.utc),
            registration_close=datetime.now(timezone.utc) + timedelta(days=5)
        )
        
        # =====================================================================
        # ACT — Execute the code we're testing
        # =====================================================================
        activity = await ActivityService.create_activity(
            session=session,
            request=request,
            created_by_user_id=test_admin_user.id
        )
        
        # =====================================================================
        # ASSERT — Verify the results
        # =====================================================================
        
        # Check activity was created
        assert activity is not None, "Activity should not be None"
        
        # Check it has an ID (was saved to database)
        assert activity.id is not None, "Activity should have an ID"
        
        # Check the data is correct
        assert activity.title == "Python Workshop"
        assert activity.org_id == test_organization.id
        
        # 📚 KEY CHECK: New activities should be DRAFT!
        assert activity.status == ActivityStatus.DRAFT
    
    @pytest.mark.asyncio
    async def test_create_activity_with_invalid_org_fails(
        self,
        session: AsyncSession,
        test_admin_user
    ):
        """
        Test: Creating activity with non-existent org should fail.
        
        📚 LEARNING:
        Testing failure cases is just as important as success cases!
        You want to verify your code handles errors properly.
        """
        # ARRANGE
        request = ActivityCreateRequest(
            org_id=99999,  # ← This org doesn't exist!
            title="Test Activity",
            description="Test",
            location="Room 101",
            category=ActivityCategory.ACADEMIC,
            type=ActivityType.GENERAL,
            start_date=datetime.now(timezone.utc) + timedelta(days=7),
            end_date=datetime.now(timezone.utc) + timedelta(days=7),
            registration_open=datetime.now(timezone.utc),
            registration_close=datetime.now(timezone.utc) + timedelta(days=5)
        )
        
        # ACT & ASSERT
        # 📚 LEARNING: pytest.raises() checks that an exception is thrown
        with pytest.raises(NotFoundError):
            await ActivityService.create_activity(
                session=session,
                request=request,
                created_by_user_id=test_admin_user.id
            )


class TestGetStudentRegistrationStatus:
    """
    Test cases for ActivityService.get_student_registration_status()
    
    📚 KEY FIX BEING TESTED:
    The old implementation checked activity dates BEFORE user state,
    causing registered users to see "REGISTRATION_CLOSED" instead of
    "REGISTERED" after the registration period ended.
    
    The new implementation checks user_state FIRST, then activity_state.
    """
    
    # =========================================================================
    # Helper to create a test activity
    # =========================================================================
    
    async def _create_test_activity(
        self,
        session: AsyncSession,
        org_id: int,
        created_by: str,
        start_date: datetime,
        end_date: datetime,
        registration_close: datetime | None = None,
        status: ActivityStatus = ActivityStatus.PUBLISHED,
        max_participants: int | None = 10,
        has_waitlist: bool = True,
        waitlist_max: int | None = 5,
    ) -> Activity:
        """Helper to create an activity with custom dates."""
        activity = Activity(
            org_id=org_id,
            created_by=created_by,
            title="Test Activity",
            description="Test",
            location="Room 101",
            category="ACADEMIC",
            type=ActivityType.GENERAL,
            max_participants=max_participants,
            has_waitlist=has_waitlist,
            waitlist_max=waitlist_max,
            registration_open=datetime.now(timezone.utc) - timedelta(days=10),
            registration_close=registration_close,
            start_date=start_date,
            end_date=end_date,
            status=status,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        session.add(activity)
        await session.commit()
        await session.refresh(activity)
        return activity
    
    # =========================================================================
    # Scenario 1: Registered User, Registration Closed, Can Still Withdraw
    # =========================================================================
    
    @pytest.mark.asyncio
    async def test_registered_user_after_registration_close(
        self,
        session: AsyncSession,
        test_organization,
        test_admin_user,
        test_student_user
    ):
        """
        KEY BUG FIX TEST:
        A registered user should see user_state=REGISTERED even after
        registration_close has passed.
        
        Old behavior (WRONG): user_state would be overwritten to show
        REGISTRATION_CLOSED because dates were checked first.
        """
        user, student = test_student_user
        
        # Create activity where registration is closed but activity hasn't started yet
        # Activity starts in 5 hours, so withdrawal is still allowed
        now = datetime.now(timezone.utc)
        activity = await self._create_test_activity(
            session=session,
            org_id=test_organization.id,
            created_by=test_admin_user.id,
            start_date=now + timedelta(hours=5),
            end_date=now + timedelta(hours=10),
            registration_close=now - timedelta(days=1),  # Closed yesterday
        )
        
        # Register the student
        registration = ActivityRegistration(
            activity_id=activity.id,
            student_id=student.id,
            status=RegistrationStatus.REGISTERED,
            registered_at=now - timedelta(days=2),  # Registered before close
        )
        session.add(registration)
        await session.commit()
        
        # ACT
        result = await ActivityService.get_student_registration_status(
            session=session,
            activity_id=activity.id,
            student_id=student.id,
        )
        
        # ASSERT - This is the key fix!
        assert result.user_state == UserRegistrationState.REGISTERED
        assert result.activity_state == ActivityRegistrationState.REGISTRATION_CLOSED
        assert result.actions.can_withdraw is True  # Still before lockdown
        assert result.actions.can_register is False
        assert result.deadlines.withdrawal_deadline is not None
    
    # =========================================================================
    # Scenario 2: Registered User, Within Lockdown Period
    # =========================================================================
    
    @pytest.mark.asyncio
    async def test_registered_user_within_lockdown(
        self,
        session: AsyncSession,
        test_organization,
        test_admin_user,
        test_student_user
    ):
        """
        A registered user within the withdrawal lockdown period
        should have can_withdraw=False.
        """
        user, student = test_student_user
        
        now = datetime.now(timezone.utc)
        # Activity starts in 30 minutes (within 1 hour lockdown)
        activity = await self._create_test_activity(
            session=session,
            org_id=test_organization.id,
            created_by=test_admin_user.id,
            start_date=now + timedelta(minutes=30),
            end_date=now + timedelta(hours=5),
            registration_close=now - timedelta(days=1),
        )
        
        registration = ActivityRegistration(
            activity_id=activity.id,
            student_id=student.id,
            status=RegistrationStatus.REGISTERED,
            registered_at=now - timedelta(days=2),
        )
        session.add(registration)
        await session.commit()
        
        # ACT
        result = await ActivityService.get_student_registration_status(
            session=session,
            activity_id=activity.id,
            student_id=student.id,
        )
        
        # ASSERT
        assert result.user_state == UserRegistrationState.REGISTERED
        assert result.activity_state == ActivityRegistrationState.REGISTRATION_CLOSED
        assert result.actions.can_withdraw is False  # Within lockdown!
    
    # =========================================================================
    # Scenario 3: Registered User, Activity Ended (Frontend shows "Completed")
    # =========================================================================
    
    @pytest.mark.asyncio
    async def test_registered_user_activity_ended(
        self,
        session: AsyncSession,
        test_organization,
        test_admin_user,
        test_student_user
    ):
        """
        KEY BUG FIX TEST:
        A registered user should see user_state=REGISTERED even after
        the activity has ended. Frontend derives "Completed" from:
        user_state == REGISTERED && activity_state == ACTIVITY_ENDED
        
        Old behavior (WRONG): Would show ACTIVITY_ENDED instead of REGISTERED.
        """
        user, student = test_student_user
        
        now = datetime.now(timezone.utc)
        activity = await self._create_test_activity(
            session=session,
            org_id=test_organization.id,
            created_by=test_admin_user.id,
            start_date=now - timedelta(days=2),
            end_date=now - timedelta(days=1),  # Ended yesterday
            registration_close=now - timedelta(days=5),
        )
        
        registration = ActivityRegistration(
            activity_id=activity.id,
            student_id=student.id,
            status=RegistrationStatus.REGISTERED,
            registered_at=now - timedelta(days=7),
        )
        session.add(registration)
        await session.commit()
        
        # ACT
        result = await ActivityService.get_student_registration_status(
            session=session,
            activity_id=activity.id,
            student_id=student.id,
        )
        
        # ASSERT - The key fix!
        assert result.user_state == UserRegistrationState.REGISTERED
        assert result.activity_state == ActivityRegistrationState.ACTIVITY_ENDED
        # Frontend derives "Completed" from these two values
        assert result.actions.can_withdraw is False
        assert result.actions.can_register is False
    
    # =========================================================================
    # Scenario 4: Non-Registered User, Activity Ended
    # =========================================================================
    
    @pytest.mark.asyncio
    async def test_not_registered_user_activity_ended(
        self,
        session: AsyncSession,
        test_organization,
        test_admin_user,
        test_student_user
    ):
        """
        A non-registered user should see user_state=NOT_REGISTERED
        and activity_state=ACTIVITY_ENDED when the activity has ended.
        
        Contrast with Scenario 3: This user sees "Activity Ended",
        while registered users see "Completed".
        """
        user, student = test_student_user
        
        now = datetime.now(timezone.utc)
        activity = await self._create_test_activity(
            session=session,
            org_id=test_organization.id,
            created_by=test_admin_user.id,
            start_date=now - timedelta(days=2),
            end_date=now - timedelta(days=1),  # Ended yesterday
            registration_close=now - timedelta(days=5),
        )
        # No registration for this student
        
        # ACT
        result = await ActivityService.get_student_registration_status(
            session=session,
            activity_id=activity.id,
            student_id=student.id,
        )
        
        # ASSERT
        assert result.user_state == UserRegistrationState.NOT_REGISTERED
        assert result.activity_state == ActivityRegistrationState.ACTIVITY_ENDED
        assert result.actions.can_register is False
        assert result.actions.can_withdraw is False
    
    # =========================================================================
    # Scenario 5: Waitlisted User, Can Leave
    # =========================================================================
    
    @pytest.mark.asyncio
    async def test_waitlisted_user_can_leave(
        self,
        session: AsyncSession,
        test_organization,
        test_admin_user,
        test_student_user
    ):
        """
        A waitlisted user should see user_state=WAITLISTED and
        can_leave_waitlist=True if before the withdrawal deadline.
        """
        user, student = test_student_user
        
        now = datetime.now(timezone.utc)
        activity = await self._create_test_activity(
            session=session,
            org_id=test_organization.id,
            created_by=test_admin_user.id,
            start_date=now + timedelta(hours=5),
            end_date=now + timedelta(hours=10),
            registration_close=now - timedelta(days=1),
        )
        
        waitlist_entry = RegistrationWaitlist(
            activity_id=activity.id,
            student_id=student.id,
            status=WaitlistStatus.WAITING,
            position=3,
            joined_at=now - timedelta(days=2),
        )
        session.add(waitlist_entry)
        await session.commit()
        
        # ACT
        result = await ActivityService.get_student_registration_status(
            session=session,
            activity_id=activity.id,
            student_id=student.id,
        )
        
        # ASSERT
        assert result.user_state == UserRegistrationState.WAITLISTED
        assert result.activity_state == ActivityRegistrationState.REGISTRATION_CLOSED
        assert result.waitlist_position == 3
        assert result.actions.can_leave_waitlist is True
        assert result.actions.can_withdraw is False  # Not registered
    
    # =========================================================================
    # Scenario 6: Previously Withdrawn User
    # =========================================================================
    
    @pytest.mark.asyncio
    async def test_previously_withdrawn_user(
        self,
        session: AsyncSession,
        test_organization,
        test_admin_user,
        test_student_user
    ):
        """
        A user who previously withdrew should see 
        user_state=PREVIOUSLY_WITHDRAWN and cannot re-register.
        """
        user, student = test_student_user
        
        now = datetime.now(timezone.utc)
        activity = await self._create_test_activity(
            session=session,
            org_id=test_organization.id,
            created_by=test_admin_user.id,
            start_date=now + timedelta(days=5),
            end_date=now + timedelta(days=6),
            registration_close=now + timedelta(days=3),  # Still open!
        )
        
        # Student withdrew
        registration = ActivityRegistration(
            activity_id=activity.id,
            student_id=student.id,
            status=RegistrationStatus.WITHDRAWN,
            registered_at=now - timedelta(days=2),
            withdrawn_at=now - timedelta(days=1),
        )
        session.add(registration)
        await session.commit()
        
        # ACT
        result = await ActivityService.get_student_registration_status(
            session=session,
            activity_id=activity.id,
            student_id=student.id,
        )
        
        # ASSERT
        assert result.user_state == UserRegistrationState.PREVIOUSLY_WITHDRAWN
        assert result.activity_state == ActivityRegistrationState.REGISTRATION_OPEN
        assert result.actions.can_register is False  # Cannot re-register!
        assert result.actions.can_withdraw is False
    
    # =========================================================================
    # Scenario 7: Non-Registered, Can Register
    # =========================================================================
    
    @pytest.mark.asyncio
    async def test_not_registered_can_register(
        self,
        session: AsyncSession,
        test_organization,
        test_admin_user,
        test_student_user
    ):
        """
        A non-registered user with open registration and available seats
        should have can_register=True.
        """
        user, student = test_student_user
        
        now = datetime.now(timezone.utc)
        activity = await self._create_test_activity(
            session=session,
            org_id=test_organization.id,
            created_by=test_admin_user.id,
            start_date=now + timedelta(days=5),
            end_date=now + timedelta(days=6),
            registration_close=now + timedelta(days=3),  # Still open
        )
        
        # ACT
        result = await ActivityService.get_student_registration_status(
            session=session,
            activity_id=activity.id,
            student_id=student.id,
        )
        
        # ASSERT
        assert result.user_state == UserRegistrationState.NOT_REGISTERED
        assert result.activity_state == ActivityRegistrationState.REGISTRATION_OPEN
        assert result.actions.can_register is True
        assert result.actions.can_join_waitlist is False
    
    # =========================================================================
    # Scenario 8: Non-Registered, Activity Full, Can Join Waitlist
    # =========================================================================
    
    @pytest.mark.asyncio
    async def test_not_registered_can_join_waitlist(
        self,
        session: AsyncSession,
        test_organization,
        test_admin_user,
        test_student_user
    ):
        """
        When activity is full but waitlist has space, 
        user should have can_join_waitlist=True.
        """
        user, student = test_student_user
        
        now = datetime.now(timezone.utc)
        activity = await self._create_test_activity(
            session=session,
            org_id=test_organization.id,
            created_by=test_admin_user.id,
            start_date=now + timedelta(days=5),
            end_date=now + timedelta(days=6),
            registration_close=now + timedelta(days=3),
            max_participants=1,  # Only 1 spot
            has_waitlist=True,
            waitlist_max=5,
        )
        
        # Fill the activity with another student
        from app.models.student import Student
        from app.models.user import User
        from app.models.enums import UserType
        import uuid
        
        other_user = User(
            id=str(uuid.uuid4()),
            email="other@test.com",
            password_hash="fake",
            name="Other Student",
            user_type=UserType.STUDENT,
            is_active=True
        )
        session.add(other_user)
        await session.commit()
        
        other_student = Student(
            user_id=other_user.id,
            student_id="STU002",
            first_name="Other",
            last_name="Person",
            faculty="Science"
        )
        session.add(other_student)
        await session.commit()
        
        # Register the other student to fill the activity
        other_reg = ActivityRegistration(
            activity_id=activity.id,
            student_id=other_student.id,
            status=RegistrationStatus.REGISTERED,
            registered_at=now - timedelta(hours=1),
        )
        session.add(other_reg)
        await session.commit()
        
        # ACT
        result = await ActivityService.get_student_registration_status(
            session=session,
            activity_id=activity.id,
            student_id=student.id,
        )
        
        # ASSERT
        assert result.user_state == UserRegistrationState.NOT_REGISTERED
        assert result.activity_state == ActivityRegistrationState.CAPACITY_FULL
        assert result.actions.can_register is False
        assert result.actions.can_join_waitlist is True
    
    # =========================================================================
    # Scenario 9: Activity Not Published
    # =========================================================================
    
    @pytest.mark.asyncio
    async def test_activity_not_published(
        self,
        session: AsyncSession,
        test_organization,
        test_admin_user,
        test_student_user
    ):
        """
        An unpublished activity should show activity_state=NOT_AVAILABLE.
        """
        user, student = test_student_user
        
        now = datetime.now(timezone.utc)
        activity = await self._create_test_activity(
            session=session,
            org_id=test_organization.id,
            created_by=test_admin_user.id,
            start_date=now + timedelta(days=5),
            end_date=now + timedelta(days=6),
            registration_close=now + timedelta(days=3),
            status=ActivityStatus.DRAFT,  # Not published!
        )
        
        # ACT
        result = await ActivityService.get_student_registration_status(
            session=session,
            activity_id=activity.id,
            student_id=student.id,
        )
        
        # ASSERT
        assert result.user_state == UserRegistrationState.NOT_REGISTERED
        assert result.activity_state == ActivityRegistrationState.NOT_AVAILABLE
        assert result.actions.can_register is False
    
    # =========================================================================
    # Edge Case: Exactly at Withdrawal Deadline
    # =========================================================================
    
    @pytest.mark.asyncio
    async def test_exactly_at_withdrawal_deadline(
        self,
        session: AsyncSession,
        test_organization,
        test_admin_user,
        test_student_user
    ):
        """
        When exactly at the withdrawal deadline (now == deadline),
        can_withdraw should be False (deadline has passed).
        """
        user, student = test_student_user
        
        now = datetime.now(timezone.utc)
        # Activity starts exactly WITHDRAWAL_LOCKDOWN_HOURS from now
        activity = await self._create_test_activity(
            session=session,
            org_id=test_organization.id,
            created_by=test_admin_user.id,
            start_date=now + timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS),
            end_date=now + timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS + 5),
            registration_close=now - timedelta(days=1),
        )
        
        registration = ActivityRegistration(
            activity_id=activity.id,
            student_id=student.id,
            status=RegistrationStatus.REGISTERED,
            registered_at=now - timedelta(days=2),
        )
        session.add(registration)
        await session.commit()
        
        # ACT
        result = await ActivityService.get_student_registration_status(
            session=session,
            activity_id=activity.id,
            student_id=student.id,
        )
        
        # ASSERT - At deadline, withdrawal should be closed
        assert result.user_state == UserRegistrationState.REGISTERED
        assert result.actions.can_withdraw is False  # Deadline reached