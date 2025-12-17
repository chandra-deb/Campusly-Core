import asyncio
import argparse
import httpx
import sys
import os
import time

# Add project root to sys.path to fix ModuleNotFoundError
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(project_root)

# Change working directory to project root so SQLite path works correctly
os.chdir(project_root)

from sqlmodel import select
from app.core.database import async_session_maker
from app.models.student import Student
from app.models.user import User
from typing import Optional

async def get_all_student_emails():
    """Fetch all student emails from the database directly."""
    async with async_session_maker() as session:
        # Join Student with User to get email only
        statement = select(User.email).where(User.email != 'neymar@gmail.om').join(Student)
        result = await session.exec(statement)
        # result.all() may return list of 1-tuples when selecting single column; normalize to list[str]
        return [row[0] if isinstance(row, tuple) else row for row in result.all()]

async def authenticate_single_student(
    client: httpx.AsyncClient,
    api_url: str,
    email: str,
    password: str,
    index: int,
    total: int
) -> tuple[str, Optional[str]]:
    """
    Authenticate a single student and return their JWT access token.
    
    Note: This runs sequentially (one at a time) to avoid database write contention.
    
    Returns:
        Tuple of (email, access_token) or (email, None) on failure
    """
    try:
        if not password:
            print(f"[Auth {index}/{total}] ❌ No password provided for {email}; skipping.")
            return (email, None)

        # Login to get JWT token
        login_response = await client.post(
            f"{api_url}/auth/login",
            json={"email": email, "password": password}
        )

        if login_response.status_code != 200:
            print(f"[Auth {index}/{total}] ❌ Login failed: {email} - {login_response.status_code} {login_response.text}")
            return (email, None)

        tokens = login_response.json()
        # accept either 'access_token' or 'access' for flexibility
        access_token = tokens.get("access_token") or tokens.get("access")
        if not access_token:
            print(f"[Auth {index}/{total}] ❌ No access token returned for {email}")
            return (email, None)

        print(f"[Auth {index}/{total}] ✅ Authenticated: {email}")
        return (email, access_token)

    except Exception as e:
        print(f"[Auth {index}/{total}] ❌ Error authenticating {email}: {e}")
        return (email, None)

async def register_single_student(
    sem: asyncio.Semaphore,
    client: httpx.AsyncClient,
    api_url: str,
    activity_id: int,
    email: str,
    access_token: str,
    index: int,
    total: int
) -> bool:
    """
    Register a single student for an activity using a pre-authenticated JWT token.
    
    Args:
        sem: Semaphore for concurrency control
        client: HTTP client
        api_url: API base URL
        activity_id: Activity ID to register for
        email: Student email (for logging)
        access_token: Pre-authenticated JWT access token
        index: Current student index (for progress)
        total: Total number of students (for progress)
    
    Returns:
        True if registration succeeded or already registered, False otherwise
    """
    await sem.acquire()
    try:
        headers = {"Authorization": f"Bearer {access_token}"}

        # Register for activity
        response = await client.post(
            f"{api_url}/activities/{activity_id}/register",
            headers=headers
        )

        if response.status_code == 202:
            print(f"[Reg {index}/{total}] ✅ Registered: {email}")
            return True
        elif response.status_code == 400 and "already registered" in response.text.lower():
            print(f"[Reg {index}/{total}] ⚠️  Already Registered: {email}")
            return True
        elif response.status_code == 400 and "full" in response.text.lower():
            print(f"[Reg {index}/{total}] ⛔ Activity Full: {email}")
            return False
        else:
            print(f"[Reg {index}/{total}] ❌ Failed: {email} - {response.status_code} {response.text}")
            return False

    except Exception as e:
        print(f"[Reg {index}/{total}] ❌ Error: {email} - {e}")
        return False
    finally:
        sem.release()

async def register_students(api_url, activity_id, concurrency, default_password: Optional[str] = None):
    # 1. Get emails from DB
    print("Fetching student list from database...")
    try:
        emails = await get_all_student_emails()
    except Exception as e:
        print(f"❌ Failed to fetch students from DB: {e}")
        return

    if not emails:
        print("❌ No students found in database.")
        return

    # Validate password is provided
    if default_password is None:
        print("❌ No --default-password provided. Run scripts/reset_all_student_passwords.py to set a test password, or supply --default-password.")
        return

    print(f"Found {len(emails)} students. Starting two-phase registration...")
    print(f"  Phase 1: Sequential authentication (to avoid database locks)")
    print(f"  Phase 2: Concurrent registration (concurrency={concurrency})")
    
    overall_start_time = time.time()

    # Increase limits to allow high concurrency for registration phase
    limits = httpx.Limits(max_keepalive_connections=concurrency, max_connections=concurrency)
    
    async with httpx.AsyncClient(limits=limits, timeout=60.0) as client:
        # =====================================================================
        # PHASE 1: Sequential Authentication (one at a time)
        # =====================================================================
        print("\n" + "="*60)
        print("PHASE 1: Authenticating all students sequentially...")
        print("(Sequential to avoid database write contention)")
        print("="*60)
        
        auth_start_time = time.time()
        auth_results = []
        
        # Login sequentially (one by one) to avoid database lock issues
        # This prevents "database is locked" errors with SQLite and reduces
        # connection pool contention with PostgreSQL
        for i, email in enumerate(emails):
            result = await authenticate_single_student(
                client, api_url, email, default_password, i+1, len(emails)
            )
            auth_results.append(result)
        
        # Build tokens_map from results
        tokens_map: dict[str, str] = {}
        auth_success_count = 0
        auth_fail_count = 0
        
        for email, access_token in auth_results:
            if access_token:
                tokens_map[email] = access_token
                auth_success_count += 1
            else:
                auth_fail_count += 1
        
        auth_end_time = time.time()
        auth_duration = auth_end_time - auth_start_time
        
        print(f"\nPhase 1 Summary:")
        print(f"  Total Students: {len(emails)}")
        print(f"  Successfully Authenticated: {auth_success_count}")
        print(f"  Authentication Failed: {auth_fail_count}")
        print(f"  Time Taken: {auth_duration:.2f} seconds")
        if auth_duration > 0:
            print(f"  Authentications per second: {len(emails)/auth_duration:.2f}")
        
        if auth_success_count == 0:
            print("\n❌ No students successfully authenticated. Cannot proceed with registration.")
            return
        
        # =====================================================================
        # PHASE 2: Concurrent Registration
        # =====================================================================
        print("\n" + "="*60)
        print(f"PHASE 2: Registering {auth_success_count} authenticated students concurrently...")
        print(f"(Concurrency: {concurrency})")
        print("="*60)
        
        reg_start_time = time.time()
        reg_tasks = []
        
        # Use semaphore for concurrency control during registration
        sem = asyncio.Semaphore(concurrency)
        
        # Only create registration tasks for students who successfully authenticated
        authenticated_emails = list(tokens_map.keys())
        for i, email in enumerate(authenticated_emails):
            task = register_single_student(
                sem, client, api_url, activity_id, email, tokens_map[email], i+1, len(authenticated_emails)
            )
            reg_tasks.append(task)
        
        # Run all registration tasks concurrently
        reg_results = await asyncio.gather(*reg_tasks)
        
        reg_success_count = reg_results.count(True)
        reg_fail_count = reg_results.count(False)
        
        reg_end_time = time.time()
        reg_duration = reg_end_time - reg_start_time
        
        print(f"\nPhase 2 Summary:")
        print(f"  Students Attempted: {len(authenticated_emails)}")
        print(f"  Successfully Registered/Already Registered: {reg_success_count}")
        print(f"  Registration Failed: {reg_fail_count}")
        print(f"  Time Taken: {reg_duration:.2f} seconds")
        if reg_duration > 0:
            print(f"  Registrations per second: {len(authenticated_emails)/reg_duration:.2f}")
        
        # =====================================================================
        # FINAL SUMMARY
        # =====================================================================
        overall_end_time = time.time()
        overall_duration = overall_end_time - overall_start_time
        
        print("\n" + "="*60)
        print("FINAL SUMMARY")
        print("="*60)
        print(f"Total Students: {len(emails)}")
        print(f"  - Successfully Authenticated: {auth_success_count}")
        print(f"  - Authentication Failed: {auth_fail_count}")
        print(f"  - Successfully Registered: {reg_success_count}")
        print(f"  - Registration Failed: {reg_fail_count}")
        print(f"  - Skipped (auth failed): {auth_fail_count}")
        print(f"\nTotal Time: {overall_duration:.2f} seconds")
        print(f"  - Phase 1 (Auth): {auth_duration:.2f} seconds")
        print(f"  - Phase 2 (Registration): {reg_duration:.2f} seconds")
        if overall_duration > 0:
            print(f"Overall Operations per second: {len(emails)/overall_duration:.2f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Register all students for an activity via API concurrently")
    parser.add_argument("--url", default="http://localhost:8000/api", help="API Base URL")
    parser.add_argument("--activity-id", type=int, required=True, help="Activity ID to register for")
    parser.add_argument("--concurrency", type=int, default=200, help="Number of concurrent requests (default: 200)")
    parser.add_argument("--default-password", type=str, default=None, help="Use this plain password for all students (for test reset)")
    
    args = parser.parse_args()
    
    # Run the async function
    asyncio.run(register_students(args.url, args.activity_id, args.concurrency, args.default_password))
