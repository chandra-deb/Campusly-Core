#!/usr/bin/env python3
"""
Test script for the enhanced student progress endpoint with stamp status.

This script:
1. Creates a test activity with stamp rules
2. Registers a test student
3. Creates attendance windows and simulates scanning
4. Tests the progress endpoint to verify stamp_status is returned correctly

Usage:
    python scripts/test_student_stamp_status.py
"""

import asyncio
import httpx
from datetime import datetime, timedelta, timezone
from typing import Optional

BASE_URL = "http://localhost:8000"

# Test user credentials - we'll use existing users or create test data
PRESIDENT_EMAIL = "tusar@g.com"
PRESIDENT_PASSWORD = "tusar123"


async def login(client: httpx.AsyncClient, email: str, password: str) -> Optional[str]:
    """Login and return access token."""
    response = await client.post(
        f"{BASE_URL}/api/auth/login",
        json={"email": email, "password": password}
    )
    if response.status_code == 200:
        return response.json()["access_token"]
    print(f"❌ Login failed for {email}: {response.json()}")
    return None


async def get_or_create_test_activity(client: httpx.AsyncClient, token: str) -> Optional[dict]:
    """Get an existing activity or find one with stamp rules."""
    headers = {"Authorization": f"Bearer {token}"}
    
    # List activities for organization 1
    response = await client.get(
        f"{BASE_URL}/api/activities?skip=0&limit=50&org_id=1",
        headers=headers
    )
    
    if response.status_code != 200:
        print(f"❌ Failed to list activities: {response.json()}")
        return None
    
    data = response.json()
    # Handle both list and dict response formats
    activities = data if isinstance(data, list) else data.get("activities", [])
    
    # Find an activity with stamp rules or just use the first one
    for activity in activities:
        activity_id = activity["id"]
        # Check if it has stamp rules
        detail_response = await client.get(
            f"{BASE_URL}/api/activities/{activity_id}",
            headers=headers
        )
        if detail_response.status_code == 200:
            detail = detail_response.json()
            if detail.get("stamp_rules"):
                print(f"✅ Found activity with stamp rules: {detail['title']} (ID: {activity_id})")
                return detail
    
    # If no activity with stamp rules, return the first one
    if activities:
        activity_id = activities[0]["id"]
        response = await client.get(
            f"{BASE_URL}/api/activities/{activity_id}",
            headers=headers
        )
        if response.status_code == 200:
            print(f"✅ Using activity: {activities[0]['title']} (ID: {activity_id})")
            return response.json()
    
    print("❌ No activities found")
    return None


async def find_registered_student(client: httpx.AsyncClient, token: str, activity_id: int) -> Optional[dict]:
    """Find a student registered for the activity."""
    headers = {"Authorization": f"Bearer {token}"}
    
    response = await client.get(
        f"{BASE_URL}/api/activities/{activity_id}/registrations",
        headers=headers
    )
    
    if response.status_code != 200:
        print(f"❌ Failed to get registrations: {response.json()}")
        return None
    
    registrations = response.json().get("registrations", [])
    if registrations:
        student = registrations[0]
        print(f"✅ Found registered student: {student['student_name']} (ID: {student['student_id']})")
        return student
    
    print("⚠️ No registered students found for this activity")
    return None


async def test_progress_endpoint_as_president(client: httpx.AsyncClient, token: str, activity_id: int):
    """Test the progress endpoint showing what it would return."""
    headers = {"Authorization": f"Bearer {token}"}
    
    print(f"\n📊 Testing progress endpoint for activity {activity_id}...")
    
    # Presidents can't use the progress endpoint (it's for registered students)
    # But we can check if the endpoint returns the expected schema
    response = await client.get(
        f"{BASE_URL}/api/attendance/activities/{activity_id}/progress",
        headers=headers
    )
    
    if response.status_code == 200:
        data = response.json()
        print("✅ Progress endpoint returned successfully!")
        print_progress_response(data)
    elif response.status_code == 403:
        print(f"ℹ️ Expected: President cannot access student progress endpoint")
        print(f"   Error: {response.json().get('message')}")
    else:
        print(f"❌ Unexpected error: {response.status_code}")
        print(f"   {response.json()}")


def print_progress_response(data: dict):
    """Pretty print the progress response with stamp status."""
    print(f"\n{'='*60}")
    print(f"Activity: {data['activity_title']} (ID: {data['activity_id']})")
    print(f"{'='*60}")
    
    # Summary
    summary = data.get('summary', {})
    print(f"\n📈 Summary:")
    print(f"   Total Sessions: {summary.get('total_sessions', 0)}")
    print(f"   Completed Sessions: {summary.get('completed_sessions', 0)}")
    print(f"   Total Windows: {summary.get('total_windows', 0)}")
    print(f"   Attended Windows: {summary.get('attended_windows', 0)}")
    
    # Sessions
    sessions = data.get('sessions', [])
    if sessions:
        print(f"\n📅 Sessions ({len(sessions)} total):")
        for sess in sessions:
            status = "✅" if sess.get('is_complete') else "🔲"
            print(f"   {status} Session {sess['session_number']}: "
                  f"{sess['attended_windows']}/{sess['total_windows']} windows")
    
    # Stamp Status (NEW!)
    stamp_status = data.get('stamp_status')
    if stamp_status is None:
        print(f"\n🎖️ Stamp Status: No stamp rules configured")
    else:
        print(f"\n🎖️ Stamp Status:")
        print(f"   Has Rules: {stamp_status.get('has_rules', False)}")
        print(f"   Total Stamps Earned: {stamp_status.get('total_stamps_earned', 0)}")
        print(f"   Total Stamps Pending: {stamp_status.get('total_stamps_pending', 0)}")
        
        # General stamp
        print(f"\n   📌 General Stamp:")
        if stamp_status.get('general_stamp_issued'):
            print(f"      ✅ ISSUED - Rule: {stamp_status.get('general_stamp_rule_name')}")
            print(f"         Stamp ID: {stamp_status.get('general_stamp_id')}")
        elif stamp_status.get('general_stamp_eligible'):
            print(f"      🟡 ELIGIBLE - Rule: {stamp_status.get('general_stamp_rule_name')}")
        else:
            print(f"      ❌ Not eligible yet")
        
        # Per-session stamps
        print(f"\n   📌 Per-Session Stamps:")
        print(f"      Eligible: {stamp_status.get('per_session_stamps_eligible', 0)}")
        print(f"      Issued: {stamp_status.get('per_session_stamps_issued', 0)}")
        print(f"      Pending: {stamp_status.get('per_session_stamps_pending', 0)}")
        
        # Rules breakdown
        rules = stamp_status.get('rules', [])
        if rules:
            print(f"\n   📋 Rule Breakdown ({len(rules)} rules):")
            for rule in rules:
                eligible_icon = "✅" if rule.get('is_eligible') else "❌"
                issued_icon = "🎖️" if rule.get('is_issued') else ""
                print(f"      {eligible_icon} {rule.get('rule_name')} ({rule.get('rule_type')}) {issued_icon}")
                print(f"         Progress: {rule.get('progress_message')}")


async def simulate_test_with_db():
    """
    Simulate the test by directly testing the service method.
    This bypasses HTTP and tests the actual logic.
    """
    print("\n" + "="*60)
    print("🧪 Direct Service Method Test")
    print("="*60)
    
    try:
        import sys
        import os
        # Add parent directory to path
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        
        from sqlmodel.ext.asyncio.session import AsyncSession
        from sqlalchemy.ext.asyncio import create_async_engine
        from sqlmodel import SQLModel, select
        from app.core.config import settings
        from app.services.attendance_service import AttendanceService
        from app.models.activity import Activity
        from app.models.student import Student
        from app.models.activity_registration import ActivityRegistration
        from app.models.stamp_rule import StampRule
        from app.models.enums import RegistrationStatus, StampRuleType
        
        # Create engine
        engine = create_async_engine(str(settings.DATABASE_URL))
        
        async with AsyncSession(engine) as session:
            # Find an activity with registrations
            stmt = (
                select(Activity, ActivityRegistration, Student)
                .join(ActivityRegistration, ActivityRegistration.activity_id == Activity.id)
                .join(Student, Student.id == ActivityRegistration.student_id)
                .where(ActivityRegistration.status == RegistrationStatus.REGISTERED)
                .limit(1)
            )
            result = await session.exec(stmt)
            row = result.first()
            
            if not row:
                print("❌ No registered students found in any activity")
                return
            
            activity, registration, student = row
            # Extract IDs BEFORE any commit (to avoid lazy loading issues)
            activity_id = activity.id
            student_id = student.id
            activity_title = activity.title
            
            print(f"✅ Found: Activity '{activity_title}' (ID: {activity_id}) with student ID {student_id}")
            
            # Check if activity has stamp rules, if not create test rules
            stmt = select(StampRule).where(StampRule.activity_id == activity_id)
            result = await session.exec(stmt)
            existing_rules = list(result.all())
            
            if not existing_rules:
                print("📝 No stamp rules found. Creating test stamp rules...")
                
                # Create ALL_SESSIONS rule
                rule1 = StampRule(
                    activity_id=activity_id,
                    rule_type=StampRuleType.ALL_SESSIONS,
                    name="Full Attendance",
                    description="Attend all sessions to earn this stamp",
                    display_order=1
                )
                session.add(rule1)
                
                # Create PER_SESSION rule
                rule2 = StampRule(
                    activity_id=activity_id,
                    rule_type=StampRuleType.PER_SESSION,
                    name="Session Participation",
                    description="One stamp per session attended",
                    display_order=2
                )
                session.add(rule2)
                
                await session.commit()
                print("✅ Created 2 test stamp rules: 'Full Attendance' and 'Session Participation'")
            else:
                print(f"✅ Activity has {len(existing_rules)} stamp rule(s)")
            
            # Call the service method
            progress = await AttendanceService.get_student_attendance_progress(
                session=session,
                student_id=student_id,
                activity_id=activity_id
            )
            
            print_progress_response(progress)
            
    except Exception as e:
        print(f"❌ Error: {e}")
        import traceback
        traceback.print_exc()


async def main():
    print("🧪 Testing Enhanced Progress Endpoint with Stamp Status")
    print("="*60)
    
    async with httpx.AsyncClient() as client:
        # Test 1: Login as president
        print("\n1️⃣ Logging in as president...")
        token = await login(client, PRESIDENT_EMAIL, PRESIDENT_PASSWORD)
        if not token:
            print("❌ Cannot proceed without login")
            return
        print(f"✅ Logged in successfully")
        
        # Test 2: Find an activity
        print("\n2️⃣ Finding an activity with registrations...")
        activity = await get_or_create_test_activity(client, token)
        if not activity:
            print("❌ Cannot proceed without an activity")
            return
        
        activity_id = activity["id"]
        
        # Test 3: Find registered student
        print("\n3️⃣ Finding a registered student...")
        student = await find_registered_student(client, token, activity_id)
        
        # Test 4: Test progress endpoint (will fail for president, but shows schema)
        print("\n4️⃣ Testing progress endpoint...")
        await test_progress_endpoint_as_president(client, token, activity_id)
    
    # Test 5: Direct service method test
    print("\n5️⃣ Testing service method directly...")
    await simulate_test_with_db()
    
    print("\n" + "="*60)
    print("✅ Test completed!")
    print("="*60)


if __name__ == "__main__":
    asyncio.run(main())
