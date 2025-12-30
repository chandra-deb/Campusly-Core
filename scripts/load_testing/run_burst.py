
import asyncio
import json
import time
import httpx
import sys
import argparse
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

import subprocess

# Constants
API_URL = "http://localhost:8000/api"
TOKEN_FILE = "scripts/load_testing/tokens.json"

def get_setup_data():
    """Run setup_env.py and parse the JSON output."""
    print("Running environment setup...")
    result = subprocess.run(
        ["uv", "run", "scripts/load_testing/setup_env.py"],
        capture_output=True,
        text=True
    )
    if result.returncode != 0:
        print("Setup failed:")
        print(result.stderr)
        return None
    
    # Parse output after the delimiter
    lines = result.stdout.splitlines()
    json_str = ""
    found = False
    for line in lines:
        if found:
            json_str = line
            break
        if line == "---SETUP_OUTPUT---":
            found = True
            
    if not json_str:
        print("Could not find setup output JSON.")
        print(result.stdout)
        return None
        
    return json.loads(json_str)

async def create_test_activity(setup_data, capacity=50):
    """Create a fresh activity for the load test."""
    print(f"Creating fresh activity with capacity {capacity} for load test...")
    
    token = setup_data["token"]
    org_id = setup_data["org_id"]
    headers = {"Authorization": f"Bearer {token}"}
    
    async with httpx.AsyncClient() as client:
        # Create Activity
        activity_data = {
            "org_id": org_id,
            "title": f"Load Test Burst {int(time.time())}",
            "description": "High-concurrency burst registration test",
            "location": "Virtual",
            "category": "Tech",
            "type": "WORKSHOP",
            "max_participants": capacity,
            "has_waitlist": True,
            "waitlist_max": 1000,     # Plenty of waitlist spots
            "registration_open": (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))),
            "registration_close": (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))),
            "start_date": (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 86400))),
            "end_date": (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 90000)))
        }
        
        resp = await client.post(f"{API_URL}/activities", json=activity_data, headers=headers)
        if resp.status_code != 201:
            print(f"Failed to create activity: {resp.status_code} {resp.text}")
            return None
        
        activity_id = resp.json()["id"]
        
        # Add Session
        session_data = {
            "session_date": time.strftime("%Y-%m-%d", time.gmtime(time.time() + 86400)),
            "start_time": activity_data["start_date"],
            "end_time": activity_data["end_date"]
        }
        await client.post(f"{API_URL}/activities/{activity_id}/sessions", json=session_data, headers=headers)
        
        # Publish
        await client.patch(f"{API_URL}/activities/{activity_id}/publish", headers=headers)
        
        print(f"✅ Activity created and published: ID {activity_id}")
        return activity_id

async def register_student(client, activity_id, token_data, results):
    email = token_data["email"]
    headers = {"Authorization": f"Bearer {token_data['access_token']}"}
    
    start_time = time.perf_counter()
    try:
        resp = await client.post(
            f"{API_URL}/activities/{activity_id}/register",
            headers=headers,
            timeout=10.0
        )
        end_time = time.perf_counter()
        
        duration = (end_time - start_time) * 1000  # ms
        
        status = "unknown"
        ticket = None
        message = ""
        
        if resp.status_code == 201:
            data = resp.json()
            status = data.get("status")
            ticket = data.get("ticket_number")
            message = data.get("message")
        
        results.append({
            "email": email,
            "status_code": resp.status_code,
            "registration_status": status,
            "ticket": ticket,
            "duration_ms": duration,
            "success": resp.status_code == 201,
            "error": resp.text if resp.status_code != 201 else None
        })
    except Exception as e:
        results.append({
            "email": email,
            "status_code": 0,
            "duration_ms": (time.perf_counter() - start_time) * 1000,
            "success": False,
            "error": str(e)
        })

async def run_burst(activity_id, num_requests):
    if not Path(TOKEN_FILE).exists():
        print(f"Token file {TOKEN_FILE} not found. Run prepare_data.py first.")
        return
    
    with open(TOKEN_FILE, "r") as f:
        tokens = json.load(f)
    
    if len(tokens) < num_requests:
        print(f"Warning: Only {len(tokens)} tokens available, but {num_requests} requested.")
        num_requests = len(tokens)

    test_tokens = tokens[:num_requests]
    results = []
    
    print(f"🚀 Launching burst of {num_requests} registration requests for activity {activity_id}...")
    
    start_all = time.perf_counter()
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=500, max_keepalive_connections=100)) as client:
        tasks = []
        for token_data in test_tokens:
            tasks.append(register_student(client, activity_id, token_data, results))
        
        await asyncio.gather(*tasks)
    
    end_all = time.perf_counter()
    total_duration = end_all - start_all
    
    # Analysis
    success_count = sum(1 for r in results if r["success"])
    registered_count = sum(1 for r in results if r.get("registration_status") == "REGISTERED")
    waitlist_count = sum(1 for r in results if r.get("registration_status") == "WAITLIST")
    
    durations = [r["duration_ms"] for r in results if r["duration_ms"] > 0]
    avg_duration = sum(durations) / len(durations) if durations else 0
    
    print("\n" + "="*50)
    print("📊 BURST TEST RESULTS")
    print("="*50)
    print(f"Total Requests:      {len(results)}")
    print(f"Total Duration:      {total_duration:.2f} seconds")
    print(f"Avg Response Time:   {avg_duration:.2f} ms")
    print(f"Throughput:          {len(results)/total_duration:.2f} req/s")
    print("-" * 50)
    print(f"Success (201):       {success_count}")
    print(f"  - REGISTERED:      {registered_count}")
    print(f"  - WAITLIST:        {waitlist_count}")
    print(f"Failed:              {len(results) - success_count}")
    
    if len(results) - success_count > 0:
        print("\nErrors (first 5):")
        errors = [r["error"] for r in results if not r["success"]][:5]
        for err in errors:
            print(f"  - {err}")
    
    print("="*50)
    
    # Save results for verification
    result_file = f"scripts/load_testing/last_results_{activity_id}.json"
    with open(result_file, "w") as f:
        json.dump(results, f, indent=2)
    print(f"Detailed results saved to {result_file}")
    
    return activity_id

async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--activity", type=int, help="Activity ID (optional, will create one if not provided)")
    parser.add_argument("--requests", type=int, help="Number of concurrent requests")
    parser.add_argument("--capacity", type=int, default=50, help="Activity capacity if creating new")
    args = parser.parse_args()
    
    num_requests = args.requests
    if num_requests is None:
        try:
            print("\n--- 🚀 Burst Test Configuration ---")
            val = input("Enter number of concurrent registration requests [200]: ").strip()
            num_requests = int(val) if val else 200
        except ValueError:
            print("Invalid input. Using 200.")
            num_requests = 200

    activity_id = args.activity
    if not activity_id:
        capacity = args.capacity
        if args.capacity == 50: # Default, ask for it
            try:
                val = input("Enter activity capacity (spots) [50]: ").strip()
                capacity = int(val) if val else 50
            except ValueError:
                print("Invalid input. Using 50.")
                capacity = 50

        setup_data = get_setup_data()
        if not setup_data:
            print("Aborting.")
            return
        activity_id = await create_test_activity(setup_data, capacity=capacity)
    
    if activity_id:
        await run_burst(activity_id, num_requests)

if __name__ == "__main__":
    asyncio.run(main())
