"""
Setup activity infrastructure for load testing.
Creates organization, activity, session, and 10-minute QR window.
This is a minimal helper that focuses only on activity setup,
while student creation is handled by existing create_random_students.py
"""
import asyncio
import sys
import argparse
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlmodel import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import async_session_maker
from app.models.user import User
from app.models.student import Student
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.enums import UserType, OrgRole, ActivityStatus
from app.services.attendance_service import AttendanceService
from app.core.security import hash_password


async def get_or_create_load_test_org(session: AsyncSession):
    """Get existing or create load test organization."""
    # Check if org exists
    stmt = select(Organization).where(Organization.name == "Load Test Organization")
    result = await session.exec(stmt)
    org = result.first()
    
    if org:
        return org
    
    # Create admin user
    admin_email = "loadtest_admin@university.edu"
    stmt = select(User).where(User.email == admin_email)
    result = await session.exec(stmt)
    admin = result.first()
    
    if not admin:
        admin = User(
            id=str(uuid.uuid4()),
            email=admin_email,
            name="Load Test Admin",
            password_hash=hash_password("password123"),
            user_type=UserType.ADMIN
        )
        session.add(admin)
        await session.commit()
        await session.refresh(admin)
    
    # Create org
    org = Organization(
        name="Load Test Organization",
        description="Organization for load testing QR attendance",
        head_user_id=admin.id
    )
    session.add(org)
    await session.commit()
    await session.refresh(org)
    
    # Create president
    president_email = "loadtest_president@university.edu"
    stmt = select(User).where(User.email == president_email)
    result = await session.exec(stmt)
    president_user = result.first()
    
    if not president_user:
        president_user = User(
            id=str(uuid.uuid4()),
            email=president_email,
            name="Load Test President",
            password_hash=hash_password("password123"),
            user_type=UserType.STUDENT
        )
        session.add(president_user)
        await session.commit()
        await session.refresh(president_user)
        
        president_student = Student(
            user_id=president_user.id,
            student_id="LT-PRES",
            department="Load Testing",
            year_of_study=4
        )
        session.add(president_student)
        await session.commit()
        await session.refresh(president_student)
        
        role = OrganizationRole(
            organization_id=org.id,
            student_id=president_student.id,
            role_type=OrgRole.PRESIDENT
        )
        session.add(role)
        await session.commit()
    
    return org


async def create_activity_with_window(session: AsyncSession, org: Organization):
    """Create activity, session, and 10-minute window."""
    # Check if activity exists
    stmt = select(Activity).where(
        Activity.organization_id == org.id,
        Activity.title == "Load Test QR Attendance"
    )
    result = await session.exec(stmt)
    activity = result.first()
    
    if not activity:
        activity = Activity(
            organization_id=org.id,
            title="Load Test QR Attendance",
            description="Activity for testing QR code scanning under load",
            activity_type="General",
            status=ActivityStatus.PUBLISHED,
            max_participants=500,
            registration_opens_at=datetime.now(timezone.utc) - timedelta(days=1),
            registration_closes_at=datetime.now(timezone.utc) + timedelta(days=7),
            activity_starts_at=datetime.now(timezone.utc),
            activity_ends_at=datetime.now(timezone.utc) + timedelta(hours=2)
        )
        session.add(activity)
        await session.commit()
        await session.refresh(activity)
    
    # Get or create session
    stmt = select(ActivitySession).where(
        ActivitySession.activity_id == activity.id,
        ActivitySession.session_number == 1
    )
    result = await session.exec(stmt)
    activity_session = result.first()
    
    if not activity_session:
        activity_session = ActivitySession(
            activity_id=activity.id,
            session_number=1,
            session_date=datetime.now(timezone.utc).date(),
            location="Load Test Hall",
            notes="Load testing session"
        )
        session.add(activity_session)
        await session.commit()
        await session.refresh(activity_session)
    
    # Create fresh 10-minute window
    now = datetime.now(timezone.utc)
    window = AttendanceWindow(
        session_id=activity_session.id,
        window_number=1,
        qr_token=AttendanceService.generate_qr_token(),
        opens_at=now,
        closes_at=now + timedelta(minutes=10),
        is_active=True,
        created_by_role_id=None
    )
    session.add(window)
    await session.commit()
    await session.refresh(window)
    
    return activity, activity_session, window


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--get-token-only", action="store_true")
    parser.add_argument("--get-activity-id", action="store_true")
    args = parser.parse_args()
    
    async with async_session_maker() as session:
        org = await get_or_create_load_test_org(session)
        activity, session_obj, window = await create_activity_with_window(session, org)
        
        if args.get_token_only:
            print(window.qr_token)
        elif args.get_activity_id:
            print(activity.id)
        else:
            print("✅ Created activity infrastructure")
            print(f"   Activity ID: {activity.id}")
            print(f"   Session ID: {session_obj.id}")
            print(f"   QR Token: {window.qr_token}")
            print(f"   Window: 10 minutes from now")


if __name__ == "__main__":
    asyncio.run(main())
