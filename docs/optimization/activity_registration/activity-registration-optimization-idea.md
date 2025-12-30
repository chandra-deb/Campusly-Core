This is the Master Implementation Guide. It connects every piece of logic we discussed—Atomic Lua, Microsecond Precision, the Receipt Pattern, and the Background Worker—into a single, copy-pasteable architecture.

The Architecture Diagram
Step 1: The Database Schema (PostgreSQL)
First, we set up the "Permanent Record." The critical part here is enforcing Microsecond Precision (TIMESTAMP(6)) so the database doesn't round off your "Fairness Data."

SQL

-- Run this in your PostgreSQL console

CREATE TABLE registrations (
    -- Composite Primary Key: One user can only register once per event
    event_id VARCHAR(50) NOT NULL,
    user_id VARCHAR(50) NOT NULL,
    
    -- The "Fairness" Columns
    ticket_number INT NOT NULL,
    status VARCHAR(20) NOT NULL CHECK (status IN ('CONFIRMED', 'WAITLIST')),
    
    -- (6) ensures we store "2025-12-26 13:00:00.123456" exactly
    registered_at TIMESTAMP(6) NOT NULL, 
    
    PRIMARY KEY (event_id, user_id),
    
    -- Safety Check: No two people can hold Ticket #500
    UNIQUE (event_id, ticket_number) 
);

-- Index for fast status lookups by the worker or API fallback
CREATE INDEX idx_registrations_status ON registrations(event_id, user_id);
Step 2: The API Application (main.py)
This is the brain of the operation. It handles the Atomic Logic and creates the Instant Receipt.

Dependencies: pip install fastapi uvicorn redis pydantic

Python

import time
import json
from datetime import datetime
from fastapi import FastAPI, HTTPException
import redis
from pydantic import BaseModel

app = FastAPI()

# --- CONFIGURATION ---
REDIS_HOST = "localhost"
REDIS_PORT = 6379
MAX_CAPACITY = 500
RECEIPT_TTL = 600  # 10 Minutes (Time for worker to finish)

# Connect to Redis
r = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)

# --- THE LUA SCRIPT (The "Magic" Box) ---
# This guarantees that getting a Ticket + Getting the Time happens 
# in the exact same microsecond, freezing all other traffic.
LUA_SCRIPT = """
local key_counter = KEYS[1]
local ticket = redis.call("INCR", key_counter)
local time_arr = redis.call("TIME") -- Returns {seconds, microseconds}
return { ticket, time_arr[1], time_arr[2] }
"""
# Register script once for performance
atomic_register = r.register_script(LUA_SCRIPT)

# --- MODELS ---
class RegisterRequest(BaseModel):
    user_id: str
    event_id: str

# --- ENDPOINT 1: THE ATOMIC REGISTER ---
@app.post("/register")
def register_user(req: RegisterRequest):
    event_key = f"event:{req.event_id}:counter"
    
    # 1. EXECUTE ATOMIC LUA SCRIPT
    # This freezes Redis for a nanosecond to give you a unique slot.
    # result = [501, 17035..., 452199]
    result = atomic_register(keys=[event_key])
    
    ticket_num = int(result[0])
    sec = int(result[1])
    micro = int(result[2])

    # 2. FORMAT MICROSECOND TIME (For Fairness Display)
    # We combine seconds and microseconds into a float for math,
    # and a string for the UI/Database.
    dt = datetime.fromtimestamp(sec)
    # Format: "2025-12-26 13:00:01.452199"
    time_str = dt.strftime('%Y-%m-%d %H:%M:%S') + f".{micro:06d}"

    # 3. APPLY BUSINESS LOGIC (Instant Decision)
    if ticket_num <= MAX_CAPACITY:
        status = "CONFIRMED"
        message = "You are in!"
    else:
        status = "WAITLIST"
        message = f"You are #{ticket_num - MAX_CAPACITY} on the waitlist."

    # 4. CREATE THE PAYLOAD (The "Truth")
    payload = {
        "event_id": req.event_id,
        "user_id": req.user_id,
        "ticket_number": ticket_num,
        "status": status,
        "registered_at": time_str,
        "message": message
    }
    payload_json = json.dumps(payload)

    # 5. WRITE THE "RECEIPT" (For Endpoint B)
    # This covers the gap before the DB is updated.
    receipt_key = f"status:{req.event_id}:{req.user_id}"
    r.setex(receipt_key, RECEIPT_TTL, payload_json)

    # 6. PUSH TO STREAM (For Background Persistence)
    # The worker will read this later.
    r.xadd("registration_stream", {"json_data": payload_json})

    # 7. RETURN INSTANTLY
    return payload

# --- ENDPOINT 2: THE "SMART" STATUS CHECK ---
@app.get("/status/{event_id}/{user_id}")
def check_status(event_id: str, user_id: str):
    # 1. CHECK REDIS RECEIPT FIRST (Shields the DB)
    receipt_key = f"status:{event_id}:{user_id}"
    cached_data = r.get(receipt_key)
    
    if cached_data:
        print("⚡ HIT: Found in Redis Receipt")
        return json.loads(cached_data)

    # 2. CHECK DATABASE (Fallback)
    # If not in Redis, maybe it's an old registration or the cache expired.
    print("🐢 MISS: Checking Database...")
    # Simulated DB call:
    # record = db.query("SELECT ... WHERE user_id = ...")
    # if record: return record
    
    return {"status": "NOT_REGISTERED"}
Step 3: The Background Worker (worker.py)
This script runs separately (e.g., inside a Docker container). It ensures that whatever Redis decided gets saved to Postgres forever.

Python

import redis
import json
import time
# import psycopg2  # Use your preferred DB library

# --- CONFIGURATION ---
REDIS_HOST = "localhost"
STREAM_KEY = "registration_stream"
GROUP_NAME = "worker_group"
CONSUMER_NAME = "worker_1"

r = redis.Redis(host=REDIS_HOST, port=6379, decode_responses=True)

# Create Consumer Group (Ignore error if exists)
try:
    r.xgroup_create(STREAM_KEY, GROUP_NAME, mkstream=True)
except redis.exceptions.ResponseError:
    pass

print("👷 Worker started. Listening for registrations...")

while True:
    # 1. BLOCKING READ
    # Wait for new messages. "count=1" processes one at a time for safety.
    entries = r.xreadgroup(GROUP_NAME, CONSUMER_NAME, {STREAM_KEY: ">"}, count=1, block=2000)

    if not entries:
        continue # Keep listening

    for stream, messages in entries:
        for message_id, data in messages:
            try:
                # 2. EXTRACT DATA
                payload = json.loads(data['json_data'])
                
                print(f"Processing Ticket #{payload['ticket_number']} for {payload['user_id']}...")

                # 3. INSERT INTO POSTGRES (Pseudo-code)
                # Note: We do NOT check capacity here. Redis already decided.
                # We simply insert exactly what we received.
                """
                cursor.execute(
                    "INSERT INTO registrations (event_id, user_id, ticket_number, status, registered_at) VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (payload['event_id'], payload['user_id'], payload['ticket_number'], payload['status'], payload['registered_at'])
                )
                db.commit()
                """

                # 4. ACKNOWLEDGE
                # Tell Redis "I have saved this to the DB, you can forget it."
                r.xack(STREAM_KEY, GROUP_NAME, message_id)
                
            except Exception as e:
                print(f"❌ Error processing {message_id}: {e}")
                # Logic to handle retry or move to Dead Letter Queue
Step 4: The Fairness Proof (Frontend Logic)
Here is how you display the microseconds in the UI to prove fairness.

Sample JSON Response from API:

JSON

{
  "status": "WAITLIST",
  "ticket_number": 505,
  "registered_at": "2025-12-26 13:00:01.452199"
}
The UI Text:

Status: Waitlisted Ticket: #505 Time: 13:00:01.452199

Note: Capacity reached at 13:00:01.450100. You were 0.002099s too late.

Summary of What We Built
Atomic Fairness: Using Lua, no two users can ever get the same ticket or an out-of-order timestamp.

Instant Feedback: The API returns the result in ~10ms because it doesn't touch the hard drive (DB).

Smart Caching: The "Receipt" pattern means your GET /status endpoint works instantly, even if the worker is lagging behind by 5 seconds.

Database Shield: During the 500-user storm, the database receives zero read queries. It only handles the sequential writes from the worker.