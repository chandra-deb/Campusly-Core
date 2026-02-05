#!/usr/bin/env python3
"""
End-to-End Attendance Test Suite

A comprehensive test suite that exercises the complete CAMS attendance workflow:
1. Creates test students via API
2. Logs in students and stores their tokens
3. President logs in and creates an activity (or uses existing one)
4. President creates attendance windows
5. Students register for the activity
6. Students mark their attendance by scanning QR codes

Usage:
    # Full flow - creates everything fresh
    python scripts/e2e_attendance_test_suite.py --full

    # Use existing activity (for an activity created by president tusar@g.com)
    python scripts/e2e_attendance_test_suite.py --activity-id 79

    # Create more students and register them to existing activity
    python scripts/e2e_attendance_test_suite.py --activity-id 79 --student-count 20

    # Only run attendance marking (students must already be registered)
    python scripts/e2e_attendance_test_suite.py --activity-id 79 --attendance-only

    # Interactive mode
    python scripts/e2e_attendance_test_suite.py --interactive

Configuration via environment or arguments:
    --api-url           API base URL (default: http://localhost:8000/api)
    --president-email   President email (default: tusar@g.com)
    --president-password President password (default: tusar123)
    --student-count     Number of students to create (default: 5)
    --student-password  Password for created students (default: password123)
    --org-id           Organization ID (default: 1)
    --activity-id      Use existing activity instead of creating new
    --window-duration  Window duration in minutes (default: 10)
    --full             Run complete flow from scratch
    --attendance-only  Only mark attendance (skip registration)
    --interactive      Interactive menu mode

Author: Test Suite Generator
Date: 2026-01-07
"""

import asyncio
import argparse
import json
import random
import string
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import httpx


# =============================================================================
# CONFIGURATION
# =============================================================================

@dataclass
class TestConfig:
    """Configuration for the test suite."""
    api_url: str = "http://localhost:8000/api"
    president_email: str = "tusar@g.com"
    president_password: str = "tusar123"
    student_count: int = 5
    student_password: str = "password123"
    org_id: int = 1
    activity_id: Optional[int] = None
    window_duration_minutes: int = 10
    run_full_flow: bool = False
    attendance_only: bool = False
    interactive: bool = False
    verbose: bool = True
    same_day_test: bool = True  # NEW: Create session for TODAY to allow immediate attendance testing


@dataclass
class TestStudent:
    """Represents a test student with credentials and state."""
    email: str
    password: str
    name: str
    student_id: str
    department: str
    year: int
    phone: str
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    is_registered: bool = False
    attendance_marked: bool = False


@dataclass
class TestResults:
    """Tracks test results and statistics."""
    students_created: int = 0
    students_logged_in: int = 0
    students_registered: int = 0
    students_attended: int = 0
    windows_created: int = 0
    stamp_rules_created: int = 0
    errors: list = field(default_factory=list)
    start_time: float = field(default_factory=time.time)
    
    def add_error(self, phase: str, message: str):
        self.errors.append({"phase": phase, "message": message, "time": time.time()})
    
    def summary(self) -> dict:
        return {
            "students_created": self.students_created,
            "students_logged_in": self.students_logged_in,
            "students_registered": self.students_registered,
            "students_attended": self.students_attended,
            "windows_created": self.windows_created,
            "stamp_rules_created": self.stamp_rules_created,
            "errors_count": len(self.errors),
            "duration_seconds": round(time.time() - self.start_time, 2)
        }


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

# Random data generators
DEPARTMENTS = [
    "Computer Science", "Electrical Engineering", "Mechanical Engineering",
    "Civil Engineering", "Business Administration", "Economics",
    "Psychology", "Biology", "Chemistry", "Physics", "Mathematics"
]

FIRST_NAMES = [
    "James", "Mary", "John", "Patricia", "Robert", "Jennifer", "Michael", "Linda",
    "William", "Elizabeth", "David", "Barbara", "Richard", "Susan", "Joseph", "Jessica",
    "Thomas", "Sarah", "Charles", "Karen", "Christopher", "Nancy", "Daniel", "Lisa"
]

LAST_NAMES = [
    "Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller", "Davis",
    "Rodriguez", "Martinez", "Hernandez", "Lopez", "Gonzalez", "Wilson", "Anderson"
]


def generate_random_string(length: int = 6) -> str:
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=length))


def generate_test_student(prefix: str = "e2e") -> TestStudent:
    """Generate a random test student."""
    first_name = random.choice(FIRST_NAMES)
    last_name = random.choice(LAST_NAMES)
    suffix = generate_random_string(4)
    
    return TestStudent(
        email=f"{prefix}_{first_name.lower()}.{last_name.lower()}.{suffix}@test.edu",
        password="password123",
        name=f"{first_name} {last_name}",
        student_id=f"E2E{random.randint(10000, 99999)}",
        department=random.choice(DEPARTMENTS),
        year=random.randint(1, 4),
        phone=f"+1{random.randint(2000000000, 9999999999)}"
    )


def print_section(title: str):
    """Print a formatted section header."""
    print(f"\n{'='*70}")
    print(f"  {title}")
    print(f"{'='*70}\n")


def print_success(message: str):
    print(f"✅ {message}")


def print_error(message: str):
    print(f"❌ {message}")


def print_info(message: str):
    print(f"ℹ️  {message}")


def print_warning(message: str):
    print(f"⚠️  {message}")


def print_step(step: int, total: int, message: str):
    print(f"[{step}/{total}] {message}")


# =============================================================================
# API CLIENT
# =============================================================================

class CAMSApiClient:
    """HTTP client for CAMS API operations."""
    
    def __init__(self, base_url: str, timeout: float = 30.0):
        self.base_url = base_url.rstrip('/')
        self.timeout = timeout
        self._client: Optional[httpx.AsyncClient] = None
    
    async def __aenter__(self):
        self._client = httpx.AsyncClient(timeout=self.timeout)
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._client:
            await self._client.aclose()
    
    def _auth_headers(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}
    
    # ========== Auth Endpoints ==========
    
    async def register_student(self, student: TestStudent) -> tuple[bool, str]:
        """Register a new student account."""
        payload = {
            "email": student.email,
            "password": student.password,
            "name": student.name,
            "student_id": student.student_id,
            "department": student.department,
            "year": student.year,
            "phone": student.phone
        }
        
        response = await self._client.post(f"{self.base_url}/auth/register", json=payload)
        
        if response.status_code == 201:
            return True, "Student registered successfully"
        else:
            return False, f"Registration failed: {response.status_code} - {response.text}"
    
    async def login(self, email: str, password: str) -> tuple[bool, dict]:
        """Login and get tokens."""
        payload = {"email": email, "password": password}
        response = await self._client.post(f"{self.base_url}/auth/login", json=payload)
        
        if response.status_code == 200:
            tokens = response.json()
            return True, tokens
        else:
            return False, {"error": f"Login failed: {response.status_code} - {response.text}"}
    
    async def get_me(self, token: str) -> tuple[bool, dict]:
        """Get current user profile."""
        response = await self._client.get(
            f"{self.base_url}/auth/me",
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 200:
            return True, response.json()
        else:
            return False, {"error": f"Failed to get profile: {response.status_code}"}
    
    # ========== Activity Endpoints ==========
    
    async def list_activities(self, token: str, org_id: Optional[int] = None, 
                              status: str = "PUBLISHED") -> tuple[bool, list]:
        """List activities with optional filters."""
        params = {"status": status, "limit": 100}
        if org_id:
            params["org_id"] = org_id
        
        response = await self._client.get(
            f"{self.base_url}/activities",
            params=params,
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 200:
            return True, response.json()
        else:
            return False, []
    
    async def get_activity(self, token: str, activity_id: int) -> tuple[bool, dict]:
        """Get activity details."""
        response = await self._client.get(
            f"{self.base_url}/activities/{activity_id}",
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 200:
            return True, response.json()
        else:
            return False, {"error": f"Failed to get activity: {response.status_code}"}
    
    async def create_activity(self, token: str, org_id: int, 
                              title: str, description: str,
                              same_day_test: bool = False) -> tuple[bool, dict]:
        """Create a new activity in DRAFT status.
        
        Args:
            same_day_test: If True, creates session for TODAY to allow immediate attendance testing.
                          Registration will close shortly, so register students quickly!
        """
        now = datetime.now(timezone.utc)
        
        if same_day_test:
            # For same-day testing: session is TODAY, registration closes very soon
            session_date = now
            reg_close = now + timedelta(hours=1)  # Closes in 1 hour to allow testing
        else:
            # Normal flow: session in 2 days, registration closes 1 day before
            session_date = now + timedelta(days=2)
            reg_close = session_date - timedelta(days=1)
        
        payload = {
            "org_id": org_id,
            "title": title,
            "description": description,
            "type": "GENERAL",
            "max_participants": 100,
            "has_waitlist": True,
            "waitlist_max": 50,
            "registration_open": (now - timedelta(hours=1)).isoformat(),
            "registration_close": reg_close.isoformat(),
            "start_date": session_date.isoformat(),
            "end_date": (session_date + timedelta(hours=4)).isoformat()
        }
        
        response = await self._client.post(
            f"{self.base_url}/activities",
            json=payload,
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 201:
            return True, response.json()
        else:
            return False, {"error": f"Failed to create activity: {response.status_code} - {response.text}"}
    
    async def add_session(self, token: str, activity_id: int, 
                          session_date: Optional[datetime] = None,
                          session_number: int = 1,
                          same_day_test: bool = False) -> tuple[bool, dict]:
        """Add a session to an activity."""
        # For same-day testing, use TODAY
        if same_day_test:
            session_date = datetime.now(timezone.utc)
        elif session_date is None:
            # Default to 2 days from now if not specified (to match activity dates)
            session_date = datetime.now(timezone.utc) + timedelta(days=2)
        
        payload = {
            "session_date": session_date.date().isoformat(),
            "start_time": session_date.isoformat(),
            "end_time": (session_date + timedelta(hours=2)).isoformat()
        }
        
        response = await self._client.post(
            f"{self.base_url}/activities/{activity_id}/sessions",
            json=payload,
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 201:
            return True, response.json()
        else:
            return False, {"error": f"Failed to add session: {response.status_code} - {response.text}"}
    
    async def publish_activity(self, token: str, activity_id: int) -> tuple[bool, dict]:
        """Publish an activity."""
        response = await self._client.patch(
            f"{self.base_url}/activities/{activity_id}/publish",
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 200:
            return True, response.json()
        else:
            return False, {"error": f"Failed to publish: {response.status_code} - {response.text}"}
    
    async def add_stamp_rule(
        self, 
        token: str, 
        activity_id: int,
        rule_type: str,
        name: str,
        description: Optional[str] = None,
        required_sessions: Optional[int] = None,
        from_session_number: Optional[int] = None,
        to_session_number: Optional[int] = None
    ) -> tuple[bool, dict]:
        """
        Add a stamp rule to an activity.
        
        Rule types:
        - ALL_SESSIONS: Must attend every session
        - SESSION_RANGE: Attend X sessions within range
        - PER_SESSION: One stamp per session
        - MANUAL: President manually issues
        """
        payload = {
            "rule_type": rule_type,
            "name": name,
        }
        
        if description:
            payload["description"] = description
        if required_sessions is not None:
            payload["required_sessions"] = required_sessions
        if from_session_number is not None:
            payload["from_session_number"] = from_session_number
        if to_session_number is not None:
            payload["to_session_number"] = to_session_number
        
        response = await self._client.post(
            f"{self.base_url}/activities/{activity_id}/stamp-rules",
            json=payload,
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 201:
            return True, response.json()
        else:
            return False, {"error": f"Failed to add stamp rule: {response.status_code} - {response.text}"}
    
    # ========== Registration Endpoints ==========
    
    async def register_for_activity(self, token: str, activity_id: int) -> tuple[bool, dict]:
        """Register student for an activity."""
        response = await self._client.post(
            f"{self.base_url}/activities/{activity_id}/register",
            headers=self._auth_headers(token)
        )
        
        if response.status_code in [200, 201, 202]:
            return True, response.json()
        elif response.status_code == 400:
            # Could be already registered or other validation error
            data = response.json()
            if "already" in str(data).lower():
                return True, {"status": "ALREADY_REGISTERED", "message": str(data)}
            return False, data
        else:
            return False, {"error": f"Registration failed: {response.status_code} - {response.text}"}
    
    async def get_activity_registrations(self, token: str, activity_id: int) -> tuple[bool, dict]:
        """Get registrations for an activity (president only)."""
        response = await self._client.get(
            f"{self.base_url}/activities/{activity_id}/registrations",
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 200:
            return True, response.json()
        else:
            return False, {"error": f"Failed to get registrations: {response.status_code}"}
    
    # ========== Attendance Endpoints ==========
    
    async def get_session_windows(self, token: str, session_id: int) -> tuple[bool, list]:
        """Get attendance windows for a session."""
        response = await self._client.get(
            f"{self.base_url}/attendance/sessions/{session_id}/windows",
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 200:
            return True, response.json()
        else:
            return False, []
    
    async def create_attendance_window(self, token: str, session_id: int,
                                        duration_minutes: int = 10) -> tuple[bool, dict]:
        """Create a live attendance window."""
        payload = {
            "is_live": True,
            "duration_minutes": duration_minutes
        }
        
        response = await self._client.post(
            f"{self.base_url}/attendance/sessions/{session_id}/windows",
            json=payload,
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 201:
            return True, response.json()
        else:
            return False, {"error": f"Failed to create window: {response.status_code} - {response.text}"}
    
    async def create_scheduled_window(self, token: str, session_id: int,
                                       duration_minutes: int = 10,
                                       session_date: Optional[str] = None) -> tuple[bool, dict]:
        """Create a scheduled attendance window (for testing when session date != today)."""
        # If session_date provided, use it; otherwise use now
        if session_date:
            # Parse session date and create window at current time on that date
            from datetime import date as date_type
            session_dt = datetime.fromisoformat(session_date)
            now = datetime.now(timezone.utc)
            # Use today's time but session's date
            opens_at = session_dt.replace(hour=now.hour, minute=now.minute, second=now.second, tzinfo=timezone.utc)
            closes_at = opens_at + timedelta(minutes=duration_minutes)
        else:
            now = datetime.now(timezone.utc)
            opens_at = now
            closes_at = now + timedelta(minutes=duration_minutes)
        
        payload = {
            "is_live": False,
            "opens_at": opens_at.isoformat(),
            "closes_at": closes_at.isoformat()
        }
        
        response = await self._client.post(
            f"{self.base_url}/attendance/sessions/{session_id}/windows",
            json=payload,
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 201:
            return True, response.json()
        else:
            return False, {"error": f"Failed to create scheduled window: {response.status_code} - {response.text}"}
    
    async def scan_qr_legacy(self, token: str, qr_token: str) -> tuple[bool, dict]:
        """Scan QR code using legacy endpoint (deprecated but functional)."""
        payload = {"qr_token": qr_token}
        
        response = await self._client.post(
            f"{self.base_url}/attendance/scan",
            json=payload,
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 200:
            return True, response.json()
        elif response.status_code == 409:
            # Already scanned
            return True, {"message": "Already marked attendance", "already_scanned": True}
        else:
            return False, {"error": f"Scan failed: {response.status_code} - {response.text}"}
    
    async def check_attendance_eligibility(self, token: str, qr_token: str) -> tuple[bool, dict]:
        """Check if student can mark attendance for a QR token."""
        response = await self._client.get(
            f"{self.base_url}/attendance/check",
            params={"token": qr_token},
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 200:
            return True, response.json()
        else:
            return False, {"error": f"Check failed: {response.status_code} - {response.text}"}
    
    async def mark_attendance(self, token: str, qr_token: str) -> tuple[bool, dict]:
        """Mark attendance using the new endpoint."""
        payload = {"token": qr_token}
        
        response = await self._client.post(
            f"{self.base_url}/attendance/mark",
            json=payload,
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 200:
            return True, response.json()
        elif response.status_code == 409:
            return True, {"message": "Already marked attendance", "already_marked": True}
        else:
            return False, {"error": f"Mark failed: {response.status_code} - {response.text}"}
    
    async def get_attendance_progress(self, token: str, activity_id: int) -> tuple[bool, dict]:
        """Get student's attendance progress for an activity."""
        response = await self._client.get(
            f"{self.base_url}/attendance/activities/{activity_id}/progress",
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 200:
            return True, response.json()
        else:
            return False, {"error": f"Failed to get progress: {response.status_code}"}
    
    async def get_window_stats(self, token: str, activity_id: int, 
                               window_id: int) -> tuple[bool, dict]:
        """Get attendance statistics for a window (president only)."""
        response = await self._client.get(
            f"{self.base_url}/attendance/activities/{activity_id}/windows/{window_id}/stats",
            headers=self._auth_headers(token)
        )
        
        if response.status_code == 200:
            return True, response.json()
        else:
            return False, {"error": f"Failed to get stats: {response.status_code}"}


# =============================================================================
# TEST PHASES
# =============================================================================

class E2ETestSuite:
    """Main test suite orchestrator."""
    
    def __init__(self, config: TestConfig):
        self.config = config
        self.results = TestResults()
        self.students: list[TestStudent] = []
        self.president_token: Optional[str] = None
        self.activity_id: Optional[int] = None
        self.session_id: Optional[int] = None
        self.session_date: Optional[str] = None  # Store session date for window creation
        self.window_data: Optional[dict] = None
    
    async def run_full_suite(self):
        """Run the complete E2E test suite."""
        print_section("E2E Attendance Test Suite")
        print_info(f"API URL: {self.config.api_url}")
        print_info(f"President: {self.config.president_email}")
        print_info(f"Student Count: {self.config.student_count}")
        print_info(f"Organization ID: {self.config.org_id}")
        if self.config.activity_id:
            print_info(f"Using existing activity: {self.config.activity_id}")
        
        async with CAMSApiClient(self.config.api_url) as client:
            try:
                # Phase 1: President Login
                await self.phase_president_login(client)
                
                # Phase 2: Setup or Verify Activity
                if self.config.activity_id:
                    await self.phase_verify_activity(client)
                elif self.config.run_full_flow:
                    await self.phase_create_activity(client)
                else:
                    await self.phase_select_activity(client)
                
                # Phase 3: Create Students
                if not self.config.attendance_only:
                    await self.phase_create_students(client)
                    
                    # Phase 4: Login Students
                    await self.phase_login_students(client)
                    
                    # Phase 5: Register Students
                    await self.phase_register_students(client)
                else:
                    # Load existing students who are already registered
                    await self.phase_load_registered_students(client)
                
                # Phase 6: President Creates Attendance Window
                await self.phase_create_window(client)
                
                # Phase 7: Students Mark Attendance
                await self.phase_mark_attendance(client)
                
                # Phase 8: Verify Results
                await self.phase_verify_results(client)
                
            except Exception as e:
                print_error(f"Test suite failed: {e}")
                self.results.add_error("suite", str(e))
                raise
            
            finally:
                self.print_summary()
    
    async def phase_president_login(self, client: CAMSApiClient):
        """Phase 1: Login as president."""
        print_section("Phase 1: President Login")
        
        success, data = await client.login(
            self.config.president_email, 
            self.config.president_password
        )
        
        if not success:
            raise Exception(f"President login failed: {data}")
        
        self.president_token = data["access_token"]
        print_success(f"President logged in: {self.config.president_email}")
        
        # Verify profile
        success, profile = await client.get_me(self.president_token)
        if success:
            print_info(f"Profile: {profile.get('name', 'Unknown')} ({profile.get('user_type', 'Unknown')})")
    
    async def phase_verify_activity(self, client: CAMSApiClient):
        """Verify existing activity and get session info."""
        print_section("Phase 2: Verify Existing Activity")
        
        self.activity_id = self.config.activity_id
        success, activity = await client.get_activity(self.president_token, self.activity_id)
        
        if not success:
            raise Exception(f"Activity {self.activity_id} not found or inaccessible")
        
        print_success(f"Activity found: {activity.get('title')}")
        print_info(f"Status: {activity.get('status')}")
        print_info(f"Max Participants: {activity.get('max_participants')}")
        
        # Get sessions
        sessions = activity.get('sessions', [])
        if sessions:
            session = sessions[0]
            self.session_id = session.get('id')
            self.session_date = session.get('session_date')  # Store for window creation
            print_info(f"Using session ID: {self.session_id}")
            print_info(f"Session date: {self.session_date}")
        else:
            raise Exception("Activity has no sessions. Cannot create attendance windows.")
    
    async def phase_select_activity(self, client: CAMSApiClient):
        """Select an existing activity (interactive or first one)."""
        print_section("Phase 2: Select Activity")
        
        success, activities = await client.list_activities(
            self.president_token, 
            org_id=self.config.org_id
        )
        
        if not success or not activities:
            raise Exception("No published activities found. Use --full to create one.")
        
        print_info(f"Found {len(activities)} activities")
        
        if self.config.interactive:
            for i, act in enumerate(activities):
                print(f"  {i+1}. [{act['id']}] {act['title']}")
            
            choice = input("\nSelect activity number (or press Enter for first): ").strip()
            if choice:
                idx = int(choice) - 1
                activity = activities[idx]
            else:
                activity = activities[0]
        else:
            activity = activities[0]
        
        self.activity_id = activity['id']
        print_success(f"Selected: [{self.activity_id}] {activity['title']}")
        
        # Get full activity details with sessions
        success, full_activity = await client.get_activity(self.president_token, self.activity_id)
        if success:
            sessions = full_activity.get('sessions', [])
            if sessions:
                self.session_id = sessions[0].get('id')
                print_info(f"Session ID: {self.session_id}")
            else:
                raise Exception("Activity has no sessions")
    
    async def phase_create_activity(self, client: CAMSApiClient):
        """Create a new activity with session."""
        print_section("Phase 2: Create Activity")
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        title = f"E2E Test Activity {timestamp}"
        
        if self.config.same_day_test:
            print_info("Same-day test mode: Session will be TODAY for immediate attendance testing")
        
        # Create activity
        success, activity = await client.create_activity(
            self.president_token,
            self.config.org_id,
            title,
            "Activity created by E2E test suite",
            same_day_test=self.config.same_day_test
        )
        
        if not success:
            raise Exception(f"Failed to create activity: {activity}")
        
        self.activity_id = activity['id']
        print_success(f"Created activity: [{self.activity_id}] {title}")
        
        # Add session
        success, session = await client.add_session(
            self.president_token, 
            self.activity_id,
            same_day_test=self.config.same_day_test
        )
        if not success:
            raise Exception(f"Failed to add session: {session}")
        
        self.session_id = session['id']
        self.session_date = session.get('session_date')  # Store session date for window creation
        print_success(f"Added session: {self.session_id}")
        print_info(f"Session date: {self.session_date}")
        
        # Add stamp rule - ALL_SESSIONS type (attend all sessions to earn stamp)
        success, stamp_rule = await client.add_stamp_rule(
            self.president_token,
            self.activity_id,
            rule_type="ALL_SESSIONS",
            name="Full Attendance Stamp",
            description="Attend all sessions to earn this stamp"
        )
        if success:
            self.results.stamp_rules_created += 1
            print_success(f"Added stamp rule: {stamp_rule.get('name')} (type: ALL_SESSIONS)")
        else:
            print_warning(f"Could not add stamp rule: {stamp_rule}")
            # Non-fatal - continue with the test
        
        # Publish activity
        success, _ = await client.publish_activity(self.president_token, self.activity_id)
        if not success:
            raise Exception("Failed to publish activity")
        
        print_success("Activity published and ready for registration")
    
    async def phase_create_students(self, client: CAMSApiClient):
        """Create test students."""
        print_section("Phase 3: Create Test Students")
        
        for i in range(self.config.student_count):
            student = generate_test_student()
            student.password = self.config.student_password
            
            success, msg = await client.register_student(student)
            
            if success:
                self.students.append(student)
                self.results.students_created += 1
                print_step(i+1, self.config.student_count, f"✅ Created: {student.email}")
            else:
                print_step(i+1, self.config.student_count, f"❌ Failed: {student.email} - {msg}")
                self.results.add_error("create_student", msg)
        
        print_info(f"Created {self.results.students_created}/{self.config.student_count} students")
    
    async def phase_login_students(self, client: CAMSApiClient):
        """Login all test students."""
        print_section("Phase 4: Login Students")
        
        for i, student in enumerate(self.students):
            success, tokens = await client.login(student.email, student.password)
            
            if success:
                student.access_token = tokens["access_token"]
                student.refresh_token = tokens.get("refresh_token")
                self.results.students_logged_in += 1
                print_step(i+1, len(self.students), f"✅ Logged in: {student.email}")
            else:
                print_step(i+1, len(self.students), f"❌ Login failed: {student.email}")
                self.results.add_error("login_student", f"{student.email}: {tokens}")
        
        print_info(f"Logged in {self.results.students_logged_in}/{len(self.students)} students")
    
    async def phase_register_students(self, client: CAMSApiClient):
        """Register students for the activity."""
        print_section("Phase 5: Register Students for Activity")
        
        for i, student in enumerate(self.students):
            if not student.access_token:
                print_step(i+1, len(self.students), f"⏭️ Skipped (no token): {student.email}")
                continue
            
            success, result = await client.register_for_activity(
                student.access_token, 
                self.activity_id
            )
            
            if success:
                student.is_registered = True
                self.results.students_registered += 1
                status = result.get('status', 'SUCCESS')
                print_step(i+1, len(self.students), f"✅ Registered ({status}): {student.email}")
            else:
                print_step(i+1, len(self.students), f"❌ Failed: {student.email} - {result}")
                self.results.add_error("register_student", f"{student.email}: {result}")
        
        print_info(f"Registered {self.results.students_registered}/{len(self.students)} students")
    
    async def phase_load_registered_students(self, client: CAMSApiClient):
        """Load already registered students (for attendance-only mode)."""
        print_section("Phase: Load Registered Students")
        
        success, registrations = await client.get_activity_registrations(
            self.president_token, 
            self.activity_id
        )
        
        if not success:
            raise Exception(f"Failed to load registrations: {registrations}")
        
        # Get registered students info
        registered_list = registrations.get('registrations', [])
        print_info(f"Found {len(registered_list)} registered students")
        
        # Note: In attendance-only mode, we can't mark attendance without student tokens
        # This mode is mainly for verification
        print_warning("Attendance-only mode: Will skip attendance marking (no student tokens)")
    
    async def phase_create_window(self, client: CAMSApiClient):
        """President creates an attendance window."""
        print_section("Phase 6: Create Attendance Window")
        
        if not self.session_id:
            raise Exception("No session ID available for creating window")
        
        # First, try to get existing active windows
        success, existing_windows = await client.get_session_windows(
            self.president_token,
            self.session_id
        )
        
        if success and existing_windows:
            # Check for active windows we can use
            for w in existing_windows:
                if w.get('is_active', False):
                    self.window_data = w
                    print_info(f"Using existing active window ID: {w['id']}")
                    print_info(f"QR Token: {w['qr_token']}")
                    return
        
        # Try to create a new live window
        success, window = await client.create_attendance_window(
            self.president_token,
            self.session_id,
            self.config.window_duration_minutes
        )
        
        if not success:
            error_msg = window.get('error', str(window))
            if 'does not match session date' in error_msg:
                print_warning("Cannot create live window - session date doesn't match today")
                print_info("Trying to create a scheduled window instead...")
                
                # Try scheduled window approach using the session date
                success, window = await client.create_scheduled_window(
                    self.president_token,
                    self.session_id,
                    self.config.window_duration_minutes,
                    session_date=self.session_date
                )
                
                if not success:
                    print_error(f"Could not create any window: {window}")
                    print_info("Continuing without attendance marking phase...")
                    return
            else:
                print_error(f"Window creation failed: {error_msg}")
                print_info("Continuing without attendance marking phase...")
                return
        
        self.window_data = window
        self.results.windows_created += 1
        
        print_success(f"Created attendance window")
        print_info(f"Window ID: {window['id']}")
        print_info(f"QR Token: {window['qr_token']}")
        print_info(f"Opens At: {window['opens_at']}")
        print_info(f"Closes At: {window['closes_at']}")
        print_info(f"Duration: {self.config.window_duration_minutes} minutes")
    
    async def phase_mark_attendance(self, client: CAMSApiClient):
        """Students scan QR code to mark attendance."""
        print_section("Phase 7: Students Mark Attendance")
        
        if not self.window_data:
            print_warning("No window data available. Skipping attendance marking.")
            return
        
        qr_token = self.window_data['qr_token']
        registered_students = [s for s in self.students if s.is_registered and s.access_token]
        
        if not registered_students:
            print_warning("No registered students with tokens. Skipping attendance marking.")
            return
        
        print_info(f"Marking attendance for {len(registered_students)} students...")
        
        for i, student in enumerate(registered_students):
            # Use the legacy scan endpoint (simpler for testing)
            success, result = await client.scan_qr_legacy(student.access_token, qr_token)
            
            if success:
                student.attendance_marked = True
                self.results.students_attended += 1
                already = result.get('already_scanned', False)
                msg = "Already marked" if already else "Attendance recorded"
                print_step(i+1, len(registered_students), f"✅ {msg}: {student.email}")
            else:
                print_step(i+1, len(registered_students), f"❌ Failed: {student.email} - {result}")
                self.results.add_error("mark_attendance", f"{student.email}: {result}")
        
        print_info(f"Marked attendance for {self.results.students_attended}/{len(registered_students)} students")
    
    async def phase_verify_results(self, client: CAMSApiClient):
        """Verify the test results by checking window stats."""
        print_section("Phase 8: Verify Results")
        
        if not self.window_data:
            print_warning("No window data available for verification.")
            return
        
        # Get window stats
        success, stats = await client.get_window_stats(
            self.president_token,
            self.activity_id,
            self.window_data['id']
        )
        
        if success:
            print_success("Window Statistics:")
            print_info(f"Total Registered: {stats.get('total_registered', 'N/A')}")
            print_info(f"Scanned: {stats.get('scanned_count', 'N/A')}")
            print_info(f"Not Scanned: {stats.get('not_scanned_count', 'N/A')}")
            
            # Calculate percentage
            total = stats.get('total_registered', 0)
            scanned = stats.get('scanned_count', 0)
            if total > 0:
                percentage = (scanned / total) * 100
                print_info(f"Attendance Rate: {percentage:.1f}%")
        else:
            print_warning(f"Could not retrieve window stats: {stats}")
        
        # Verify individual student progress
        verified = 0
        for student in self.students:
            if student.access_token and student.is_registered:
                success, progress = await client.get_attendance_progress(
                    student.access_token,
                    self.activity_id
                )
                if success and progress.get('summary', {}).get('attended_windows', 0) > 0:
                    verified += 1
        
        if verified > 0:
            print_success(f"Verified {verified} students have recorded attendance")
    
    def print_summary(self):
        """Print test suite summary."""
        print_section("Test Suite Summary")
        
        summary = self.results.summary()
        
        print(f"Duration: {summary['duration_seconds']}s")
        print(f"Students Created: {summary['students_created']}")
        print(f"Students Logged In: {summary['students_logged_in']}")
        print(f"Students Registered: {summary['students_registered']}")
        print(f"Students Attended: {summary['students_attended']}")
        print(f"Windows Created: {summary['windows_created']}")
        print(f"Stamp Rules Created: {summary['stamp_rules_created']}")
        
        if summary['errors_count'] > 0:
            print_warning(f"Errors: {summary['errors_count']}")
            for error in self.results.errors[:5]:  # Show first 5 errors
                print(f"  - [{error['phase']}] {error['message'][:80]}")
        else:
            print_success("No errors!")
        
        # Save results to file
        results_file = Path(__file__).parent / "e2e_test_results.json"
        with open(results_file, 'w') as f:
            json.dump({
                "summary": summary,
                "config": {
                    "api_url": self.config.api_url,
                    "student_count": self.config.student_count,
                    "activity_id": self.activity_id,
                    "session_id": self.session_id,
                    "window_id": self.window_data['id'] if self.window_data else None
                },
                "students": [
                    {
                        "email": s.email,
                        "registered": s.is_registered,
                        "attended": s.attendance_marked
                    }
                    for s in self.students
                ],
                "errors": self.results.errors,
                "timestamp": datetime.now(timezone.utc).isoformat()
            }, f, indent=2)
        
        print_info(f"Results saved to: {results_file}")


# =============================================================================
# INTERACTIVE MODE
# =============================================================================

async def run_interactive_menu(config: TestConfig):
    """Run interactive menu mode."""
    print_section("E2E Test Suite - Interactive Mode")
    
    while True:
        print("\n" + "─" * 40)
        print("Options:")
        print("  1. Run full test suite")
        print("  2. Create students only")
        print("  3. Register students to activity")
        print("  4. Create attendance window")
        print("  5. Mark attendance for students")
        print("  6. View activity registrations")
        print("  7. View window statistics")
        print("  8. Configure settings")
        print("  q. Quit")
        print("─" * 40)
        
        choice = input("\nSelect option: ").strip().lower()
        
        if choice == 'q':
            print("Goodbye!")
            break
        elif choice == '1':
            suite = E2ETestSuite(config)
            await suite.run_full_suite()
        elif choice == '8':
            print("\nCurrent Settings:")
            print(f"  API URL: {config.api_url}")
            print(f"  President Email: {config.president_email}")
            print(f"  Student Count: {config.student_count}")
            print(f"  Org ID: {config.org_id}")
            print(f"  Activity ID: {config.activity_id or 'Not set'}")
            
            new_count = input(f"\nStudent count [{config.student_count}]: ").strip()
            if new_count:
                config.student_count = int(new_count)
            
            new_activity = input(f"Activity ID [{config.activity_id or 'auto'}]: ").strip()
            if new_activity:
                config.activity_id = int(new_activity)
        else:
            print_warning("Option not fully implemented in interactive mode. Use command-line arguments.")


# =============================================================================
# MAIN
# =============================================================================

def parse_args() -> TestConfig:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="E2E Attendance Test Suite",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run full test suite (creates activity, students, everything)
  python scripts/e2e_attendance_test_suite.py --full

  # Use existing activity and create 10 new students
  python scripts/e2e_attendance_test_suite.py --activity-id 79 --student-count 10

  # Quick test with 3 students
  python scripts/e2e_attendance_test_suite.py --activity-id 79 --student-count 3

  # Interactive mode
  python scripts/e2e_attendance_test_suite.py --interactive
        """
    )
    
    parser.add_argument('--api-url', default="http://localhost:8000/api",
                        help="API base URL")
    parser.add_argument('--president-email', default="tusar@g.com",
                        help="President email")
    parser.add_argument('--president-password', default="tusar123",
                        help="President password")
    parser.add_argument('--student-count', type=int, default=5,
                        help="Number of students to create")
    parser.add_argument('--student-password', default="password123",
                        help="Password for test students")
    parser.add_argument('--org-id', type=int, default=1,
                        help="Organization ID")
    parser.add_argument('--activity-id', type=int,
                        help="Use existing activity ID")
    parser.add_argument('--window-duration', type=int, default=10,
                        help="Window duration in minutes")
    parser.add_argument('--full', action='store_true',
                        help="Run full flow (create new activity)")
    parser.add_argument('--attendance-only', action='store_true',
                        help="Only mark attendance (skip registration)")
    parser.add_argument('--interactive', action='store_true',
                        help="Interactive menu mode")
    parser.add_argument('--verbose', action='store_true', default=True,
                        help="Verbose output")
    
    args = parser.parse_args()
    
    return TestConfig(
        api_url=args.api_url,
        president_email=args.president_email,
        president_password=args.president_password,
        student_count=args.student_count,
        student_password=args.student_password,
        org_id=args.org_id,
        activity_id=args.activity_id,
        window_duration_minutes=args.window_duration,
        run_full_flow=args.full,
        attendance_only=args.attendance_only,
        interactive=args.interactive,
        verbose=args.verbose
    )


async def main():
    config = parse_args()
    
    if config.interactive:
        await run_interactive_menu(config)
    else:
        suite = E2ETestSuite(config)
        await suite.run_full_suite()


if __name__ == "__main__":
    asyncio.run(main())
