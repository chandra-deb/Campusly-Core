#!/usr/bin/env python
"""
Quick test script for the new window attendance stats endpoint.
"""
import asyncio
import httpx
from datetime import datetime


async def test_window_stats():
    """Test the new attendance stats endpoint."""
    
    # From the load test output, we know:
    # - Activity ID: 85
    # - Window with token: 1Fv31OdvBZwrvINVXtGUO6PZaHWEfDgv3lYR5Cv4zj4
    # - 150 students registered
    # - All 150 scanned
    
    base_url = "http://localhost:8000/api"
    
    # First, login as the president
    print("🔐 Logging in as president...")
    async with httpx.AsyncClient() as client:
        login_response = await client.post(
            f"{base_url}/auth/login",
            json={
                "email": "loadtest_president@university.edu",
                "password": "password123"
            }
        )
        
        if login_response.status_code != 200:
            print(f"❌ Login failed: {login_response.status_code}")
            print(login_response.text)
            return
        
        token = login_response.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        
        print(f"✅ Logged in successfully")
        
        # Find the window ID - we need to query from a session
        # Let's try to get windows for session 83 (from load test)
        print("\n📋 Getting session windows...")
        session_response = await client.get(
            f"{base_url}/attendance/sessions/83/windows",
            headers=headers
        )
        
        if session_response.status_code != 200:
            print(f"❌ Failed to get windows: {session_response.status_code}")
            print(session_response.text)
            return
        
        windows = session_response.json()
        if not windows:
            print("❌ No windows found")
            return
        
        window = windows[0]
        window_id = window["id"]
        activity_id = 85  # From load test
        
        print(f"✅ Found window {window_id} for activity {activity_id}")
        
        # Now test the new stats endpoint
        print(f"\n🎯 Testing stats endpoint: GET /attendance/activities/{activity_id}/windows/{window_id}/stats")
        
        stats_response = await client.get(
            f"{base_url}/attendance/activities/{activity_id}/windows/{window_id}/stats",
            headers=headers
        )
        
        if stats_response.status_code != 200:
            print(f"❌ Stats request failed: {stats_response.status_code}")
            print(stats_response.text)
            return
        
        stats = stats_response.json()
        
        print("\n" + "=" * 60)
        print("📊 WINDOW ATTENDANCE STATISTICS")
        print("=" * 60)
        
        print(f"\n🪟 Window Information:")
        print(f"   Window ID: {stats['window_id']}")
        print(f"   Window Number: {stats['window_number']}")
        print(f"   Opens: {stats['opens_at']}")
        print(f"   Closes: {stats['closes_at']}")
        print(f"   Is Active: {stats['is_active']}")
        print(f"   Is Expired: {stats['is_expired']}")
        
        print(f"\n📚 Activity Context:")
        print(f"   Activity: {stats['activity_name']} (ID: {stats['activity_id']})")
        print(f"   Session: {stats['session_number']}")
        
        print(f"\n📈 Statistics:")
        print(f"   Total Registered: {stats['total_registered']}")
        print(f"   Total Scanned: {stats['total_scanned']}")
        scan_rate = (stats['total_scanned'] / stats['total_registered'] * 100) if stats['total_registered'] > 0 else 0
        print(f"   Scan Rate: {scan_rate:.1f}%")
        
        print(f"\n👥 Student Details:")
        students = stats['students']
        print(f"   Total students in list: {len(students)}")
        
        # Show first 5 students
        print(f"\n   First 5 students:")
        for i, student in enumerate(students[:5], 1):
            status = "✅ Scanned" if student['scanned'] else "⏳ Not scanned"
            time_str = f" at {student['scanned_at']}" if student['scanned_at'] else ""
            print(f"   {i}. {student['name']} ({student['student_number']}) - {status}{time_str}")
        
        # Count scanned vs not scanned
        scanned_count = sum(1 for s in students if s['scanned'])
        not_scanned_count = len(students) - scanned_count
        
        print(f"\n   Breakdown:")
        print(f"   ✅ Scanned: {scanned_count}")
        print(f"   ⏳ Not scanned: {not_scanned_count}")
        
        print("\n" + "=" * 60)
        print("✅ TEST PASSED - Endpoint works correctly!")
        print("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_window_stats())
