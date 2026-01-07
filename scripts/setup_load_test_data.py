"""
Setup data for QR attendance load testing.
Creates organization, activity, session, 10-minute window, test students, and registrations.
"""
import asyncio
import sys
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlmodel import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import engine, async_session_maker
from app.models.user import User
from app.models.student import Student
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.activity_registration import ActivityRegistration
from app.models.enums import UserType, OrgRole, ActivityStatus, ActivityType, RegistrationStatus
from app.services.attendance_service import AttendanceService


class LoadTestDataSetup:
    """Setup all data needed for QR attendance load testing."""
    
    def __init__(
        self,
        num_students: int = 200,
        president_email: str = "tusar@g.com",
        president_password: str = "tusar123",
    ):
        self.num_students = num_students
        self.test_prefix = "loadtest"
        self.default_password = "password123"
        self.president_email = president_email
        self.president_password = president_password
        
    async def cleanup_existing_data(self, session: AsyncSession):
        """Remove any existing load test data using raw SQL for clean deletion."""
        print("🧹 Cleaning up existing load test data...")
        
        from sqlalchemy import text
        
        # Use raw SQL to delete in proper order, avoiding SQLAlchemy's FK nullification
        # This is more reliable for cleanup
        
        # Count before deletion
        result = await session.exec(select(User).where(User.email.like(f"{self.test_prefix}%")))
        user_count = len(result.all())
        
        result = await session.exec(select(Organization).where(Organization.name.like("Load Test%")))
        org_count = len(result.all())
        
        # Delete in proper cascade order using raw SQL
        await session.exec(text("""
            DELETE FROM activity_registrations 
            WHERE activity_id IN (
                SELECT id FROM activities 
                WHERE org_id IN (
                    SELECT id FROM organizations WHERE name LIKE 'Load Test%'
                )
            )
        """))
        
        await session.exec(text("""
            DELETE FROM attendance_checks 
            WHERE window_id IN (
                SELECT w.id FROM attendance_windows w
                JOIN activity_sessions s ON w.session_id = s.id
                JOIN activities a ON s.activity_id = a.id
                WHERE a.org_id IN (
                    SELECT id FROM organizations WHERE name LIKE 'Load Test%'
                )
            )
        """))
        
        await session.exec(text("""
            DELETE FROM attendance_windows 
            WHERE session_id IN (
                SELECT s.id FROM activity_sessions s
                JOIN activities a ON s.activity_id = a.id
                WHERE a.org_id IN (
                    SELECT id FROM organizations WHERE name LIKE 'Load Test%'
                )
            )
        """))
        
        await session.exec(text("""
            DELETE FROM activity_sessions 
            WHERE activity_id IN (
                SELECT id FROM activities 
                WHERE org_id IN (
                    SELECT id FROM organizations WHERE name LIKE 'Load Test%'
                )
            )
        """))
        
        await session.exec(text("""
            DELETE FROM activities 
            WHERE org_id IN (
                SELECT id FROM organizations WHERE name LIKE 'Load Test%'
            )
        """))
        
        await session.exec(text("""
            DELETE FROM organization_roles 
            WHERE org_id IN (
                SELECT id FROM organizations WHERE name LIKE 'Load Test%'
            )
        """))
        
        await session.exec(text("DELETE FROM organizations WHERE name LIKE 'Load Test%'"))
        
        await session.exec(text("""
            DELETE FROM students 
            WHERE user_id IN (
                SELECT id FROM users WHERE email LIKE 'loadtest%'
            )
        """))
        
        await session.exec(text("DELETE FROM users WHERE email LIKE 'loadtest%'"))
        
        await session.commit()
        
        print(f"✅ Cleaned up {user_count} users and {org_count} organizations")
    
    async def create_admin(self, session: AsyncSession) -> User:
        """Create or get load test admin."""
        email = f"{self.test_prefix}_admin@university.edu"
        
        stmt = select(User).where(User.email == email)
        result = await session.exec(stmt)
        admin = result.first()
        
        if admin:
            print(f"✅ Using existing admin: {email}")
            return admin
        
        from app.core.security import hash_password
        
        admin = User(
            id=str(uuid.uuid4()),
            email=email,
            name="Load Test Admin",
            password_hash=hash_password(self.default_password),
            user_type=UserType.ADMIN
        )
        session.add(admin)
        await session.commit()
        await session.refresh(admin)
        
        print(f"✅ Created admin: {email}")
        return admin
    
    async def create_organization(
        self, session: AsyncSession, admin: User
    ) -> tuple[Organization, User]:
        """Create load test organization with provided president account."""
        print("\n📋 Creating organization...")
        
        # Create organization
        org = Organization(
            name="Load Test Organization",
            description="Organization for load testing QR attendance",
            created_by=admin.id
        )
        session.add(org)
        await session.commit()
        await session.refresh(org)
        
        # Create or reuse president user
        from app.core.security import hash_password

        stmt = select(User).where(User.email == self.president_email)
        result = await session.exec(stmt)
        president_user = result.first()

        if president_user:
            president_user.password_hash = hash_password(self.president_password)
            president_user.user_type = UserType.STUDENT
            if not president_user.name:
                president_user.name = "Load Test President"
            session.add(president_user)
            await session.commit()
            await session.refresh(president_user)
            print(f"✅ Using existing president: {self.president_email}")
        else:
            president_user = User(
                id=str(uuid.uuid4()),
                email=self.president_email,
                name="Load Test President",
                password_hash=hash_password(self.president_password),
                user_type=UserType.STUDENT,
            )
            session.add(president_user)
            await session.commit()
            await session.refresh(president_user)
            print(f"✅ Created president: {self.president_email}")

        # Ensure student profile exists
        stmt = select(Student).where(Student.user_id == president_user.id)
        result = await session.exec(stmt)
        president_student = result.first()

        if not president_student:
            president_student = Student(
                user_id=president_user.id,
                student_id="LT-PRES",
                department="Load Testing",
                year=4,
            )
            session.add(president_student)
            await session.commit()
            await session.refresh(president_student)
            print("✅ Created student profile for president")

        # Assign president role if missing
        assert org.id is not None
        assert president_student.id is not None

        stmt = select(OrganizationRole).where(
            OrganizationRole.org_id == org.id,
            OrganizationRole.student_id == president_student.id,
            OrganizationRole.role == OrgRole.PRESIDENT,
        )
        result = await session.exec(stmt)
        role = result.first()

        if not role:
            role = OrganizationRole(
                org_id=org.id,
                student_id=president_student.id,
                role=OrgRole.PRESIDENT,
            )
            session.add(role)
            await session.commit()
            print("✅ Assigned president role")
        else:
            print("✅ President role already assigned")

        print(
            f"✅ Organization '{org.name}' ready with president {self.president_email}"
        )
        return org, president_user
    
    async def create_activity(
        self, session: AsyncSession, org: Organization, created_by_user: User
    ) -> Activity:
        """Create and publish load test activity."""
        print("\n🎯 Creating activity...")
        
        assert org.id is not None
        assert created_by_user.id is not None
        
        activity = Activity(
            org_id=org.id,
            created_by=created_by_user.id,
            title="Load Test QR Attendance",
            description="Activity for testing QR code scanning under load",
            type=ActivityType.GENERAL,
            status=ActivityStatus.PUBLISHED,
            max_participants=500,
            registration_open=datetime.now(timezone.utc) - timedelta(days=1),
            registration_close=datetime.now(timezone.utc) + timedelta(days=7),
            start_date=datetime.now(timezone.utc),
            end_date=datetime.now(timezone.utc) + timedelta(hours=2)
        )
        session.add(activity)
        await session.commit()
        await session.refresh(activity)
        
        print(f"✅ Created activity '{activity.title}' (ID: {activity.id})")
        return activity
    
    async def create_session_and_window(
        self, 
        session: AsyncSession, 
        activity: Activity
    ) -> tuple[ActivitySession, AttendanceWindow]:
        """Create session with active 10-minute attendance window."""
        print("\n📅 Creating session and attendance window...")
        
        assert activity.id is not None
        
        # Create session for today
        now = datetime.now(timezone.utc)
        activity_session = ActivitySession(
            activity_id=activity.id,
            session_number=1,
            session_date=now.date(),
            location="Load Test Hall",
            start_time=now,
            end_time=now + timedelta(hours=2)
        )
        session.add(activity_session)
        await session.commit()
        await session.refresh(activity_session)
        
        # Create 10-minute window starting now
        assert activity_session.id is not None
        
        window_now = datetime.now(timezone.utc)
        window = AttendanceWindow(
            session_id=activity_session.id,
            window_number=1,
            qr_token=AttendanceService.generate_qr_token(),
            opens_at=window_now,
            closes_at=window_now + timedelta(minutes=10),
            is_active=True
        )
        session.add(window)
        await session.commit()
        await session.refresh(window)
        
        print(f"✅ Created session {activity_session.session_number}")
        print(f"✅ Created 10-minute window (token: {window.qr_token})")
        print(f"   Opens: {window.opens_at}")
        print(f"   Closes: {window.closes_at}")
        
        return activity_session, window
    
    async def create_students(self, session: AsyncSession) -> list[Student]:
        """Create test student accounts."""
        print(f"\n👥 Creating {self.num_students} test students...")
        
        from app.core.security import hash_password
        students = []
        
        for i in range(self.num_students):
            # Create user
            user = User(
                id=str(uuid.uuid4()),
                email=f"{self.test_prefix}_{i}@university.edu",
                name=f"LoadTest Student {i}",
                password_hash=hash_password(self.default_password),
                user_type=UserType.STUDENT
            )
            session.add(user)
            await session.flush()  # Get user.id
            
            # Create student profile
            student = Student(
                user_id=user.id,
                student_id=f"LT-{i:05d}",
                department="Load Testing",
                year=(i % 4) + 1  # Mix of years 1-4
            )
            session.add(student)
            students.append(student)
            
            if (i + 1) % 50 == 0:
                print(f"   Created {i + 1}/{self.num_students} students...")
        
        await session.commit()
        
        # Refresh all to get IDs
        for student in students:
            await session.refresh(student)
        
        print(f"✅ Created {len(students)} students")
        return students
    
    async def register_students(
        self, 
        session: AsyncSession, 
        students: list[Student], 
        activity: Activity
    ):
        """Register all students for the activity."""
        print(f"\n📝 Registering {len(students)} students for activity...")
        
        assert activity.id is not None
        
        for i, student in enumerate(students):
            assert student.id is not None
            
            registration = ActivityRegistration(
                student_id=student.id,
                activity_id=activity.id,
                status=RegistrationStatus.REGISTERED,
                registered_at=datetime.now(timezone.utc)
            )
            session.add(registration)
            
            if (i + 1) % 50 == 0:
                print(f"   Registered {i + 1}/{len(students)} students...")
        
        await session.commit()
        print(f"✅ Registered all {len(students)} students")
    
    async def run_setup(self) -> dict:
        """Execute full setup and return test data details."""
        async with async_session_maker() as session:
            # Clean up old data
            await self.cleanup_existing_data(session)
            
            # Create infrastructure
            admin = await self.create_admin(session)
            org, president_user = await self.create_organization(session, admin)
            activity = await self.create_activity(session, org, president_user)
            activity_session, window = await self.create_session_and_window(session, activity)
            
            # Create and register students
            students = await self.create_students(session)
            await self.register_students(session, students, activity)
            
            print("\n" + "="*60)
            print("✅ LOAD TEST DATA SETUP COMPLETE")
            print("="*60)
            
            return {
                "num_students": len(students),
                "activity_id": activity.id,
                "session_id": activity_session.id,
                "window_id": window.id,
                "qr_token": window.qr_token,
                "window_opens": window.opens_at.isoformat(),
                "window_closes": window.closes_at.isoformat(),
                "test_email_pattern": f"{self.test_prefix}_N@university.edu",
                "default_password": self.default_password
            }


async def main():
    """Main entry point."""
    import argparse
    
    parser = argparse.ArgumentParser(description="Setup QR attendance load test data")
    parser.add_argument(
        "--students",
        type=int,
        default=200,
        help="Number of test students to create (default: 200)"
    )
    parser.add_argument(
        "--president-email",
        type=str,
        default="tusar@g.com",
        help="Email of the president account that should own the activity",
    )
    parser.add_argument(
        "--president-password",
        type=str,
        default="tusar123",
        help="Password to (re)apply to the president account",
    )
    args = parser.parse_args()
    
    print("="*60)
    print("QR ATTENDANCE LOAD TEST - DATA SETUP")
    print("="*60)
    print(f"Creating {args.students} test students...")
    print()
    
    setup = LoadTestDataSetup(
        num_students=args.students,
        president_email=args.president_email,
        president_password=args.president_password,
    )
    result = await setup.run_setup()
    
    print("\n📊 Test Data Summary:")
    print(f"   Students: {result['num_students']}")
    print(f"   Activity ID: {result['activity_id']}")
    print(f"   Session ID: {result['session_id']}")
    print(f"   QR Token: {result['qr_token']}")
    print(f"   Window Duration: 10 minutes")
    print(f"   Test Email Pattern: {result['test_email_pattern']}")
    print(f"   Default Password: {result['default_password']}")
    print(f"   President Email: {args.president_email}")
    print(f"   President Password: {args.president_password}")
    print("\n💡 Save the QR token for load testing!")


if __name__ == "__main__":
    asyncio.run(main())
