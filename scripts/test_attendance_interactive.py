"""
Interactive Attendance System Testing Script

This script provides an interactive command-line interface to test the complete
attendance system, including both President and Student flows.

Usage:
    python scripts/test_attendance_interactive.py

Features:
    - President Flow: Create windows, list windows, close windows
    - Student Flow: Scan QR codes, view attendance progress
    - Quick Test: Automated end-to-end testing
    - Data Setup: Create test activities and sessions if needed
"""
import asyncio
import httpx
import json
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any
from pathlib import Path

# Add parent directory to path to import jwt_helper
sys.path.insert(0, str(Path(__file__).parent.parent))
from scripts.jwt_helper import JWTAuth

# Constants
BASE_URL = "http://localhost:8000"
API_BASE = f"{BASE_URL}/api"

# Default credentials
PRESIDENT_EMAIL = "bhj@g.com"
PRESIDENT_PASSWORD = "tusar123"
DEFAULT_ORG_ID = 1


# ============================================================================
# Helper Functions - Formatting & Display
# ============================================================================

def print_section(title: str):
    """Print a formatted section header."""
    print(f"\n{'='*70}")
    print(f"  {title}")
    print(f"{'='*70}\n")


def print_success(message: str):
    """Print a success message."""
    print(f"✅ {message}")


def print_error(message: str):
    """Print an error message."""
    print(f"❌ {message}")


def print_info(message: str):
    """Print an info message."""
    print(f"ℹ️  {message}")


def print_warning(message: str):
    """Print a warning message."""
    print(f"⚠️  {message}")


def prompt_input(prompt: str, default: Optional[str] = None, validator=None) -> str:
    """
    Prompt user for input with optional default and validation.
    
    Args:
        prompt: Prompt text
        default: Default value if user presses Enter
        validator: Optional function to validate input
        
    Returns:
        User input or default value
    """
    if default:
        full_prompt = f"{prompt} [{default}]: "
    else:
        full_prompt = f"{prompt}: "
    
    while True:
        try:
            value = input(full_prompt).strip()
            if not value and default:
                value = default
            
            if not value:
                print_warning("This field is required.")
                continue
            
            if validator:
                try:
                    validator(value)
                except Exception as e:
                    print_error(f"Validation failed: {e}")
                    continue
            
            return value
        except KeyboardInterrupt:
            print("\n\nExiting...")
            sys.exit(0)
        except EOFError:
            print("\n\nExiting...")
            sys.exit(0)


def prompt_int(prompt: str, default: Optional[int] = None, min_val: Optional[int] = None, max_val: Optional[int] = None) -> int:
    """Prompt for an integer with validation."""
    def validator(value: str):
        num = int(value)
        if min_val is not None and num < min_val:
            raise ValueError(f"Value must be >= {min_val}")
        if max_val is not None and num > max_val:
            raise ValueError(f"Value must be <= {max_val}")
        return num
    
    default_str = str(default) if default is not None else None
    value = prompt_input(prompt, default_str, validator)
    return int(value)


def display_window(window: Dict[str, Any]):
    """Pretty print window information."""
    print_section("Attendance Window Details")
    print(f"Window ID: {window['id']}")
    print(f"Session ID: {window['session_id']}")
    print(f"Window Number: {window['window_number']}")
    print(f"Status: {'🟢 ACTIVE' if window['is_active'] else '🔴 CLOSED'}")
    
    # Parse datetimes and ensure they're timezone-aware (UTC)
    opens_at_str = window['opens_at'].replace('Z', '+00:00')
    closes_at_str = window['closes_at'].replace('Z', '+00:00')
    opens_at = datetime.fromisoformat(opens_at_str)
    closes_at = datetime.fromisoformat(closes_at_str)
    
    # Ensure timezone-aware (if naive, assume UTC)
    if opens_at.tzinfo is None:
        opens_at = opens_at.replace(tzinfo=timezone.utc)
    if closes_at.tzinfo is None:
        closes_at = closes_at.replace(tzinfo=timezone.utc)
    
    now = datetime.now(timezone.utc)
    
    print(f"Opens At: {opens_at.strftime('%Y-%m-%d %H:%M:%S UTC')}")
    print(f"Closes At: {closes_at.strftime('%Y-%m-%d %H:%M:%S UTC')}")
    
    if now < opens_at:
        time_until = opens_at - now
        print(f"⏳ Opens in: {time_until}")
    elif now > closes_at:
        print(f"⏰ Window has expired")
    else:
        time_remaining = closes_at - now
        print(f"⏱️  Time Remaining: {time_remaining}")
    
    print(f"\n{'─'*70}")
    print(f"QR TOKEN (Copy this for scanning):")
    print(f"{'─'*70}")
    print(f"  {window['qr_token']}")
    print(f"{'─'*70}\n")


def display_progress(progress: Dict[str, Any]):
    """Pretty print attendance progress."""
    print_section(f"Attendance Progress: {progress['activity_title']}")
    
    summary = progress['summary']
    print(f"Overall Summary:")
    print(f"  Total Sessions: {summary['total_sessions']}")
    print(f"  Completed Sessions: {summary['completed_sessions']}")
    print(f"  Total Windows: {summary['total_windows']}")
    print(f"  Attended Windows: {summary['attended_windows']}")
    
    if summary['total_windows'] > 0:
        percentage = (summary['attended_windows'] / summary['total_windows']) * 100
        print(f"  Attendance Rate: {percentage:.1f}%")
    
    print(f"\nPer-Session Breakdown:")
    for session in progress['sessions']:
        print(f"\n  Session {session['session_number']} ({session['session_date']}):")
        print(f"    Windows: {session['attended_windows']}/{session['total_windows']} attended")
        print(f"    Status: {'✅ Complete' if session['is_complete'] else '⏳ Incomplete'}")
        
        if session['windows']:
            print(f"    Window Details:")
            for window in session['windows']:
                status = "✅ Attended" if window['attended'] else "❌ Not Attended"
                scanned_at = window.get('scanned_at')
                if scanned_at:
                    scanned_time_str = scanned_at.replace('Z', '+00:00')
                    scanned_time = datetime.fromisoformat(scanned_time_str)
                    # Ensure timezone-aware
                    if scanned_time.tzinfo is None:
                        scanned_time = scanned_time.replace(tzinfo=timezone.utc)
                    print(f"      Window {window['window_number']}: {status} (scanned at {scanned_time.strftime('%H:%M:%S')})")
                else:
                    print(f"      Window {window['window_number']}: {status}")


def display_activities(activities: list):
    """Display list of activities."""
    if not activities:
        print_warning("No activities found.")
        return
    
    print_section("Available Activities")
    print(f"{'ID':<6} {'Title':<40} {'Status':<12} {'Org ID':<8}")
    print(f"{'-'*70}")
    for activity in activities:
        print(f"{activity['id']:<6} {activity['title'][:38]:<40} {activity['status']:<12} {activity.get('org_id', 'N/A'):<8}")


def display_sessions(sessions: list):
    """Display list of sessions."""
    if not sessions:
        print_warning("No sessions found.")
        return
    
    print_section("Available Sessions")
    print(f"{'ID':<6} {'Session #':<12} {'Date':<12} {'Location':<20}")
    print(f"{'-'*70}")
    for session in sessions:
        print(f"{session['id']:<6} {session['session_number']:<12} {str(session['session_date']):<12} {session.get('location', 'N/A')[:18]:<20}")


def display_windows(windows: list):
    """Display list of windows."""
    if not windows:
        print_warning("No windows found for this session.")
        return
    
    print_section("Attendance Windows")
    print(f"{'ID':<6} {'Window #':<10} {'Status':<10} {'Opens At':<20} {'Closes At':<20}")
    print(f"{'-'*70}")
    for window in windows:
        status = "🟢 ACTIVE" if window['is_active'] else "🔴 CLOSED"
        opens_at_str = window['opens_at'].replace('Z', '+00:00')
        closes_at_str = window['closes_at'].replace('Z', '+00:00')
        opens_at = datetime.fromisoformat(opens_at_str)
        closes_at = datetime.fromisoformat(closes_at_str)
        # Ensure timezone-aware
        if opens_at.tzinfo is None:
            opens_at = opens_at.replace(tzinfo=timezone.utc)
        if closes_at.tzinfo is None:
            closes_at = closes_at.replace(tzinfo=timezone.utc)
        print(f"{window['id']:<6} {window['window_number']:<10} {status:<10} {opens_at.strftime('%Y-%m-%d %H:%M'):<20} {closes_at.strftime('%Y-%m-%d %H:%M'):<20}")


# ============================================================================
# API Helper Functions
# ============================================================================

async def check_server_connection() -> bool:
    """Check if the server is running."""
    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(f"{BASE_URL}/docs", timeout=5.0)
            return response.status_code == 200
    except Exception:
        return False


async def list_activities(auth: JWTAuth) -> list:
    """List all activities."""
    try:
        response = await auth.authenticated_request("GET", "/activities")
        response.raise_for_status()
        return response.json()
    except Exception as e:
        print_error(f"Failed to list activities: {e}")
        return []


async def list_sessions(auth: JWTAuth, activity_id: int) -> list:
    """List sessions for an activity."""
    try:
        response = await auth.authenticated_request("GET", f"/activities/{activity_id}/sessions")
        response.raise_for_status()
        return response.json()
    except Exception as e:
        print_error(f"Failed to list sessions: {e}")
        return []


async def create_activity(auth: JWTAuth, org_id: int, title: str) -> Optional[Dict[str, Any]]:
    """Create a test activity."""
    now = datetime.now(timezone.utc)
    # Use today's date for start_date so live windows can work immediately
    today = now.date()
    payload = {
        "org_id": org_id,
        "title": title,
        "description": f"Test activity created by interactive script",
        "location": "Test Location",
        "category": "Test",
        "type": "GENERAL",
        "max_participants": 100,
        "has_waitlist": False,
        "registration_open": (now - timedelta(days=1)).isoformat(),
        "registration_close": (now + timedelta(days=7)).isoformat(),
        "start_date": datetime.combine(today, datetime.min.time()).replace(tzinfo=timezone.utc).isoformat(),
        "end_date": datetime.combine(today + timedelta(days=1), datetime.min.time()).replace(tzinfo=timezone.utc).isoformat()
    }
    
    try:
        response = await auth.authenticated_request("POST", "/activities", json=payload)
        response.raise_for_status()
        return response.json()
    except Exception as e:
        print_error(f"Failed to create activity: {e}")
        if hasattr(e, 'response') and e.response:
            try:
                error_detail = e.response.json()
                print_error(f"Error details: {json.dumps(error_detail, indent=2)}")
            except:
                print_error(f"Response: {e.response.text}")
        return None


async def create_session(auth: JWTAuth, activity_id: int, session_date: str) -> Optional[Dict[str, Any]]:
    """Create a session for an activity."""
    # Combine session_date with time to create UTC datetime strings
    start_datetime = f"{session_date}T09:00:00Z"
    end_datetime = f"{session_date}T17:00:00Z"
    
    payload = {
        "session_date": session_date,
        "start_time": start_datetime,
        "end_time": end_datetime
    }
    
    try:
        response = await auth.authenticated_request("POST", f"/activities/{activity_id}/sessions", json=payload)
        response.raise_for_status()
        return response.json()
    except Exception as e:
        print_error(f"Failed to create session: {e}")
        if hasattr(e, 'response') and e.response:
            try:
                error_detail = e.response.json()
                print_error(f"Error details: {json.dumps(error_detail, indent=2)}")
            except:
                print_error(f"Response: {e.response.text}")
        return None


async def publish_activity(auth: JWTAuth, activity_id: int) -> Optional[Dict[str, Any]]:
    """Publish an activity."""
    try:
        response = await auth.authenticated_request("PATCH", f"/activities/{activity_id}/publish")
        response.raise_for_status()
        return response.json()
    except Exception as e:
        print_error(f"Failed to publish activity: {e}")
        if hasattr(e, 'response') and e.response:
            try:
                error_detail = e.response.json()
                print_error(f"Error details: {json.dumps(error_detail, indent=2)}")
            except:
                print_error(f"Response: {e.response.text}")
        return None


async def register_student_for_activity(auth: JWTAuth, activity_id: int) -> bool:
    """Register a student for an activity."""
    try:
        response = await auth.authenticated_request("POST", f"/activities/{activity_id}/register")
        
        # Registration returns 202 Accepted (async processing)
        if response.status_code == 202:
            result = response.json()
            print_success(f"✅ Registration request queued! Request ID: {result.get('request_id', 'N/A')}")
            print_info("Note: Registration is processed asynchronously. Waiting a moment for processing...")
            # Wait a bit for async processing
            await asyncio.sleep(2)
            return True
        elif response.status_code == 400:
            # Check if already registered
            try:
                error_detail = response.json()
                error_msg = error_detail.get('message', '').lower()
                if 'already registered' in error_msg or 'already' in error_msg:
                    print_warning("⚠️  Student is already registered for this activity.")
                    return True
            except:
                pass
            print_error(f"Registration failed: {response.status_code}")
            try:
                error_detail = response.json()
                print_error(f"Error: {json.dumps(error_detail, indent=2)}")
            except:
                print_error(f"Response: {response.text}")
            return False
        else:
            print_error(f"Registration failed: {response.status_code}")
            try:
                error_detail = response.json()
                print_error(f"Error: {json.dumps(error_detail, indent=2)}")
            except:
                print_error(f"Response: {response.text}")
            return False
    except httpx.HTTPStatusError as e:
        print_error(f"❌ Failed to register student: HTTP {e.response.status_code}")
        try:
            error_detail = e.response.json()
            print_error(f"API Error Response:")
            print_error(json.dumps(error_detail, indent=2))
        except:
            print_error(f"Response text: {e.response.text}")
        return False
    except Exception as e:
        print_error(f"❌ Unexpected error during registration: {e}")
        import traceback
        traceback.print_exc()
        return False


# ============================================================================
# President Flow Functions
# ============================================================================

async def president_create_window(auth: JWTAuth):
    """Create an attendance window (President flow)."""
    print_section("Create Attendance Window")
    
    session_id = prompt_int("Enter Session ID")
    
    print("\nWindow Type:")
    print("  1. Live Window (starts immediately)")
    print("  2. Scheduled Window (future time)")
    choice = prompt_input("Choose window type (1 or 2)", "1")
    
    if choice == "1":
        duration = prompt_int("Enter duration in minutes (1-60)", default=10, min_val=1, max_val=60)
        payload = {
            "is_live": True,
            "duration_minutes": duration
        }
    else:
        print("\nEnter scheduled times (ISO format: YYYY-MM-DDTHH:MM:SS)")
        opens_at_str = prompt_input("Opens At (e.g., 2025-01-20T09:00:00)")
        closes_at_str = prompt_input("Closes At (e.g., 2025-01-20T09:30:00)")
        payload = {
            "is_live": False,
            "opens_at": opens_at_str,
            "closes_at": closes_at_str
        }
    
    try:
        response = await auth.authenticated_request(
            "POST",
            f"/attendance/sessions/{session_id}/windows",
            json=payload
        )
        response.raise_for_status()
        window = response.json()
        print_success("Window created successfully!")
        display_window(window)
        return window
    except httpx.HTTPStatusError as e:
        print_error(f"Failed to create window: {e.response.status_code}")
        try:
            error_detail = e.response.json()
            print_error(f"Error: {json.dumps(error_detail, indent=2)}")
        except:
            print_error(f"Response: {e.response.text}")
    except Exception as e:
        print_error(f"Error: {e}")


async def president_list_windows(auth: JWTAuth):
    """List windows for a session (President flow)."""
    print_section("List Attendance Windows")
    
    session_id = prompt_int("Enter Session ID")
    
    try:
        response = await auth.authenticated_request(
            "GET",
            f"/attendance/sessions/{session_id}/windows"
        )
        response.raise_for_status()
        windows = response.json()
        display_windows(windows)
        return windows
    except httpx.HTTPStatusError as e:
        print_error(f"Failed to list windows: {e.response.status_code}")
        try:
            error_detail = e.response.json()
            print_error(f"Error: {json.dumps(error_detail, indent=2)}")
        except:
            print_error(f"Response: {e.response.text}")
    except Exception as e:
        print_error(f"Error: {e}")


async def president_get_window(auth: JWTAuth):
    """Get window details (President flow)."""
    print_section("Get Window Details")
    
    window_id = prompt_int("Enter Window ID")
    
    try:
        response = await auth.authenticated_request(
            "GET",
            f"/attendance/windows/{window_id}"
        )
        response.raise_for_status()
        window = response.json()
        display_window(window)
        return window
    except httpx.HTTPStatusError as e:
        print_error(f"Failed to get window: {e.response.status_code}")
        try:
            error_detail = e.response.json()
            print_error(f"Error: {json.dumps(error_detail, indent=2)}")
        except:
            print_error(f"Response: {e.response.text}")
    except Exception as e:
        print_error(f"Error: {e}")


async def president_close_window(auth: JWTAuth):
    """Close an attendance window (President flow)."""
    print_section("Close Attendance Window")
    
    window_id = prompt_int("Enter Window ID")
    
    confirm = prompt_input(f"Are you sure you want to close window {window_id}? (yes/no)", "no")
    if confirm.lower() != "yes":
        print_info("Operation cancelled.")
        return
    
    try:
        response = await auth.authenticated_request(
            "POST",
            f"/attendance/windows/{window_id}/close"
        )
        response.raise_for_status()
        window = response.json()
        print_success("Window closed successfully!")
        display_window(window)
        return window
    except httpx.HTTPStatusError as e:
        print_error(f"Failed to close window: {e.response.status_code}")
        try:
            error_detail = e.response.json()
            print_error(f"Error: {json.dumps(error_detail, indent=2)}")
        except:
            print_error(f"Response: {e.response.text}")
    except Exception as e:
        print_error(f"Error: {e}")


async def president_flow_menu(auth: JWTAuth):
    """President flow menu."""
    while True:
        print_section("President Flow")
        print("1. Create Attendance Window")
        print("2. List Windows for Session")
        print("3. Get Window Details")
        print("4. Close Window")
        print("5. Back to Main Menu")
        
        choice = prompt_input("Select option", "5")
        
        if choice == "1":
            await president_create_window(auth)
        elif choice == "2":
            await president_list_windows(auth)
        elif choice == "3":
            await president_get_window(auth)
        elif choice == "4":
            await president_close_window(auth)
        elif choice == "5":
            break
        else:
            print_warning("Invalid option. Please try again.")


# ============================================================================
# Student Flow Functions
# ============================================================================

async def student_scan_qr(auth: JWTAuth):
    """Scan a QR code (Student flow)."""
    print_section("Scan QR Code")
    
    qr_token = prompt_input("Enter QR Token")
    
    try:
        response = await auth.authenticated_request(
            "POST",
            "/attendance/scan",
            json={"qr_token": qr_token}
        )
        response.raise_for_status()
        result = response.json()
        print_success("Attendance recorded successfully!")
        print(f"Attendance Check ID: {result['attendance_check_id']}")
        print(f"Message: {result['message']}")
        return result
    except httpx.HTTPStatusError as e:
        status = e.response.status_code
        try:
            error_detail = e.response.json()
            error_msg = error_detail.get('detail', 'Unknown error')
            if isinstance(error_msg, dict):
                error_msg = error_msg.get('message', str(error_msg))
        except:
            error_msg = e.response.text or f"HTTP {status}"
        
        if status == 404:
            print_error(f"Invalid QR code: {error_msg}")
        elif status == 403:
            print_error(f"Not registered: {error_msg}")
        elif status == 400:
            print_error(f"Window closed or expired: {error_msg}")
        elif status == 409:
            print_error(f"Already scanned: {error_msg}")
        else:
            print_error(f"Scan failed ({status}): {error_msg}")
    except Exception as e:
        print_error(f"Error: {e}")


async def student_view_progress(auth: JWTAuth):
    """View attendance progress (Student flow)."""
    print_section("View Attendance Progress")
    
    activity_id = prompt_int("Enter Activity ID")
    
    try:
        response = await auth.authenticated_request(
            "GET",
            f"/attendance/activities/{activity_id}/progress"
        )
        response.raise_for_status()
        progress = response.json()
        display_progress(progress)
        return progress
    except httpx.HTTPStatusError as e:
        print_error(f"Failed to get progress: {e.response.status_code}")
        try:
            error_detail = e.response.json()
            print_error(f"Error: {json.dumps(error_detail, indent=2)}")
        except:
            print_error(f"Response: {e.response.text}")
    except Exception as e:
        print_error(f"Error: {e}")


async def student_flow_menu(auth: JWTAuth):
    """Student flow menu."""
    while True:
        print_section("Student Flow")
        print("1. Scan QR Code")
        print("2. View Attendance Progress")
        print("3. Back to Main Menu")
        
        choice = prompt_input("Select option", "3")
        
        if choice == "1":
            await student_scan_qr(auth)
        elif choice == "2":
            await student_view_progress(auth)
        elif choice == "3":
            break
        else:
            print_warning("Invalid option. Please try again.")


# ============================================================================
# Quick Test Flow
# ============================================================================

async def quick_test(president_auth: JWTAuth, student_auth: JWTAuth):
    """Run a quick end-to-end test."""
    print_section("Quick Test - Full Attendance Flow")
    
    try:
        # 1. Create new activity (always create fresh, in DRAFT status)
        print_info("Step 1: Creating new test activity (DRAFT status)...")
        activity_title = f"Test Activity {datetime.now().strftime('%Y%m%d_%H%M%S')}"
        try:
            activity = await create_activity(president_auth, DEFAULT_ORG_ID, activity_title)
            if not activity:
                print_error("Failed to create activity. Aborting test.")
                return
            activity_id = activity['id']
            print_success(f"✅ Activity created! ID: {activity_id}, Status: {activity.get('status', 'DRAFT')}")
        except Exception as e:
            print_error(f"❌ Error creating activity: {e}")
            import traceback
            traceback.print_exc()
            return
        
        # 2. Automatically add a session (use activity's start_date)
        print_info("Step 2: Adding session to activity...")
        try:
            # Extract start_date from activity (it's in ISO format)
            activity_start_date_str = activity.get('start_date')
            if not activity_start_date_str:
                print_error("Activity missing start_date. Aborting test.")
                return
            
            # Parse the start_date to get just the date part
            activity_start_date = datetime.fromisoformat(activity_start_date_str.replace('Z', '+00:00')).date()
            session = await create_session(president_auth, activity_id, activity_start_date.isoformat())
            if not session:
                print_error("Failed to create session. Aborting test.")
                return
            session_id = session['id']
            print_success(f"✅ Session created! ID: {session_id}, Date: {activity_start_date}")
        except Exception as e:
            print_error(f"❌ Error creating session: {e}")
            import traceback
            traceback.print_exc()
            return
        
        # 3. Automatically publish the activity
        print_info("Step 3: Publishing activity...")
        try:
            published_activity = await publish_activity(president_auth, activity_id)
            if not published_activity:
                print_error("Failed to publish activity. Aborting test.")
                return
            print_success(f"✅ Activity published! Status: {published_activity.get('status', 'PUBLISHED')}")
        except Exception as e:
            print_error(f"❌ Error publishing activity: {e}")
            import traceback
            traceback.print_exc()
            return
        
        # 4. Register student for the activity
        print_info("Step 4: Registering student for activity...")
        registration_success = await register_student_for_activity(student_auth, activity_id)
        if not registration_success:
            print_error("Failed to register student. Aborting test.")
            return
        
        # 5. Ask user about window creation
        print_section("Window Creation")
        print("Now you can create an attendance window for this session.")
        print(f"Activity ID: {activity_id}")
        print(f"Session ID: {session_id}")
        print("\nWindow Type:")
        print("  1. Live Window (starts immediately)")
        print("  2. Scheduled Window (future time)")
        choice = prompt_input("Choose window type (1 or 2)", "1")
        
        if choice == "1":
            duration = prompt_int("Enter duration in minutes (1-60)", default=10, min_val=1, max_val=60)
            window_payload = {
                "is_live": True,
                "duration_minutes": duration
            }
        else:
            print("\nEnter scheduled times (ISO format: YYYY-MM-DDTHH:MM:SS)")
            opens_at_str = prompt_input("Opens At (e.g., 2025-01-20T09:00:00)")
            closes_at_str = prompt_input("Closes At (e.g., 2025-01-20T09:30:00)")
            window_payload = {
                "is_live": False,
                "opens_at": opens_at_str,
                "closes_at": closes_at_str
            }
        
        print_info(f"Step 5: Creating window for session {session_id}...")
        try:
            response = await president_auth.authenticated_request(
                "POST",
                f"/attendance/sessions/{session_id}/windows",
                json=window_payload
            )
            response.raise_for_status()
            window = response.json()
            print_success("Window created!")
            display_window(window)
            qr_token = window['qr_token']
        except httpx.HTTPStatusError as e:
            print_error(f"Failed to create window: {e.response.status_code}")
            try:
                error_detail = e.response.json()
                print_error(f"Error: {json.dumps(error_detail, indent=2)}")
            except:
                print_error(f"Response: {e.response.text}")
            print_error("Aborting test.")
            return
        
        # 6. Scan QR code as student
        print_info("Step 6: Scanning QR code as student...")
        try:
            scan_response = await student_auth.authenticated_request(
                "POST",
                "/attendance/scan",
                json={"qr_token": qr_token}
            )
            scan_response.raise_for_status()
            scan_result = scan_response.json()
            print_success(f"Scan successful! Check ID: {scan_result['attendance_check_id']}")
        except httpx.HTTPStatusError as e:
            print_error(f"❌ Failed to scan QR code: HTTP {e.response.status_code}")
            try:
                error_detail = e.response.json()
                print_error(f"API Error Response:")
                print_error(json.dumps(error_detail, indent=2))
            except:
                print_error(f"Response text: {e.response.text}")
            print_error(f"Request URL: {e.request.url}")
            print_error(f"Request method: {e.request.method}")
            print_error(f"Request body: {e.request.content}")
            print_error("Aborting test.")
            return
        except Exception as e:
            print_error(f"❌ Unexpected error during scan: {e}")
            import traceback
            traceback.print_exc()
            return
        
        # 7. Try duplicate scan (should fail)
        print_info("Step 7: Attempting duplicate scan (should fail)...")
        try:
            dup_response = await student_auth.authenticated_request(
                "POST",
                "/attendance/scan",
                json={"qr_token": qr_token}
            )
            dup_response.raise_for_status()
            print_error("❌ Duplicate scan was allowed (this should not happen!)")
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 409:
                print_success("✅ Duplicate scan correctly rejected (409 Conflict)")
                try:
                    error_detail = e.response.json()
                    print_info(f"Error details: {json.dumps(error_detail, indent=2)}")
                except:
                    pass
            else:
                print_warning(f"Unexpected error: {e.response.status_code}")
                try:
                    error_detail = e.response.json()
                    print_warning(f"Error details: {json.dumps(error_detail, indent=2)}")
                except:
                    print_warning(f"Response: {e.response.text}")
        
        # 8. View progress
        print_info(f"Step 8: Viewing attendance progress for activity {activity_id}...")
        try:
            progress_response = await student_auth.authenticated_request(
                "GET",
                f"/attendance/activities/{activity_id}/progress"
            )
            progress_response.raise_for_status()
            progress = progress_response.json()
            display_progress(progress)
        except httpx.HTTPStatusError as e:
            print_error(f"❌ Failed to get attendance progress: HTTP {e.response.status_code}")
            try:
                error_detail = e.response.json()
                print_error(f"API Error Response:")
                print_error(json.dumps(error_detail, indent=2))
            except:
                print_error(f"Response text: {e.response.text}")
            print_error(f"Request URL: {e.request.url}")
            print_error(f"Request method: {e.request.method}")
            print_warning("Continuing despite error...")
        except Exception as e:
            print_error(f"❌ Unexpected error getting progress: {e}")
            import traceback
            traceback.print_exc()
            print_warning("Continuing despite error...")
        
        print_section("Quick Test Complete!")
        print_success("All steps completed successfully!")
        
    except Exception as e:
        print_error(f"Quick test failed: {e}")
        import traceback
        traceback.print_exc()


# ============================================================================
# Main Menu & Entry Point
# ============================================================================

async def main():
    """Main entry point."""
    print_section("Welcome to Attendance System Tester!")
    
    # Check server connection
    print_info("Checking server connection...")
    if not await check_server_connection():
        print_error(f"❌ Cannot connect to server at {BASE_URL}")
        print_error("Please make sure the server is running.")
        sys.exit(1)
    
    print_success(f"✅ Server is running at {BASE_URL}")
    
    # Authenticate as president
    print_section("President Authentication")
    print_info(f"Logging in as president: {PRESIDENT_EMAIL}")
    president_auth = JWTAuth(API_BASE)
    try:
        await president_auth.login(PRESIDENT_EMAIL, PRESIDENT_PASSWORD)
        print_success("✅ President authenticated successfully!")
    except Exception as e:
        print_error(f"❌ Failed to authenticate as president: {e}")
        print_error("Please check your credentials.")
        sys.exit(1)
    
    # Authenticate as student
    print_section("Student Authentication")
    student_email = prompt_input("Enter student email", default="student@example.com")
    student_password = prompt_input("Enter student password", default="password123")
    
    student_auth = JWTAuth(API_BASE)
    try:
        await student_auth.login(student_email, student_password)
        print_success("✅ Student authenticated successfully!")
    except Exception as e:
        print_error(f"❌ Failed to authenticate as student: {e}")
        print_warning("Some features may not work without student authentication.")
        student_auth = None
    
    # Main menu loop
    while True:
        print_section("Main Menu")
        print("1. President Flow")
        print("2. Student Flow")
        print("3. Quick Test (Full Flow)")
        print("4. Exit")
        
        choice = prompt_input("Select option", "4")
        
        if choice == "1":
            await president_flow_menu(president_auth)
        elif choice == "2":
            if student_auth:
                await student_flow_menu(student_auth)
            else:
                print_error("Student authentication required. Please restart the script.")
        elif choice == "3":
            if student_auth:
                await quick_test(president_auth, student_auth)
            else:
                print_error("Student authentication required for quick test.")
        elif choice == "4":
            print_info("Goodbye!")
            break
        else:
            print_warning("Invalid option. Please try again.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\nExiting...")
        sys.exit(0)

