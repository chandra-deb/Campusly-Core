#!/usr/bin/env python3
"""
API Integration Test: Enhanced Registration Status Response (V2)

Tests the new registration status response format with:
- user_state: Student's personal registration state
- activity_state: Activity's registration period state  
- actions: Explicit booleans (can_register, can_withdraw, etc.)
- deadlines: withdrawal_deadline for countdown timers

KEY BUG FIXES VERIFIED:
- Registered users see REGISTERED even after registration_close
- Registered users see REGISTERED + ACTIVITY_ENDED after activity ends
  (Frontend derives "Completed" from this combination)

Usage:
    python scripts/test_registration_status_v2.py
    python scripts/test_registration_status_v2.py --url http://localhost:8000/api
    
Prerequisites:
    - Server running at the specified URL
    - President account exists (default: tusar@g.com / tusar123)
    - Redis and worker running (for registration processing)
"""

import asyncio
import sys
import argparse
import random
import string
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Any
from dataclasses import dataclass

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))
os.chdir(project_root)

import httpx
from scripts.jwt_helper import JWTAuth

# For direct DB access (time-sensitive scenarios)
from sqlmodel import select
from app.core.database import async_session_maker
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.enums import RegistrationStatus

# =============================================================================
# CONFIGURATION
# =============================================================================

DEFAULT_API_URL = "http://localhost:8000/api"
DEFAULT_PRESIDENT_EMAIL = "tusar@g.com"
DEFAULT_PRESIDENT_PASSWORD = "tusar123"
DEFAULT_ORG_ID = 1

# How long to wait for worker to process registration
WORKER_WAIT_SECONDS = 2

# =============================================================================
# COLORS & OUTPUT HELPERS
# =============================================================================

class Colors:
    HEADER = '\033[95m'
    BLUE = '\033[94m'
    CYAN = '\033[96m'
    GREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    ENDC = '\033[0m'
    BOLD = '\033[1m'

def print_header(msg: str):
    print(f"\n{Colors.HEADER}{Colors.BOLD}{'='*60}{Colors.ENDC}")
    print(f"{Colors.HEADER}{Colors.BOLD}  {msg}{Colors.ENDC}")
    print(f"{Colors.HEADER}{Colors.BOLD}{'='*60}{Colors.ENDC}")

def print_scenario(num: int, name: str):
    print(f"\n{Colors.CYAN}{Colors.BOLD}[Scenario {num}] {name}{Colors.ENDC}")

def print_step(msg: str):
    print(f"  {Colors.BLUE}➜ {msg}{Colors.ENDC}")

def print_success(msg: str):
    print(f"  {Colors.GREEN}✓ {msg}{Colors.ENDC}")

def print_fail(msg: str):
    print(f"  {Colors.FAIL}✗ {msg}{Colors.ENDC}")

def print_info(msg: str):
    print(f"    {msg}")

def print_warning(msg: str):
    print(f"  {Colors.WARNING}⚠ {msg}{Colors.ENDC}")

# =============================================================================
# TEST RESULT TRACKING
# =============================================================================

@dataclass
class TestResult:
    scenario: str
    passed: bool
    message: str
    details: Optional[dict] = None

class TestResults:
    def __init__(self):
        self.results: list[TestResult] = []
    
    def add(self, scenario: str, passed: bool, message: str, details: dict = None):
        self.results.append(TestResult(scenario, passed, message, details))
        if passed:
            print_success(message)
        else:
            print_fail(message)
            if details:
                print_info(f"Details: {details}")
    
    def summary(self):
        passed = sum(1 for r in self.results if r.passed)
        failed = sum(1 for r in self.results if not r.passed)
        total = len(self.results)
        
        print_header("TEST SUMMARY")
        print(f"\n  Total Tests: {total}")
        print(f"  {Colors.GREEN}Passed: {passed}{Colors.ENDC}")
        print(f"  {Colors.FAIL}Failed: {failed}{Colors.ENDC}")
        
        if failed > 0:
            print(f"\n  {Colors.FAIL}Failed Tests:{Colors.ENDC}")
            for r in self.results:
                if not r.passed:
                    print(f"    - {r.scenario}: {r.message}")
        
        print()
        return failed == 0

# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def generate_random_string(length: int = 6) -> str:
    return ''.join(random.choices(string.ascii_lowercase, k=length))

async def register_temp_student(base_url: str) -> dict:
    """Register a temporary student and return auth + data."""
    suffix = generate_random_string()
    student_data = {
        "email": f"test.v2.{suffix}@test.edu",
        "password": "testpass123",
        "name": f"Test V2 {suffix.upper()}",
        "student_id": f"TV2{random.randint(10000, 99999)}",
        "department": "Testing",
        "year": 1,
        "phone": f"555{random.randint(1000000, 9999999)}"
    }
    
    async with httpx.AsyncClient() as client:
        response = await client.post(f"{base_url}/auth/register", json=student_data)
        if response.status_code != 201:
            raise Exception(f"Failed to register student: {response.text}")
    
    auth = JWTAuth(base_url)
    await auth.login(student_data["email"], student_data["password"])
    
    # Get student profile to get the student ID
    me_response = await auth.authenticated_request("GET", "/students/me")
    student_profile = me_response.json()
    
    return {
        "data": student_data,
        "auth": auth,
        "student_id": student_profile.get("id"),
        "email": student_data["email"]
    }

async def create_activity(
    president_auth: JWTAuth,
    org_id: int,
    title_suffix: str,
    max_participants: int = 100,
    has_waitlist: bool = True,
    waitlist_max: int = 50,
    registration_close_hours: float = 24,  # Hours from now
    start_hours: float = 48,  # Hours from now
    end_hours: float = 50,  # Hours from now
    publish: bool = True
) -> int:
    """Create an activity with configurable timing."""
    now = datetime.now(timezone.utc)
    
    activity_data = {
        "org_id": org_id,
        "title": f"RegStatus V2 Test - {title_suffix} - {generate_random_string()}",
        "description": "Integration test for registration status V2",
        "location": "Test Lab",
        "category": "Test",
        "type": "WORKSHOP",
        "max_participants": max_participants,
        "has_waitlist": has_waitlist,
        "waitlist_max": waitlist_max,
        "registration_open": (now - timedelta(hours=1)).isoformat(),
        "registration_close": (now + timedelta(hours=registration_close_hours)).isoformat(),
        "start_date": (now + timedelta(hours=start_hours)).isoformat(),
        "end_date": (now + timedelta(hours=end_hours)).isoformat()
    }
    
    # Create activity
    response = await president_auth.authenticated_request("POST", "/activities", json=activity_data)
    if response.status_code != 201:
        raise Exception(f"Failed to create activity: {response.text}")
    
    activity = response.json()
    activity_id = activity["id"]
    
    # Add session (required for publishing)
    session_data = {
        "session_date": (now + timedelta(hours=start_hours)).strftime("%Y-%m-%d"),
        "start_time": (now + timedelta(hours=start_hours)).isoformat(),
        "end_time": (now + timedelta(hours=end_hours)).isoformat()
    }
    await president_auth.authenticated_request("POST", f"/activities/{activity_id}/sessions", json=session_data)
    
    # Publish if requested
    if publish:
        response = await president_auth.authenticated_request("PATCH", f"/activities/{activity_id}/publish")
        if response.status_code != 200:
            raise Exception(f"Failed to publish activity: {response.text}")
    
    return activity_id

async def get_registration_status(student_auth: JWTAuth, activity_id: int) -> dict:
    """Get the registration status response."""
    response = await student_auth.authenticated_request("GET", f"/activities/{activity_id}/for-student")
    if response.status_code != 200:
        raise Exception(f"Failed to get status: {response.status_code} - {response.text}")
    return response.json()["registration_status"]

async def register_student(student_auth: JWTAuth, activity_id: int) -> bool:
    """Register a student for an activity."""
    response = await student_auth.authenticated_request("POST", f"/activities/{activity_id}/register")
    return response.status_code == 202

async def withdraw_student(student_auth: JWTAuth, activity_id: int) -> bool:
    """Withdraw a student from an activity."""
    response = await student_auth.authenticated_request("POST", f"/activities/{activity_id}/withdraw")
    return response.status_code == 200

# =============================================================================
# DATABASE HELPERS (for time-sensitive scenarios)
# =============================================================================

async def backdate_registration_close(activity_id: int, hours_ago: float = 1):
    """Set registration_close to a past time."""
    async with async_session_maker() as session:
        activity = await session.get(Activity, activity_id)
        if activity:
            activity.registration_close = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
            session.add(activity)
            await session.commit()
            print_step(f"Backdated registration_close for activity {activity_id}")

async def backdate_activity_end(activity_id: int, hours_ago: float = 1):
    """Set end_date to a past time (activity has ended)."""
    async with async_session_maker() as session:
        activity = await session.get(Activity, activity_id)
        if activity:
            now = datetime.now(timezone.utc)
            activity.start_date = now - timedelta(hours=hours_ago + 2)
            activity.end_date = now - timedelta(hours=hours_ago)
            activity.registration_close = now - timedelta(hours=hours_ago + 5)
            session.add(activity)
            await session.commit()
            print_step(f"Backdated end_date for activity {activity_id} (activity ended)")

async def set_activity_start_soon(activity_id: int, minutes_from_now: float = 30):
    """Set start_date to soon (within lockdown period)."""
    async with async_session_maker() as session:
        activity = await session.get(Activity, activity_id)
        if activity:
            now = datetime.now(timezone.utc)
            activity.start_date = now + timedelta(minutes=minutes_from_now)
            activity.end_date = now + timedelta(minutes=minutes_from_now + 120)
            session.add(activity)
            await session.commit()
            print_step(f"Set activity {activity_id} to start in {minutes_from_now} minutes (within lockdown)")

# =============================================================================
# VALIDATION FUNCTIONS
# =============================================================================

def validate_response_structure(status: dict, results: TestResults, scenario: str) -> bool:
    """Validate the response has all required fields."""
    required_fields = ["user_state", "activity_state", "actions", "deadlines", "waitlist_position", "is_pending"]
    action_fields = ["can_register", "can_join_waitlist", "can_withdraw", "can_leave_waitlist"]
    
    # Check top-level fields
    for field in required_fields:
        if field not in status:
            results.add(scenario, False, f"Missing field: {field}", {"status": status})
            return False
    
    # Check actions object
    for field in action_fields:
        if field not in status["actions"]:
            results.add(scenario, False, f"Missing action field: {field}", {"actions": status["actions"]})
            return False
    
    # Check deadlines object
    if "withdrawal_deadline" not in status["deadlines"]:
        results.add(scenario, False, "Missing deadlines.withdrawal_deadline", {"deadlines": status["deadlines"]})
        return False
    
    return True

def validate_status(
    status: dict,
    results: TestResults,
    scenario: str,
    expected_user_state: str,
    expected_activity_state: str,
    expected_actions: dict,
    expect_deadline: bool = False,
    expect_waitlist_position: bool = False
) -> bool:
    """Validate all aspects of the registration status response."""
    
    # First validate structure
    if not validate_response_structure(status, results, scenario):
        return False
    
    all_passed = True
    
    # Check user_state
    if status["user_state"] != expected_user_state:
        results.add(scenario, False, 
            f"user_state: expected '{expected_user_state}', got '{status['user_state']}'")
        all_passed = False
    else:
        results.add(scenario, True, f"user_state = {expected_user_state}")
    
    # Check activity_state
    if status["activity_state"] != expected_activity_state:
        results.add(scenario, False,
            f"activity_state: expected '{expected_activity_state}', got '{status['activity_state']}'")
        all_passed = False
    else:
        results.add(scenario, True, f"activity_state = {expected_activity_state}")
    
    # Check actions
    for action, expected_value in expected_actions.items():
        actual_value = status["actions"].get(action)
        if actual_value != expected_value:
            results.add(scenario, False,
                f"actions.{action}: expected {expected_value}, got {actual_value}")
            all_passed = False
        else:
            results.add(scenario, True, f"actions.{action} = {expected_value}")
    
    # Check deadline presence
    has_deadline = status["deadlines"]["withdrawal_deadline"] is not None
    if expect_deadline and not has_deadline:
        results.add(scenario, False, "Expected withdrawal_deadline to be set, but it's None")
        all_passed = False
    elif not expect_deadline and has_deadline:
        results.add(scenario, False, f"Expected no deadline, but got {status['deadlines']['withdrawal_deadline']}")
        all_passed = False
    else:
        results.add(scenario, True, f"withdrawal_deadline presence = {expect_deadline}")
    
    # Check waitlist_position
    has_position = status["waitlist_position"] is not None
    if expect_waitlist_position and not has_position:
        results.add(scenario, False, "Expected waitlist_position to be set")
        all_passed = False
    elif not expect_waitlist_position and has_position:
        results.add(scenario, False, f"Expected no waitlist_position, but got {status['waitlist_position']}")
        all_passed = False
    else:
        if expect_waitlist_position:
            results.add(scenario, True, f"waitlist_position = {status['waitlist_position']}")
        else:
            results.add(scenario, True, "waitlist_position correctly None")
    
    return all_passed

# =============================================================================
# TEST SCENARIOS
# =============================================================================

async def test_scenario_1_not_registered_can_register(
    president_auth: JWTAuth,
    student: dict,
    org_id: int,
    results: TestResults
):
    """Scenario 1: Not registered, registration open, can register."""
    print_scenario(1, "Not Registered - Can Register")
    
    print_step("Creating activity with open registration...")
    activity_id = await create_activity(president_auth, org_id, "CanRegister")
    
    print_step("Checking student status...")
    status = await get_registration_status(student["auth"], activity_id)
    
    validate_status(
        status, results, "Scenario 1",
        expected_user_state="NOT_REGISTERED",
        expected_activity_state="REGISTRATION_OPEN",
        expected_actions={
            "can_register": True,
            "can_join_waitlist": False,
            "can_withdraw": False,
            "can_leave_waitlist": False
        },
        expect_deadline=False,
        expect_waitlist_position=False
    )

async def test_scenario_2_capacity_full_can_join_waitlist(
    president_auth: JWTAuth,
    student: dict,
    filler_student: dict,
    org_id: int,
    results: TestResults
):
    """Scenario 2: Activity full, waitlist available, can join waitlist."""
    print_scenario(2, "Capacity Full - Can Join Waitlist")
    
    print_step("Creating activity with 1 spot, waitlist enabled...")
    activity_id = await create_activity(
        president_auth, org_id, "CapacityFull",
        max_participants=1, has_waitlist=True, waitlist_max=10
    )
    
    print_step("Filler student registering to fill the spot...")
    await register_student(filler_student["auth"], activity_id)
    await asyncio.sleep(WORKER_WAIT_SECONDS)
    
    print_step("Checking test student status...")
    status = await get_registration_status(student["auth"], activity_id)
    
    validate_status(
        status, results, "Scenario 2",
        expected_user_state="NOT_REGISTERED",
        expected_activity_state="CAPACITY_FULL",
        expected_actions={
            "can_register": False,
            "can_join_waitlist": True,
            "can_withdraw": False,
            "can_leave_waitlist": False
        },
        expect_deadline=False,
        expect_waitlist_position=False
    )

async def test_scenario_3_everything_full(
    president_auth: JWTAuth,
    student: dict,
    filler_student: dict,
    filler_student_2: dict,
    org_id: int,
    results: TestResults
):
    """Scenario 3: Activity full, waitlist full, no actions available."""
    print_scenario(3, "Everything Full - No Actions")
    
    print_step("Creating activity with 1 spot, 1 waitlist spot...")
    activity_id = await create_activity(
        president_auth, org_id, "AllFull",
        max_participants=1, has_waitlist=True, waitlist_max=1
    )
    
    print_step("Filler 1 registering (takes the spot)...")
    await register_student(filler_student["auth"], activity_id)
    await asyncio.sleep(WORKER_WAIT_SECONDS)
    
    print_step("Filler 2 registering (takes waitlist spot)...")
    await register_student(filler_student_2["auth"], activity_id)
    await asyncio.sleep(WORKER_WAIT_SECONDS)
    
    print_step("Checking test student status...")
    status = await get_registration_status(student["auth"], activity_id)
    
    validate_status(
        status, results, "Scenario 3",
        expected_user_state="NOT_REGISTERED",
        expected_activity_state="WAITLIST_FULL",
        expected_actions={
            "can_register": False,
            "can_join_waitlist": False,
            "can_withdraw": False,
            "can_leave_waitlist": False
        },
        expect_deadline=False,
        expect_waitlist_position=False
    )

async def test_scenario_4_registered_can_withdraw(
    president_auth: JWTAuth,
    student: dict,
    org_id: int,
    results: TestResults
):
    """Scenario 4: Registered, before lockdown, can withdraw."""
    print_scenario(4, "Registered - Can Withdraw")
    
    print_step("Creating activity...")
    activity_id = await create_activity(president_auth, org_id, "CanWithdraw")
    
    print_step("Registering student...")
    await register_student(student["auth"], activity_id)
    await asyncio.sleep(WORKER_WAIT_SECONDS)
    
    print_step("Checking student status...")
    status = await get_registration_status(student["auth"], activity_id)
    
    validate_status(
        status, results, "Scenario 4",
        expected_user_state="REGISTERED",
        expected_activity_state="REGISTRATION_OPEN",
        expected_actions={
            "can_register": False,
            "can_join_waitlist": False,
            "can_withdraw": True,
            "can_leave_waitlist": False
        },
        expect_deadline=True,  # Should have withdrawal deadline
        expect_waitlist_position=False
    )

async def test_scenario_5_registered_registration_closed(
    president_auth: JWTAuth,
    student: dict,
    org_id: int,
    results: TestResults
):
    """
    Scenario 5: ⭐ KEY BUG FIX TEST ⭐
    Registered user should see user_state=REGISTERED even after registration_close.
    This was the main bug - old code would show REGISTRATION_CLOSED instead.
    """
    print_scenario(5, "⭐ KEY FIX: Registered After Registration Closed")
    
    print_step("Creating activity with future dates...")
    activity_id = await create_activity(president_auth, org_id, "RegClosed")
    
    print_step("Registering student (while registration is open)...")
    await register_student(student["auth"], activity_id)
    await asyncio.sleep(WORKER_WAIT_SECONDS)
    
    print_step("Backdating registration_close to simulate closed registration...")
    await backdate_registration_close(activity_id, hours_ago=1)
    
    print_step("Checking student status (THIS IS THE KEY TEST)...")
    status = await get_registration_status(student["auth"], activity_id)
    
    print_info(f"Full response: {status}")
    
    validate_status(
        status, results, "Scenario 5 (KEY FIX)",
        expected_user_state="REGISTERED",  # NOT 'REGISTRATION_CLOSED'!
        expected_activity_state="REGISTRATION_CLOSED",
        expected_actions={
            "can_register": False,
            "can_join_waitlist": False,
            "can_withdraw": True,  # Should still be able to withdraw if before lockdown
            "can_leave_waitlist": False
        },
        expect_deadline=True,
        expect_waitlist_position=False
    )

async def test_scenario_6_registered_activity_ended(
    president_auth: JWTAuth,
    student: dict,
    org_id: int,
    results: TestResults
):
    """
    Scenario 6: ⭐ KEY BUG FIX TEST ⭐
    Registered user should see user_state=REGISTERED + activity_state=ACTIVITY_ENDED
    after the activity ends. Frontend derives "Completed" from this combination.
    
    Old bug: Would show user_state=ACTIVITY_ENDED (which doesn't exist) or lose
    the registration state entirely.
    """
    print_scenario(6, "⭐ KEY FIX: Registered After Activity Ended ('Completed')")
    
    print_step("Creating activity with future dates...")
    activity_id = await create_activity(president_auth, org_id, "ActivityEnded")
    
    print_step("Registering student...")
    await register_student(student["auth"], activity_id)
    await asyncio.sleep(WORKER_WAIT_SECONDS)
    
    print_step("Backdating activity end_date to simulate ended activity...")
    await backdate_activity_end(activity_id, hours_ago=1)
    
    print_step("Checking student status (THIS IS THE 'COMPLETED' SCENARIO)...")
    status = await get_registration_status(student["auth"], activity_id)
    
    print_info(f"Full response: {status}")
    print_info("Frontend should derive 'Completed' from: user_state=REGISTERED && activity_state=ACTIVITY_ENDED")
    
    validate_status(
        status, results, "Scenario 6 (KEY FIX - Completed)",
        expected_user_state="REGISTERED",  # NOT anything else!
        expected_activity_state="ACTIVITY_ENDED",
        expected_actions={
            "can_register": False,
            "can_join_waitlist": False,
            "can_withdraw": False,  # Can't withdraw after activity ended
            "can_leave_waitlist": False
        },
        expect_deadline=True,  # Still shows deadline for reference
        expect_waitlist_position=False
    )

async def test_scenario_7_waitlisted(
    president_auth: JWTAuth,
    student: dict,
    filler_student: dict,
    org_id: int,
    results: TestResults
):
    """Scenario 7: Waitlisted user with position."""
    print_scenario(7, "Waitlisted - Can Leave Waitlist")
    
    print_step("Creating activity with 1 spot...")
    activity_id = await create_activity(
        president_auth, org_id, "Waitlisted",
        max_participants=1, has_waitlist=True, waitlist_max=10
    )
    
    print_step("Filler registering (takes the spot)...")
    await register_student(filler_student["auth"], activity_id)
    await asyncio.sleep(WORKER_WAIT_SECONDS)
    
    print_step("Test student registering (goes to waitlist)...")
    await register_student(student["auth"], activity_id)
    await asyncio.sleep(WORKER_WAIT_SECONDS)
    
    print_step("Checking student status...")
    status = await get_registration_status(student["auth"], activity_id)
    
    validate_status(
        status, results, "Scenario 7",
        expected_user_state="WAITLISTED",
        expected_activity_state="CAPACITY_FULL",
        expected_actions={
            "can_register": False,
            "can_join_waitlist": False,
            "can_withdraw": False,
            "can_leave_waitlist": True
        },
        expect_deadline=True,  # Waitlisted users also get deadline
        expect_waitlist_position=True  # Should have position
    )

async def test_scenario_8_previously_withdrawn(
    president_auth: JWTAuth,
    student: dict,
    org_id: int,
    results: TestResults
):
    """Scenario 8: Previously withdrawn user cannot re-register."""
    print_scenario(8, "Previously Withdrawn - No Actions")
    
    print_step("Creating activity...")
    activity_id = await create_activity(president_auth, org_id, "Withdrawn")
    
    print_step("Registering student...")
    await register_student(student["auth"], activity_id)
    await asyncio.sleep(WORKER_WAIT_SECONDS)
    
    print_step("Withdrawing student...")
    await withdraw_student(student["auth"], activity_id)
    
    print_step("Checking student status...")
    status = await get_registration_status(student["auth"], activity_id)
    
    validate_status(
        status, results, "Scenario 8",
        expected_user_state="PREVIOUSLY_WITHDRAWN",
        expected_activity_state="REGISTRATION_OPEN",
        expected_actions={
            "can_register": False,  # Cannot re-register!
            "can_join_waitlist": False,
            "can_withdraw": False,
            "can_leave_waitlist": False
        },
        expect_deadline=False,
        expect_waitlist_position=False
    )

async def test_scenario_9_activity_not_published(
    president_auth: JWTAuth,
    student: dict,
    org_id: int,
    results: TestResults
):
    """Scenario 9: Unpublished activity shows NOT_AVAILABLE."""
    print_scenario(9, "Activity Not Published - Not Available")
    
    print_step("Creating UNPUBLISHED activity...")
    activity_id = await create_activity(president_auth, org_id, "Unpublished", publish=False)
    
    print_step("Checking student status...")
    status = await get_registration_status(student["auth"], activity_id)
    
    validate_status(
        status, results, "Scenario 9",
        expected_user_state="NOT_REGISTERED",
        expected_activity_state="NOT_AVAILABLE",
        expected_actions={
            "can_register": False,
            "can_join_waitlist": False,
            "can_withdraw": False,
            "can_leave_waitlist": False
        },
        expect_deadline=False,
        expect_waitlist_position=False
    )

async def test_scenario_10_registered_within_lockdown(
    president_auth: JWTAuth,
    student: dict,
    org_id: int,
    results: TestResults
):
    """Scenario 10: Registered but within lockdown period, cannot withdraw."""
    print_scenario(10, "Registered Within Lockdown - Cannot Withdraw")
    
    print_step("Creating activity...")
    activity_id = await create_activity(president_auth, org_id, "Lockdown")
    
    print_step("Registering student...")
    await register_student(student["auth"], activity_id)
    await asyncio.sleep(WORKER_WAIT_SECONDS)
    
    print_step("Setting activity to start in 30 minutes (within 1-hour lockdown)...")
    await set_activity_start_soon(activity_id, minutes_from_now=30)
    
    print_step("Checking student status...")
    status = await get_registration_status(student["auth"], activity_id)
    
    validate_status(
        status, results, "Scenario 10",
        expected_user_state="REGISTERED",
        expected_activity_state="REGISTRATION_CLOSED",  # Registration likely closed this close to start
        expected_actions={
            "can_register": False,
            "can_join_waitlist": False,
            "can_withdraw": False,  # Within lockdown!
            "can_leave_waitlist": False
        },
        expect_deadline=True,
        expect_waitlist_position=False
    )

# =============================================================================
# MAIN
# =============================================================================

async def run_all_tests(api_url: str, president_email: str, president_password: str, org_id: int):
    """Run all test scenarios."""
    results = TestResults()
    
    print_header("REGISTRATION STATUS V2 - API INTEGRATION TESTS")
    print(f"\n  API URL: {api_url}")
    print(f"  President: {president_email}")
    print(f"  Org ID: {org_id}")
    
    # ==========================================================================
    # SETUP
    # ==========================================================================
    print_header("SETUP")
    
    # Login as president
    print_step("Logging in as president...")
    president_auth = JWTAuth(api_url)
    try:
        await president_auth.login(president_email, president_password)
        print_success(f"President logged in: {president_email}")
    except Exception as e:
        print_fail(f"President login failed: {e}")
        return False
    
    # Create test students (we need multiple for some scenarios)
    print_step("Creating test students...")
    try:
        student_1 = await register_temp_student(api_url)
        student_2 = await register_temp_student(api_url)  # Filler
        student_3 = await register_temp_student(api_url)  # Filler 2
        print_success(f"Created 3 test students")
    except Exception as e:
        print_fail(f"Failed to create test students: {e}")
        return False
    
    # ==========================================================================
    # RUN SCENARIOS
    # ==========================================================================
    
    # Each scenario uses its own activity to ensure isolation
    # Student 1 is the main test subject
    # Student 2 and 3 are fillers for capacity tests
    
    try:
        # Scenario 1: Not registered, can register
        student = await register_temp_student(api_url)
        await test_scenario_1_not_registered_can_register(
            president_auth, student, org_id, results
        )
        
        # Scenario 2: Capacity full, can join waitlist
        student = await register_temp_student(api_url)
        await test_scenario_2_capacity_full_can_join_waitlist(
            president_auth, student, student_2, org_id, results
        )
        
        # Scenario 3: Everything full
        student = await register_temp_student(api_url)
        filler_a = await register_temp_student(api_url)
        filler_b = await register_temp_student(api_url)
        await test_scenario_3_everything_full(
            president_auth, student, filler_a, filler_b, org_id, results
        )
        
        # Scenario 4: Registered, can withdraw
        student = await register_temp_student(api_url)
        await test_scenario_4_registered_can_withdraw(
            president_auth, student, org_id, results
        )
        
        # Scenario 5: ⭐ KEY FIX - Registered after registration closed
        student = await register_temp_student(api_url)
        await test_scenario_5_registered_registration_closed(
            president_auth, student, org_id, results
        )
        
        # Scenario 6: ⭐ KEY FIX - Registered after activity ended ("Completed")
        student = await register_temp_student(api_url)
        await test_scenario_6_registered_activity_ended(
            president_auth, student, org_id, results
        )
        
        # Scenario 7: Waitlisted
        student = await register_temp_student(api_url)
        filler = await register_temp_student(api_url)
        await test_scenario_7_waitlisted(
            president_auth, student, filler, org_id, results
        )
        
        # Scenario 8: Previously withdrawn
        student = await register_temp_student(api_url)
        await test_scenario_8_previously_withdrawn(
            president_auth, student, org_id, results
        )
        
        # Scenario 9: Activity not published
        student = await register_temp_student(api_url)
        await test_scenario_9_activity_not_published(
            president_auth, student, org_id, results
        )
        
        # Scenario 10: Within lockdown, cannot withdraw
        student = await register_temp_student(api_url)
        await test_scenario_10_registered_within_lockdown(
            president_auth, student, org_id, results
        )
        
    except Exception as e:
        print_fail(f"Test execution error: {e}")
        import traceback
        traceback.print_exc()
    
    # ==========================================================================
    # SUMMARY
    # ==========================================================================
    return results.summary()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Test Enhanced Registration Status (V2) API",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    python scripts/test_registration_status_v2.py
    python scripts/test_registration_status_v2.py --url http://localhost:8000/api
    python scripts/test_registration_status_v2.py --pres-email admin@test.com --pres-pass secret
        """
    )
    parser.add_argument("--url", default=DEFAULT_API_URL, help="API Base URL")
    parser.add_argument("--pres-email", default=DEFAULT_PRESIDENT_EMAIL, help="President email")
    parser.add_argument("--pres-pass", default=DEFAULT_PRESIDENT_PASSWORD, help="President password")
    parser.add_argument("--org-id", type=int, default=DEFAULT_ORG_ID, help="Organization ID")
    
    args = parser.parse_args()
    
    success = asyncio.run(run_all_tests(
        args.url,
        args.pres_email,
        args.pres_pass,
        args.org_id
    ))
    
    sys.exit(0 if success else 1)
