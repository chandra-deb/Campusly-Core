"""
Unit Tests for AttendanceService

📚 LEARNING NOTE:
-----------------
These tests verify the core attendance logic:
1. Creating QR windows
2. Validating QR scans
3. Recording attendance
4. Progress tracking

We test the SERVICE layer directly, not through HTTP endpoints.
"""
import pytest
from datetime import datetime, timedelta, timezone

from sqlmodel.ext.asyncio.session import AsyncSession

# Import what we're testing
from app.services.attendance_service import AttendanceService
from app.schemas.attendance import (
    AttendanceWindowCreateRequest,
    QRScanRequest
)
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.attendance_check import AttendanceCheck
from app.models.activity_registration import ActivityRegistration
from app.models.enums import (
    ActivityStatus, 
    ActivityType, 
    RegistrationStatus
)
from app.exceptions import NotFoundError, ValidationError


# =============================================================================
# 📚 FIXTURES - Test Data Setup
# =============================================================================

@pytest.fixture
async def test_activity(session: AsyncSession, test_organization, test_admin_user):
    """Create a published activity with a session."""
    activity = Activity(
        org_id=test_organization.id,
        title="Test Activity",
        description="Activity for testing attendance",
        location="Room 101",
        category="academic",  # String value, not enum
        type=ActivityType.GENERAL,
        start_date=datetime.now(timezone.utc) + timedelta(days=1),
        end_date=datetime.now(timezone.utc) + timedelta(days=1),
        registration_open=datetime.now(timezone.utc) - timedelta(days=1),
        registration_close=datetime.now(timezone.utc) + timedelta(hours=12),
        status=ActivityStatus.PUBLISHED,
        created_by=test_admin_user.id  # Correct field name
    )
    session.add(activity)
    await session.commit()
    await session.refresh(activity)
    return activity


@pytest.fixture
async def test_session(session: AsyncSession, test_activity):
    """Create an activity session for the test activity."""
    session_date = datetime.now(timezone.utc).date() + timedelta(days=1)
    start_time = datetime.combine(session_date, datetime.min.time()).replace(tzinfo=timezone.utc) + timedelta(hours=9)
    end_time = datetime.combine(session_date, datetime.min.time()).replace(tzinfo=timezone.utc) + timedelta(hours=17)
    
    activity_session = ActivitySession(
        activity_id=test_activity.id,
        session_number=1,  # Required field
        session_date=session_date,
        start_time=start_time,
        end_time=end_time,
        location="Room 101"
    )
    session.add(activity_session)
    await session.commit()
    await session.refresh(activity_session)
    return activity_session


@pytest.fixture
async def registered_student(session: AsyncSession, test_student_user, test_activity):
    """Create a student registered for the test activity."""
    user, student = test_student_user
    
    registration = ActivityRegistration(
        student_id=student.id,
        activity_id=test_activity.id,
        status=RegistrationStatus.REGISTERED  # Correct enum value
    )
    session.add(registration)
    await session.commit()
    await session.refresh(registration)
    
    return student


@pytest.fixture
async def test_window(session: AsyncSession, test_session):
    """Create an active attendance window."""
    # Use None for optional fields when is_live=True
    now = datetime.now(timezone.utc)
    request = AttendanceWindowCreateRequest(
        is_live=True,
        duration_minutes=10,
        opens_at=None,
        closes_at=None
    )
    
    window = await AttendanceService.create_window(
        session=session,
        session_id=test_session.id,
        request=request
    )
    return window


# =============================================================================
# Test: Window Creation
# =============================================================================

class TestCreateWindow:
    """Test cases for AttendanceService.create_window()"""
    
    @pytest.mark.asyncio
    async def test_create_live_window_success(
        self,
        session: AsyncSession,
        test_session
    ):
        """
        Test: Creating a live window should set opens_at to now
        and closes_at to now + duration_minutes.
        """
        # ARRANGE
        request = AttendanceWindowCreateRequest(
            is_live=True,
            duration_minutes=15
        )
        
        # ACT
        window = await AttendanceService.create_window(
            session=session,
            session_id=test_session.id,
            request=request
        )
        
        # ASSERT
        assert window is not None
        assert window.id is not None
        assert window.session_id == test_session.id
        assert window.is_active is True
        assert window.qr_token is not None
        assert len(window.qr_token) >= 32  # URL-safe token
        assert window.window_number == 1
        
        # Check time window (use naive datetime since service uses utcnow)
        from datetime import datetime as dt
        now = dt.utcnow()
        assert window.opens_at <= now
        assert window.closes_at > now
        
    @pytest.mark.asyncio
    async def test_create_scheduled_window_success(
        self,
        session: AsyncSession,
        test_session
    ):
        """
        Test: Creating a scheduled window should use provided times.
        """
        # ARRANGE - Use naive datetimes to match service behavior
        from datetime import datetime as dt
        opens_at = dt.utcnow() + timedelta(hours=1)
        closes_at = opens_at + timedelta(minutes=30)
        
        request = AttendanceWindowCreateRequest(
            is_live=False,
            opens_at=opens_at,
            closes_at=closes_at
        )
        
        # ACT
        window = await AttendanceService.create_window(
            session=session,
            session_id=test_session.id,
            request=request
        )
        
        # ASSERT
        assert window.opens_at.replace(tzinfo=None) == opens_at.replace(tzinfo=None)
        assert window.closes_at.replace(tzinfo=None) == closes_at.replace(tzinfo=None)
        
    @pytest.mark.asyncio
    async def test_window_number_increments(
        self,
        session: AsyncSession,
        test_session
    ):
        """
        Test: Creating multiple windows should increment window_number.
        """
        # ARRANGE
        request = AttendanceWindowCreateRequest(is_live=True, duration_minutes=5)
        
        # ACT - Create 3 windows
        window1 = await AttendanceService.create_window(
            session=session, session_id=test_session.id, request=request
        )
        window2 = await AttendanceService.create_window(
            session=session, session_id=test_session.id, request=request
        )
        window3 = await AttendanceService.create_window(
            session=session, session_id=test_session.id, request=request
        )
        
        # ASSERT
        assert window1.window_number == 1
        assert window2.window_number == 2
        assert window3.window_number == 3
        
    @pytest.mark.asyncio
    async def test_create_window_invalid_session_fails(
        self,
        session: AsyncSession
    ):
        """
        Test: Creating window for non-existent session should fail.
        """
        request = AttendanceWindowCreateRequest(is_live=True, duration_minutes=10)
        
        with pytest.raises(NotFoundError):
            await AttendanceService.create_window(
                session=session,
                session_id=99999,  # Non-existent
                request=request
            )


# =============================================================================
# Test: QR Scan Validation
# =============================================================================

class TestValidateAndRecordScan:
    """Test cases for AttendanceService.validate_and_record_scan()"""
    
    @pytest.mark.asyncio
    async def test_scan_success(
        self,
        session: AsyncSession,
        test_window,
        registered_student
    ):
        """
        Test: Valid scan from registered student should succeed.
        """
        # ARRANGE
        request = QRScanRequest(qr_token=test_window.qr_token)
        
        # ACT
        result = await AttendanceService.validate_and_record_scan(
            session=session,
            student_id=registered_student.id,
            request=request,
            device_info="Test Browser"
        )
        
        # ASSERT
        assert result["success"] is True
        assert "Attendance recorded" in result["message"]
        
    @pytest.mark.asyncio
    async def test_scan_invalid_token_fails(
        self,
        session: AsyncSession,
        registered_student
    ):
        """
        Test: Invalid QR token should fail.
        """
        request = QRScanRequest(qr_token="invalid_token_12345")
        
        result = await AttendanceService.validate_and_record_scan(
            session=session,
            student_id=registered_student.id,
            request=request
        )
        
        assert result["success"] is False
        assert "Invalid" in result["message"] or "not found" in result["message"].lower()
        
    @pytest.mark.asyncio
    async def test_scan_not_registered_fails(
        self,
        session: AsyncSession,
        test_window,
        test_student_user
    ):
        """
        Test: Student not registered for activity should be rejected.
        
        📚 KEY TEST: This validates the registration check we added!
        """
        user, student = test_student_user
        # Note: student is NOT registered for the activity
        
        request = QRScanRequest(qr_token=test_window.qr_token)
        
        result = await AttendanceService.validate_and_record_scan(
            session=session,
            student_id=student.id,
            request=request
        )
        
        assert result["success"] is False
        assert "not registered" in result["message"].lower()
        
    @pytest.mark.asyncio
    async def test_scan_duplicate_fails(
        self,
        session: AsyncSession,
        test_window,
        registered_student
    ):
        """
        Test: Scanning the same window twice should fail.
        
        📚 ANTI-CHEAT: Prevents students from sharing QR codes.
        """
        request = QRScanRequest(qr_token=test_window.qr_token)
        
        # First scan - should succeed
        result1 = await AttendanceService.validate_and_record_scan(
            session=session,
            student_id=registered_student.id,
            request=request
        )
        assert result1["success"] is True
        
        # Second scan - should fail
        result2 = await AttendanceService.validate_and_record_scan(
            session=session,
            student_id=registered_student.id,
            request=request
        )
        
        assert result2["success"] is False
        assert "already" in result2["message"].lower()
        
    @pytest.mark.asyncio
    async def test_scan_inactive_window_fails(
        self,
        session: AsyncSession,
        test_window,
        registered_student
    ):
        """
        Test: Scanning a manually closed window should fail.
        """
        # ARRANGE - Close the window
        await AttendanceService.deactivate_window(
            session=session,
            window_id=test_window.id
        )
        
        request = QRScanRequest(qr_token=test_window.qr_token)
        
        # ACT
        result = await AttendanceService.validate_and_record_scan(
            session=session,
            student_id=registered_student.id,
            request=request
        )
        
        # ASSERT
        assert result["success"] is False
        assert "closed" in result["message"].lower() or "active" in result["message"].lower()


# =============================================================================
# Test: Window Management
# =============================================================================

class TestWindowManagement:
    """Test cases for window listing and deactivation."""
    
    @pytest.mark.asyncio
    async def test_get_session_windows(
        self,
        session: AsyncSession,
        test_session
    ):
        """Test: Get all windows for a session."""
        # ARRANGE - Create multiple windows
        request = AttendanceWindowCreateRequest(is_live=True, duration_minutes=5)
        await AttendanceService.create_window(
            session=session, session_id=test_session.id, request=request
        )
        await AttendanceService.create_window(
            session=session, session_id=test_session.id, request=request
        )
        
        # ACT
        windows = await AttendanceService.get_session_windows(
            session=session,
            session_id=test_session.id
        )
        
        # ASSERT
        assert len(windows) == 2
        
    @pytest.mark.asyncio
    async def test_deactivate_window(
        self,
        session: AsyncSession,
        test_window
    ):
        """Test: Deactivating a window sets is_active to False."""
        # ACT
        updated = await AttendanceService.deactivate_window(
            session=session,
            window_id=test_window.id
        )
        
        # ASSERT
        assert updated.is_active is False
        
    @pytest.mark.asyncio
    async def test_get_window_by_id(
        self,
        session: AsyncSession,
        test_window
    ):
        """Test: Get window by ID."""
        window = await AttendanceService.get_window_by_id(
            session=session,
            window_id=test_window.id
        )
        
        assert window is not None
        assert window.id == test_window.id
        
    @pytest.mark.asyncio
    async def test_get_window_by_id_not_found(
        self,
        session: AsyncSession
    ):
        """Test: Get non-existent window returns None."""
        window = await AttendanceService.get_window_by_id(
            session=session,
            window_id=99999
        )
        
        assert window is None


# =============================================================================
# Test: Registration Check
# =============================================================================

class TestRegistrationCheck:
    """Test cases for check_student_registration()."""
    
    @pytest.mark.asyncio
    async def test_check_registered_student(
        self,
        session: AsyncSession,
        registered_student,
        test_activity
    ):
        """Test: Registered student returns True."""
        is_registered = await AttendanceService.check_student_registration(
            session=session,
            student_id=registered_student.id,
            activity_id=test_activity.id
        )
        
        assert is_registered is True
        
    @pytest.mark.asyncio
    async def test_check_unregistered_student(
        self,
        session: AsyncSession,
        test_student_user,
        test_activity
    ):
        """Test: Unregistered student returns False."""
        user, student = test_student_user
        
        is_registered = await AttendanceService.check_student_registration(
            session=session,
            student_id=student.id,
            activity_id=test_activity.id
        )
        
        assert is_registered is False


# =============================================================================
# Test: Attendance Progress
# =============================================================================

class TestAttendanceProgress:
    """Test cases for get_student_attendance_progress()."""
    
    @pytest.mark.asyncio
    async def test_progress_with_no_attendance(
        self,
        session: AsyncSession,
        registered_student,
        test_activity,
        test_session,
        test_window
    ):
        """Test: Progress shows 0 attended when student hasn't scanned."""
        progress = await AttendanceService.get_student_attendance_progress(
            session=session,
            student_id=registered_student.id,
            activity_id=test_activity.id
        )
        
        assert progress["summary"]["total_windows_attended"] == 0
        assert len(progress["sessions"]) == 1
        
    @pytest.mark.asyncio
    async def test_progress_after_attendance(
        self,
        session: AsyncSession,
        registered_student,
        test_activity,
        test_window
    ):
        """Test: Progress shows correct count after scanning."""
        # ARRANGE - Record attendance
        request = QRScanRequest(qr_token=test_window.qr_token)
        await AttendanceService.validate_and_record_scan(
            session=session,
            student_id=registered_student.id,
            request=request
        )
        
        # ACT
        progress = await AttendanceService.get_student_attendance_progress(
            session=session,
            student_id=registered_student.id,
            activity_id=test_activity.id
        )
        
        # ASSERT
        assert progress["summary"]["total_windows_attended"] == 1
