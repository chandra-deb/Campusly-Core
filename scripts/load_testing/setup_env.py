
import asyncio
import sys
import uuid
import httpx
from pathlib import Path
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from app.core.database import engine
from app.models.user import User
from app.models.student import Student
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.enums import UserType, OrgRole
from app.core.security import hash_password

# Config
ADMIN_EMAIL = "loadtest_admin@example.com"
ADMIN_PASS = "admin123"
PRES_EMAIL = "loadtest_pres@example.com"
PRES_PASS = "pres123"
ORG_NAME = "LoadTest Organization"

API_URL = "http://localhost:8000/api"

async def setup():
    async with AsyncSession(engine) as session:
        # 1. Ensure Admin Exists
        stmt = select(User).where(User.email == ADMIN_EMAIL)
        admin_user = (await session.exec(stmt)).first()
        
        if not admin_user:
            print(f"Creating Admin: {ADMIN_EMAIL}")
            admin_user = User(
                id=str(uuid.uuid4()),
                email=ADMIN_EMAIL,
                password_hash=hash_password(ADMIN_PASS),
                name="LoadTest Admin",
                user_type=UserType.ADMIN
            )
            session.add(admin_user)
        else:
            print(f"Admin exists: {ADMIN_EMAIL}")

        # 2. Ensure Organization Exists
        stmt = select(Organization).where(Organization.name == ORG_NAME)
        org = (await session.exec(stmt)).first()
        
        if not org:
            print(f"Creating Org: {ORG_NAME}")
            org = Organization(
                name=ORG_NAME,
                description="Org for load testing",
                created_by=admin_user.id
            )
            session.add(org)
            await session.commit()
            await session.refresh(org)
        else:
            print(f"Org exists: {ORG_NAME} (ID {org.id})")

        # 3. Ensure President User Exists
        stmt = select(User).where(User.email == PRES_EMAIL)
        pres_user = (await session.exec(stmt)).first()
        
        if not pres_user:
            print(f"Creating President User: {PRES_EMAIL}")
            pres_user = User(
                id=str(uuid.uuid4()),
                email=PRES_EMAIL,
                password_hash=hash_password(PRES_PASS),
                name="LoadTest President",
                user_type=UserType.STUDENT
            )
            session.add(pres_user)
            
            # Create Student Profile
            pres_student = Student(
                user_id=pres_user.id,
                student_id="LT-PRES-001",
                department="Load Testing",
                year=4
            )
            session.add(pres_student)
            await session.commit()
            await session.refresh(pres_user)
            await session.refresh(pres_student)
        else:
            # Check student profile - Query directly to avoid Async Lazy Load issues
            stmt = select(Student).where(Student.user_id == pres_user.id)
            pres_student = (await session.exec(stmt)).first()
            
            if not pres_student:
                print(f"Re-creating Student Profile for {PRES_EMAIL}")
                pres_student = Student(
                    user_id=pres_user.id,
                    student_id="LT-PRES-001",
                    department="Load Testing",
                    year=4
                )
                session.add(pres_student)
                await session.commit()
                await session.refresh(pres_student)
            
            print(f"President exists: {PRES_EMAIL}")

        # 4. Assign President Role (if not already)
        stmt = select(OrganizationRole).where(
            OrganizationRole.student_id == pres_student.id,
            OrganizationRole.org_id == org.id,
            OrganizationRole.role == OrgRole.PRESIDENT
        )
        role = (await session.exec(stmt)).first()
        
        if not role:
            print(f"Assigning President Role to {PRES_EMAIL} for {ORG_NAME}")
            role = OrganizationRole(
                student_id=pres_student.id,
                org_id=org.id,
                role=OrgRole.PRESIDENT,
                assigned_by=admin_user.id
            )
            session.add(role)
            await session.commit()
        else:
            print(f"Role already assigned.")

        # Capture IDs before closing session to avoid MissingGreenlet on lazy load
        org_id_val = org.id
        pres_email_val = PRES_EMAIL
        pres_pass_val = PRES_PASS

        # 5. Get Token for President
        print("Logging in as President...")
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{API_URL}/auth/login",
                json={"email": pres_email_val, "password": pres_pass_val}
            )
            if resp.status_code == 200:
                token = resp.json()["access_token"]
                print("✅ Setup Complete & Logged In")
                
                # Output JSON to stdout for other scripts to parse
                output = {
                    "token": token,
                    "org_id": org_id_val,
                    "email": pres_email_val,
                    "password": pres_pass_val
                }
                # Print a delimiter we can grep for
                print("---SETUP_OUTPUT---")
                import json
                print(json.dumps(output))
            else:
                print(f"❌ Failed to login newly created president: {resp.text}")
                sys.exit(1)

if __name__ == "__main__":
    asyncio.run(setup())
