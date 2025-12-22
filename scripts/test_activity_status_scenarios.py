#!/usr/bin/env python3
"""
Integration Test: Activity Student Status Scenarios

Tests all possible states returned by the `GET /{activity_id}/for-student` endpoint.
Covers: NOT_REGISTERED, PENDING, REGISTERED, WITHDRAWN, CAPACITY_FULL,
        WAITLISTED, WAITLIST_FULL, REGISTRATION_CLOSED, ACTIVITY_ENDED, NOT_AVAILABLE.

Usage:
    python scripts/test_activity_status_scenarios.py
"""

import asyncio
import sys
import argparse
import random
import string
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Dict, Any

# Add project root to path to allow imports
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from scripts.jwt_helper import JWTAuth

# =============================================================================
# CONFIGURATION & CONSTANTS
# =============================================================================

DEFAULT_API_URL = "http://localhost:8000/api"
DEFAULT_PRESIDENT_EMAIL = "tusar@g.com"
DEFAULT_PRESIDENT_PASS = "tusar123"
DEFAULT_ORG_ID = 1

# Colors for output
class Colors:
    HEADER = '\033[95m'
    BLUE = '\033[94m'
    GREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    ENDC = '\033[0m'
    BOLD = '\033[1m'

def print_header(msg):
    print(f"\n{Colors.HEADER}{Colors.BOLD}=== {msg} ==={Colors.ENDC}")

def print_step(msg):
    print(f"{Colors.BLUE}➜ {msg}{Colors.ENDC}")

def print_success(msg):
    print(f"{Colors.GREEN}✓ {msg}{Colors.ENDC}")

def print_fail(msg):
    print(f"{Colors.FAIL}✗ {msg}{Colors.ENDC}")

def print_info(msg):
    print(f"  {msg}")

# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def generate_random_string(length=6):
    return ''.join(random.choices(string.ascii_lowercase, k=length))

import httpx

# ... (imports remain)

async def register_temp_student(base_url: str) -> dict:
    """Register a temporary student for testing."""
    suffix = generate_random_string()
    student_data = {
        "email": f"test.student.{suffix}@uni.edu",
        "password": "password123",
        "name": f"Test Student {suffix}",
        "student_id": f"TS{random.randint(10000, 99999)}",
        "department": "Testing",
        "year": 1,
        "phone": "5550000000"
    }
    
    # Use raw client for registration (no auth required)
    # Ensure base_url does not end with slash for clean concatenation if needed, 
    # but our paths start with /.
    async with httpx.AsyncClient() as client:
        response = await client.post(f"{base_url}/auth/register", json=student_data)
        if response.status_code != 201:
            raise Exception(f"Failed to register temp student: {response.text}")
    
    # Initialize JWTAuth for subsequent authenticated requests
    auth = JWTAuth(base_url)
    
    # Login to get tokens
    await auth.login(student_data["email"], student_data["password"])
    return {"data": student_data, "auth": auth}

async def create_activity_config(
    president_auth: JWTAuth, 
    org_id: int, 
    title_suffix: str,
    **kwargs
) -> int:
    """Create and configure an activity (create, add session, publish)."""
    
    # Defaults
    now = datetime.now(timezone.utc)
    defaults = {
        "org_id": org_id,
        "title": f"Status Test {title_suffix} {generate_random_string()}",
        "description": "Integration test activity",
        "location": "Test Lab",
        "category": "Test",
        "type": "WORKSHOP",
        "max_participants": 100,
        "has_waitlist": True,
        "registration_open": (now - timedelta(hours=1)).isoformat(),
        "registration_close": (now + timedelta(days=1)).isoformat(),
        "start_date": (now + timedelta(days=2)).isoformat(),
        "end_date": (now + timedelta(days=2, hours=2)).isoformat()
    }
    defaults.update(kwargs)
    
    # 1. Create
    response = await president_auth.authenticated_request("POST", "/activities", json=defaults)
    if response.status_code != 201:
        raise Exception(f"Failed to create activity: {response.text}")
    activity = response.json()
    activity_id = activity["id"]
    
    # 2. Add Session (Required for publishing)
    session_payload = {
        "session_date": defaults["start_date"].split("T")[0],
        "start_time": defaults["start_date"],
        "end_time": defaults["end_date"]
    }
    await president_auth.authenticated_request("POST", f"/activities/{activity_id}/sessions", json=session_payload)
    
    # 3. Publish (unless requested not to)
    if kwargs.get("publish", True):
        response = await president_auth.authenticated_request("PATCH", f"/activities/{activity_id}/publish")
        if response.status_code != 200:
            raise Exception(f"Failed to publish activity: {response.text}")
            
    return activity_id

async def verify_status(
    student_auth: JWTAuth, 
    activity_id: int, 
    expected_status: str, 
    scenario_name: str
):
    """Check the status endpoint and assert the expected status."""
    response = await student_auth.authenticated_request("GET", f"/activities/{activity_id}/for-student")
    
    if response.status_code != 200:
        print_fail(f"[{scenario_name}] HTTP {response.status_code}: {response.text}")
        return False
        
    data = response.json()
    actual_status = data["registration_status"]["status"]
    
    if actual_status == expected_status:
        print_success(f"[{scenario_name}] Status is {actual_status}")
        return True
    else:
        print_fail(f"[{scenario_name}] Expected {expected_status}, got {actual_status}")
        print_info(f"Full response: {data['registration_status']}")
        return False

# =============================================================================
# MAIN TEST LOGIC
# =============================================================================

async def verify_request_failure(
    auth: JWTAuth,
    method: str,
    endpoint: str,
    expected_code: int,
    scenario_name: str
):
    """Verify that a request fails with the expected status code."""
    response = await auth.authenticated_request(method, endpoint)
    if response.status_code == expected_code:
        print_success(f"[{scenario_name}] Request failed as expected (HTTP {expected_code})")
        return True
    else:
        print_fail(f"[{scenario_name}] Expected HTTP {expected_code}, got {response.status_code}")
        print_info(f"Response: {response.text}")
        return False

# =============================================================================
# MAIN TEST LOGIC
# =============================================================================

async def run_tests(api_url, president_creds, org_id):
    # Use api_url directly as JWTAuth base (expects .../api)
    
    # 1. Setup Identities
    print_header("1. Setting up Identities")
    
    # President
    print_step("Logging in as President...")
    pres_auth = JWTAuth(api_url)
    try:
        await pres_auth.login(president_creds[0], president_creds[1])
        print_success(f"President logged in: {president_creds[0]}")
    except Exception as e:
        print_fail(f"President login failed: {e}")
        return

    # Students
    print_step("Creating test students...")
    s1 = await register_temp_student(api_url) # Main tester
    s2 = await register_temp_student(api_url) # Filler
    s3 = await register_temp_student(api_url) # Filler 2
    print_success("Created 3 test students")

    # =========================================================================
    # Scenario A: Standard Lifecycle
    # NOT_REGISTERED -> PENDING -> REGISTERED -> WITHDRAWN -> PREVIOUSLY_WITHDRAWN
    # =========================================================================
    print_header("Scenario A: Standard Lifecycle")
    
    # A1. Create Activity
    aid_lifecycle = await create_activity_config(pres_auth, org_id, "Lifecycle")
    
    # A2. Check NOT_REGISTERED
    await verify_status(s1["auth"], aid_lifecycle, "NOT_REGISTERED", "Initial State")
    
    # A3. Register (Check PENDING/REGISTERED)
    print_step("Student 1 registering...")
    resp = await s1["auth"].authenticated_request("POST", f"/activities/{aid_lifecycle}/register")
    if resp.status_code == 202:
        # Immediately check status - might be PENDING or REGISTERED depending on worker speed
        resp_stat = await s1["auth"].authenticated_request("GET", f"/activities/{aid_lifecycle}/for-student")
        stat = resp_stat.json()["registration_status"]["status"]
        if stat in ["PENDING", "REGISTERED"]:
            print_success(f"[Registration] Post-register status is {stat} (Acceptable)")
        else:
            print_fail(f"[Registration] Unexpected status: {stat}")
    else:
        print_fail(f"Registration failed: {resp.text}")

    # A4. Wait for processing (Ensure REGISTERED)
    print_step("Waiting for worker...")
    await asyncio.sleep(2) 
    await verify_status(s1["auth"], aid_lifecycle, "REGISTERED", "Confirmed Registration")
    
    # A5. Withdraw
    print_step("Student 1 withdrawing...")
    await s1["auth"].authenticated_request("POST", f"/activities/{aid_lifecycle}/withdraw")
    await verify_status(s1["auth"], aid_lifecycle, "PREVIOUSLY_WITHDRAWN", "Post Withdrawal")

    # =========================================================================
    # Scenario B: Capacity Limits
    # CAPACITY_FULL vs WAITLIST_FULL
    # =========================================================================
    print_header("Scenario B: Capacity Limits")
    
    # B1: Max 1, No Waitlist -> Should return WAITLIST_FULL (No action possible)
    aid_no_wait = await create_activity_config(pres_auth, org_id, "CapacityNoWait", 
                                          max_participants=1, has_waitlist=False)
    
    # Fill with Student 2
    await s2["auth"].authenticated_request("POST", f"/activities/{aid_no_wait}/register")
    print_step("Waiting for S2 registration (No Waitlist)...")
    await asyncio.sleep(2) # Allow processing
    
    # Check Student 1 status
    await verify_status(s1["auth"], aid_no_wait, "WAITLIST_FULL", "Full (No Waitlist) Check")

    # B2: Max 1, Has Waitlist -> Should return CAPACITY_FULL (Can join waitlist)
    aid_cap = await create_activity_config(pres_auth, org_id, "CapacityWithWait", 
                                          max_participants=1, has_waitlist=True)
    
    # Fill with Student 2
    await s2["auth"].authenticated_request("POST", f"/activities/{aid_cap}/register")
    print_step("Waiting for S2 registration (With Waitlist)...")
    await asyncio.sleep(2)
    
    # Check Student 1 status
    await verify_status(s1["auth"], aid_cap, "CAPACITY_FULL", "Capacity (Waitlist Open) Check")

    # =========================================================================
    # Scenario C: Waitlist Logic
    # WAITLISTED -> WAITLIST_FULL
    # =========================================================================
    print_header("Scenario C: Waitlist Logic")
    
    # Create activity: Max 1, Waitlist Max 1
    aid_wait = await create_activity_config(pres_auth, org_id, "Waitlist",
                                           max_participants=1, has_waitlist=True, waitlist_max=1)
    
    # Fill Spot (Student 2)
    print_step("Student 2 registering (Taking Spot)...")
    await s2["auth"].authenticated_request("POST", f"/activities/{aid_wait}/register")
    await asyncio.sleep(2) # Ensure S2 is processed and registered
    
    # Verify S2 is actually registered before proceeding
    if not await verify_status(s2["auth"], aid_wait, "REGISTERED", "S2 Registration Verification"):
        print_fail("S2 failed to register. Aborting Scenario C.")
        return

    # Fill Waitlist (Student 3)
    print_step("Student 3 registering (Taking Waitlist)...")
    await s3["auth"].authenticated_request("POST", f"/activities/{aid_wait}/register")
    await asyncio.sleep(2) # Ensure S3 is processed
    
    # Verify S3 is WAITLISTED
    await verify_status(s3["auth"], aid_wait, "WAITLISTED", "Waitlist Entry")
    
    # Verify S1 sees WAITLIST_FULL
    await verify_status(s1["auth"], aid_wait, "WAITLIST_FULL", "Waitlist Full Check")

    # =========================================================================
    # Scenario D: Time Constraints
    # REGISTRATION_CLOSED, ACTIVITY_ENDED
    # =========================================================================
    print_header("Scenario D: Time Constraints")
    
    now = datetime.now(timezone.utc)
    
    # D1. Registration Closed
    # Reg close was 1 hour ago
    aid_closed = await create_activity_config(pres_auth, org_id, "Closed",
                                            registration_open=(now - timedelta(days=2)).isoformat(),
                                            registration_close=(now - timedelta(hours=1)).isoformat())
    await verify_status(s1["auth"], aid_closed, "REGISTRATION_CLOSED", "Registration Window Closed")
    
    # D2. Activity Ended
    # Ended 1 hour ago
    aid_ended = await create_activity_config(pres_auth, org_id, "Ended",
                                           start_date=(now - timedelta(hours=5)).isoformat(),
                                           end_date=(now - timedelta(hours=1)).isoformat())
    await verify_status(s1["auth"], aid_ended, "ACTIVITY_ENDED", "Activity Past End Date")

    # =========================================================================
    # Scenario E: Visibility
    # NOT_AVAILABLE (Not Published)
    # =========================================================================
    print_header("Scenario E: Visibility")
    
    # Create but DONT publish
    aid_draft = await create_activity_config(pres_auth, org_id, "Draft", publish=False)
    
    # Check status
    # Note: If logic dictates 404 for draft activities accessed by students, we handle that.
    # But endpoint spec says "NOT_AVAILABLE -> Activity not published"
    
    resp = await s1["auth"].authenticated_request("GET", f"/activities/{aid_draft}/for-student")
    if resp.status_code == 404:
        # Some implementations might hide draft activities entirely
        print_success("[Draft Check] Received 404 (Hidden from student)")
    elif resp.status_code == 200:
        data = resp.json()
        stat = data["registration_status"]["status"]
        if stat == "NOT_AVAILABLE":
            print_success("[Draft Check] Status is NOT_AVAILABLE")
        else:
            print_fail(f"[Draft Check] Unexpected status: {stat}")
    else:
        print_fail(f"[Draft Check] Unexpected HTTP code: {resp.status_code}")

    # =========================================================================
    # Scenario F: Edge Cases
    # Duplicate Registration, Invalid ID, Future Open
    # =========================================================================
    print_header("Scenario F: Edge Cases")

    # F1. Duplicate Registration Check
    # We use Student 2 who is already REGISTERED for aid_wait (from Scenario C)
    print_step(f"Student 2 attempting duplicate registration for Activity {aid_wait}...")
    await verify_request_failure(
        s2["auth"], "POST", f"/activities/{aid_wait}/register", 
        400, "Duplicate Registration Attempt (400 Bad Request)"
    )
    # Verify status is still REGISTERED
    await verify_status(s2["auth"], aid_wait, "REGISTERED", "Status matches REGISTERED after duplicate attempt")

    # F2. Invalid Activity ID
    print_step("Checking status for non-existent activity ID 999999...")
    await verify_request_failure(
        s1["auth"], "GET", "/activities/999999/for-student",
        404, "Invalid Activity ID (404 Not Found)"
    )

    # F3. Future Registration Open
    # Registration opens in 1 day
    aid_future = await create_activity_config(pres_auth, org_id, "FutureOpen",
                                            registration_open=(now + timedelta(days=1)).isoformat(),
                                            registration_close=(now + timedelta(days=2)).isoformat())
    
    # Expect NOT_REGISTERED (System allows viewing, frontend disables button)
    print_step("Checking activity where registration opens in the future...")
    await verify_status(s1["auth"], aid_future, "NOT_REGISTERED", "Future Registration Open (Status is NOT_REGISTERED)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test Activity Student Status Scenarios")
    parser.add_argument("--url", default=DEFAULT_API_URL, help="API Base URL")
    parser.add_argument("--pres-email", default=DEFAULT_PRESIDENT_EMAIL, help="President Email")
    parser.add_argument("--pres-pass", default=DEFAULT_PRESIDENT_PASS, help="President Password")
    parser.add_argument("--org-id", type=int, default=DEFAULT_ORG_ID, help="Organization ID")
    
    args = parser.parse_args()
    
    print(f"Targeting: {args.url}")
    
    try:
        asyncio.run(run_tests(args.url, (args.pres_email, args.pres_pass), args.org_id))
    except KeyboardInterrupt:
        print("\nTest interrupted.")
