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
from app.models.enums import ActivityStatus, ActivityType, ActivityCategory
from app.exceptions import NotFoundError, ValidationError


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