This is a solid plan. We have moved from "Eventual Consistency" (guessing and polling) to "Atomic Determinism" (knowing the exact microsecond result instantly).

Here is your Master Plan. It synthesizes everything we discussed: the Atomic Counter, Lua Scripting, Microsecond Precision, and the "Receipt" pattern for instant UI updates.

Phase 1: The Foundation (Database)
We need a place to store these microsecond-perfect timestamps permanently.

Action: Create the registrations table in PostgreSQL. Key Detail: Use TIMESTAMP(6) to strictly enforce microsecond precision.

SQL

CREATE TABLE registrations (
    user_id UUID NOT NULL,
    event_id VARCHAR(50) NOT NULL,
    ticket_number INT NOT NULL,
    status VARCHAR(20) NOT NULL CHECK (status IN ('CONFIRMED', 'WAITLIST')),
    
    -- (6) ensures we store: 2025-12-26 13:00:00.123456
    registered_at TIMESTAMP(6) NOT NULL, 
    
    PRIMARY KEY (event_id, user_id),
    UNIQUE (event_id, ticket_number) -- The "Fairness" Guarantee
);
Phase 2: The Engine (Redis + Lua)
We need a script that grabs a ticket and the server time in a single atomic step.

Action: Create a file atomic_ticket.lua (or keep it as a string in your code).

Lua

-- KEYS[1] = The Event Counter Key (e.g., "event:101:count")

-- 1. Increment the ticket counter
local ticket = redis.call("INCR", KEYS[1])

-- 2. Get the official Server Time
-- Returns: { "17035...", "123456" } (Seconds, Microseconds)
local time_arr = redis.call("TIME") 

-- 3. Return: [Ticket, Seconds, Microseconds]
return { ticket, time_arr[1], time_arr[2] }
Phase 3: The "Decision Maker" (Registration API)
This is the most critical part. The API decides the user's fate instantly and leaves a "Receipt" for the rest of the system.

Action: Implement POST /register.

The Logic Flow:

Execute Lua: Get Ticket #501 + Time ...452199.

Judge: Is #501 <= 500? -> Status: WAITLIST.

Receipt: Save CONFIRMED or WAITLIST to Redis Key (TTL 10 mins).

Queue: Push full details to Redis Stream (for the Worker).

Respond: Return JSON with Ticket & Microseconds to the user.

Python

# Simplified FastAPI Implementation
@app.post("/events/{event_id}/register")
async def register(event_id: str, user_id: str):
    
    # 1. ATOMIC TRANSACTION (Lua)
    # result = [501, 1708..., 452199]
    result = atomic_script(keys=[f"event:{event_id}:count"])
    
    ticket_num = int(result[0])
    sec = int(result[1])
    micro = int(result[2])
    
    # 2. FORMAT MICROSECOND TIME
    # "2025-12-26 13:00:01.452199"
    dt = datetime.fromtimestamp(sec)
    time_str = dt.strftime('%Y-%m-%d %H:%M:%S') + f".{micro:06d}"

    # 3. APPLY LOGIC
    MAX_SEATS = 500
    status = "CONFIRMED" if ticket_num <= MAX_SEATS else "WAITLIST"

    # 4. WRITE THE "RECEIPT" (For immediate consistency)
    # Endpoint B will look for this key.
    receipt_data = {
        "status": status,
        "ticket": ticket_num,
        "registered_at": time_str
    }
    redis.setex(f"status:{event_id}:{user_id}", 600, json.dumps(receipt_data))

    # 5. PUSH TO STREAM (For Persistence)
    # The worker will pick this up later.
    redis.xadd("registration_stream", {
        "event_id": event_id,
        "user_id": user_id,
        "ticket": ticket_num,
        "status": status,
        "time_str": time_str
    })

    # 6. INSTANT RESPONSE
    return receipt_data
Phase 4: The "Verifier" (Status API)
This endpoint handles the "Activity Page" status check. It uses the Redis-First strategy to protect the DB.

Action: Implement GET /events/{event_id}/status.

The Logic Flow:

Check Redis: Is there a key status:{event_id}:{user_id}?

Yes: Return it immediately. (Fastest path).

Check DB: If Redis is empty (key expired), select from Postgres.

Yes: Return DB record.

Else: User is not registered.

Phase 5: The "Archivist" (Background Worker)
This worker makes the registration permanent. It is "dumb" because it trusts the API's decision blindly.

Action: Create a Python worker script running in while True loop.

The Logic Flow:

Read Stream: Get next message from registration_stream.

Extract: User ID, Ticket #, Status, Time String.

Insert: Write to Postgres registrations table.

Acknowledge: Tell Redis Stream the message is processed.

Python

# Worker Pseudo-code
def process_message(msg):
    data = msg['data']
    
    # Insert exactly what the API decided
    # Note: 'time_str' is "2025... .452199" which fits TIMESTAMP(6) perfectly
    db.execute("""
        INSERT INTO registrations (user_id, event_id, ticket_number, status, registered_at)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT DO NOTHING
    """, (data['user_id'], data['event_id'], data['ticket'], data['status'], data['time_str']))
Phase 6: The Frontend (UX)
How the user sees this "Fairness."

1. On Click "Register":

Request: POST /register

Response (20ms later):

JSON

{
  "status": "WAITLIST",
  "ticket": 501,
  "registered_at": "13:00:01.452199"
}
UI Action: Immediately navigate to the "Results" screen. Do not poll. You already have the final answer.

2. On "Activity Page" Visit:

Request: GET /status

Backend: Hits the Redis Receipt (since the worker might still be busy).

Response: Returns CONFIRMED instantly.

UI Action: Show green "Registered" badge.

Summary Checklist for Implementation
[ ] Postgres: Alter table to support TIMESTAMP(6).

[ ] Redis: Create the Lua script string in your backend config.

[ ] API: Update POST endpoint to use Lua + Write Receipt + Push to Stream.

[ ] API: Update GET endpoint to check Redis Receipt before DB.

[ ] Worker: Update worker to stop checking limits and just insert the data provided by the stream.

[ ] Frontend: Display the microseconds in the UI for that "High-Tech Fairness" feel.