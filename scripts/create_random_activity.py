import asyncio
import argparse
import random
import string
from datetime import datetime, timedelta, timezone
import httpx
import sys

# Enum values from app/models/enums.py
ACTIVITY_TYPES = ["GENERAL", "COMPETITION", "WORKSHOP", "SEMINAR", "VOLUNTEER"]

def generate_random_string(length=8):
    return ''.join(random.choices(string.ascii_letters + string.digits, k=length))

async def create_random_activity(api_url, username, password, org_id, max_participants=None, waitlist_max=None):
    async with httpx.AsyncClient() as client:
        # Login to get JWT token
        print(f"Logging in as {username}...")
        try:
            login_response = await client.post(
                f"{api_url}/auth/login",
                json={"email": username, "password": password}
            )
            login_response.raise_for_status()
            tokens = login_response.json()
            access_token = tokens["access_token"]
            print("✅ Login successful")
        except httpx.HTTPStatusError as e:
            print(f"❌ Login failed: {e.response.text}")
            return
        except Exception as e:
            print(f"❌ Login error: {e}")
            return
        
        # Auth headers with Bearer token
        headers = {"Authorization": f"Bearer {access_token}"}
        
        # 1. Prepare Activity Data
        now = datetime.now(timezone.utc)
        tomorrow = now + timedelta(days=1)
        
        start_date = tomorrow.replace(hour=9, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
        end_date = tomorrow.replace(hour=17, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
        
        # Registration opens in 5 seconds and closes in 3 minutes
        reg_open = now + timedelta(seconds=5)
        reg_close = now + timedelta(minutes=3)
        
        activity_type = random.choice(ACTIVITY_TYPES)
        title = f"Random Activity {generate_random_string()}"
        
        payload = {
            "org_id": org_id,
            "title": title,
            "description": f"This is a randomly generated {activity_type.lower()} activity.",
            "location": "Campus Center",
            "category": "General",
            "type": activity_type,
            "max_participants": max_participants,
            "has_waitlist": True,
            "waitlist_max": waitlist_max,
            "registration_open": reg_open.isoformat(),
            "registration_close": reg_close.isoformat(),
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat()
        }
        
        print(f"Creating activity '{title}'...")
        try:
            response = await client.post(
                f"{api_url}/activities",
                json=payload,
                headers=headers
            )
            response.raise_for_status()
            activity = response.json()
            activity_id = activity["id"]
            print(f"✅ Activity created! ID: {activity_id}")
        except httpx.HTTPStatusError as e:
            print(f"❌ Failed to create activity: {e.response.text}")
            return
        except Exception as e:
            print(f"❌ An error occurred: {e}")
            return

        # 2. Add Session
        session_payload = {
            "session_date": start_date.date().isoformat(),
            "start_time": start_date.isoformat(),
            "end_time": end_date.isoformat()
        }
        
        print(f"Adding session for {session_payload['session_date']}...")
        try:
            response = await client.post(
                f"{api_url}/activities/{activity_id}/sessions",
                json=session_payload,
                headers=headers
            )
            response.raise_for_status()
            print("✅ Session added!")
        except httpx.HTTPStatusError as e:
            print(f"❌ Failed to add session: {e.response.text}")
            return

        # 3. Publish Activity
        print("Publishing activity...")
        try:
            response = await client.patch(
                f"{api_url}/activities/{activity_id}/publish",
                headers=headers
            )
            response.raise_for_status()
            print("✅ Activity published!")
        except httpx.HTTPStatusError as e:
            print(f"❌ Failed to publish activity: {e.response.text}")
            return
            
        print("\nSummary:")
        print(f"Activity ID: {activity_id}")
        print(f"Title: {title}")
        print(f"Type: {activity_type}")
        print(f"Max Participants: {max_participants if max_participants is not None else 'Unlimited'}")
        print(f"Waitlist Max: {waitlist_max if waitlist_max is not None else 'Unlimited'}")
        print(f"Registration Opens: {reg_open.isoformat()}")
        print(f"Registration Closes: {reg_close.isoformat()}")
        print(f"Start Date: {start_date.isoformat()}")
        print(f"End Date: {end_date.isoformat()}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create a random activity via API")
    parser.add_argument("--url", help="API Base URL (default: http://localhost:8000/api)")
    parser.add_argument("--user", help="President Username (Email)")
    parser.add_argument("--password", help="President Password")
    parser.add_argument("--org-id", type=int, help="Organization ID")
    parser.add_argument("--max-participants", type=str, help="Max participants (or 'infinity')")
    parser.add_argument("--waitlist-max", type=str, help="Waitlist max (or 'infinity')")
    
    args = parser.parse_args()
    
    # Default values
    DEFAULT_URL = "http://localhost:8000/api"
    DEFAULT_USER = "bhj@example.com"
    DEFAULT_PASSWORD = "tusar123"
    DEFAULT_ORG_ID = 2

    print("--- 🎲 Create Random Activity Script ---")

    # Resolve values (CLI arg > Input > Default)
    
    # URL (Hidden/Fixed)
    url = DEFAULT_URL

    # User
    if args.user:
        user = args.user
    else:
        user = input(f"President Username (Email) [{DEFAULT_USER}]: ").strip() or DEFAULT_USER

    # Password
    if args.password:
        password = args.password
    else:
        password = input(f"President Password [{DEFAULT_PASSWORD}]: ").strip() or DEFAULT_PASSWORD

    # Org ID
    if args.org_id:
        org_id = args.org_id
    else:
        org_id_input = input(f"Organization ID [{DEFAULT_ORG_ID}]: ").strip() or str(DEFAULT_ORG_ID)
        try:
            org_id = int(org_id_input)
        except ValueError:
            print("❌ Invalid Organization ID. Using default.")
            org_id = DEFAULT_ORG_ID

    # Max Participants
    if args.max_participants:
        max_p_input = args.max_participants
    else:
        max_p_input = input(f"Max Participants [infinity]: ").strip()
    
    if not max_p_input or max_p_input.lower() == "infinity":
        max_participants = None
    else:
        try:
            max_participants = int(max_p_input)
        except ValueError:
            print("❌ Invalid Max Participants. Using infinity.")
            max_participants = None

    # Waitlist Max
    if args.waitlist_max:
        wait_max_input = args.waitlist_max
    else:
        wait_max_input = input(f"Waitlist Max [infinity]: ").strip()
    
    if not wait_max_input or wait_max_input.lower() == "infinity":
        waitlist_max = None
    else:
        try:
            waitlist_max = int(wait_max_input)
        except ValueError:
            print("❌ Invalid Waitlist Max. Using infinity.")
            waitlist_max = None
    
    print(f"\n🚀 Starting with: User={user}, OrgID={org_id}, MaxP={max_participants}, WaitMax={waitlist_max}\n")
    
    asyncio.run(create_random_activity(url, user, password, org_id, max_participants, waitlist_max))
