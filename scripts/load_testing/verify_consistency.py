
import asyncio
import json
import sys
from pathlib import Path
from sqlmodel import select, func
from sqlmodel.ext.asyncio.session import AsyncSession

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from app.core.database import engine
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.enums import RegistrationStatus, WaitlistStatus

async def verify_activity(activity_id: int):
    print(f"\n🔍 Verifying Data Consistency for Activity {activity_id}...")
    
    async with AsyncSession(engine) as session:
        # 1. Fetch Activity Config
        activity = await session.get(Activity, activity_id)
        if not activity:
            print(f"❌ Activity {activity_id} not found in database.")
            return
        
        max_p = activity.max_participants
        print(f"Config: Max Participants = {max_p}")
        
        # 2. Count DB Registrations
        stmt = select(func.count(ActivityRegistration.id)).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED
        )
        reg_count = (await session.exec(stmt)).one()
        
        # 3. Count DB Waitlist
        stmt = select(func.count(RegistrationWaitlist.id)).where(
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.status == WaitlistStatus.WAITING
        )
        wl_count = (await session.exec(stmt)).one()
        
        print(f"DB Status:")
        print(f"  - Registered: {reg_count}")
        print(f"  - Waitlisted: {wl_count}")
        print(f"  - Total:      {reg_count + wl_count}")
        
        # 4. Consistency Checks
        errors = []
        if max_p is not None and reg_count > max_p:
            errors.append(f"OVERBOOKED: {reg_count} registrations for {max_p} spots!")
        
        if max_p is not None and reg_count < max_p and wl_count > 0:
            errors.append(f"INEFFICIENT: {reg_count} registrations, but {wl_count} people still on waitlist!")
            
        # 5. Duplicate Checks
        stmt = select(ActivityRegistration.student_id).where(ActivityRegistration.activity_id == activity_id)
        reg_students = (await session.exec(stmt)).all()
        if len(reg_students) != len(set(reg_students)):
            errors.append(f"DUPLICATES: Found duplicate students in ActivityRegistration table.")
            
        stmt = select(RegistrationWaitlist.student_id).where(RegistrationWaitlist.activity_id == activity_id)
        wl_students = (await session.exec(stmt)).all()
        if len(wl_students) != len(set(wl_students)):
            errors.append(f"DUPLICATES: Found duplicate students in RegistrationWaitlist table.")
            
        # Intersection check
        overlap = set(reg_students).intersection(set(wl_students))
        if overlap:
            errors.append(f"OVERLAP: {len(overlap)} students are both Registered and Waitlisted!")

        # 6. Load results from run_burst.py if available
        result_file = Path(f"scripts/load_testing/last_results_{activity_id}.json")
        if result_file.exists():
            print("\nComparing with API Response logs...")
            with open(result_file, "r") as f:
                logs = json.load(f)
            
            api_registered = sum(1 for r in logs if r.get("registration_status") == "REGISTERED")
            api_waitlisted = sum(1 for r in logs if r.get("registration_status") == "WAITLIST")
            
            print(f"API Logs:")
            print(f"  - Registered: {api_registered}")
            print(f"  - Waitlisted: {api_waitlisted}")
            
            if api_registered != reg_count:
                print(f"⚠️  DIVERGENCE: API told {api_registered} they were registered, but DB shows {reg_count}.")
                print(f"   (This is expected if some requests are still being processed by the worker)")
            else:
                print(f"✅ PERFECT SYNC: API responses and DB counts match.")

        if not errors:
            print("\n✅ DATA INTEGRITY VERIFIED: No inconsistencies found.")
        else:
            print("\n❌ DATA INTEGRITY ISSUES FOUND:")
            for err in errors:
                print(f"  - {err}")

async def main():
    if len(sys.argv) < 2:
        print("Usage: python scripts/load_testing/verify_consistency.py <activity_id>")
        return
    
    try:
        activity_id = int(sys.argv[1])
        await verify_activity(activity_id)
    except ValueError:
        print("Invalid Activity ID.")

if __name__ == "__main__":
    asyncio.run(main())
