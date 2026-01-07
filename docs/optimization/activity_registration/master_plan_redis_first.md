# The Master Implementation Plan: "Redis-First" High-Concurrency Registration
**Strategy:** "The 1-Hour Burst" (Treating Redis as the Source of Truth during active registration)

## 1. Core Philosophy: "Zero DB Hits"
For the critical registration path, we eliminate all synchronous Database dependencies.
*   **Identity:** CPU-only (JWT with baked-in `student_id`).
*   **Config:** Cached in Redis (Activity Limits).
*   **State:** Cached in Redis (Receipts for Registration, Withdrawal, Cancellation).
*   **Result:** 0 DB Connections, 0 DB Queries per registration request.

---

## 2. Implementation Phases

### Phase 1: Identity Optimization (The "Fast Lane")
**Goal:** Identify the student without querying the `students` table.
1.  **Update Login:** Modify `create_tokens_for_user` to fetch `student_id` and include it in the Access Token payload: `{"sub": "user_uuid", "student_id": 123}`.
2.  **New Dependency:** Create `get_current_student_id_from_token` which verifies the signature and extracts `student_id`.
3.  **Update Route:** Replace `get_student_profile` (DB hit) with the new lightweight dependency.

### Phase 2: State Synchronization (The "Truth Cache")
**Goal:** Ensure Redis always knows the *current* status of a student, even after Admin actions.
1.  **Publish Hook:** When Activity is Published -> Write `activity:{id}:config` (Max Capacity, Waitlist Max) to Redis.
2.  **Withdrawal Hook:** When Student Withdraws -> Update Redis Participants Hash `HSET activity:{id}:participants {student_id}` with `status="WITHDRAWN"` and decrement count.
3.  **Cancellation Hook:** When Admin Cancels -> Update Redis Receipt Key to `status="CANCELLED"`.
4.  **TTL Strategy:** Set Receipt Key TTL to **"Time until Registration Close + 1 Hour"** (e.g., 24-48 hours). This ensures the "Cache" is valid for the entire active window.

### Phase 3: The Atomic Registration Flow (The Critical Path)
**Endpoint:** `POST /activities/{id}/register`
**Inputs:** `student_id` (from JWT), `redis_client` (Pooled).
**Logic:**
1.  **Config Fetch:** Get `max_participants` and `waitlist_max` from Redis key `activity:{id}:config`.
    *   *Note:* If values are `NULL` in DB (Unlimited), store as `-1` in Redis.
2.  **Atomic Lua Execution:**
    *   **Input:** Activity ID, Student ID, Max Capacity (`-1` if unltd), Waitlist Limit (`-1` if unltd).
    *   **Step A (Idempotency):** Check `activity:{id}:receipt:{student_id}`.
        *   If exists (REGISTERED/WAITLIST/WITHDRAWN/CANCELLED) -> **RETURN ERROR**.
    *   **Step B (Counter):** Increment `activity:{id}:count`.
    *   **Step C (Decision):**
        *   If `Max == -1`: **REGISTERED**.
        *   Else If `Count <= Max`: **REGISTERED**.
        *   Else:
            *   If `WaitlistLimit == -1`: **WAITLIST**.
            *   Else If `Count <= (Max + WaitlistLimit)`: **WAITLIST**.
            *   Else: **ERROR (FULL)** (Decrement Counter & Return).
    *   **Step D (Persistence):** Write Receipt Key + Push to Stream (Atomic).
3.  **Response:** Return 201 with status instantly.

### Phase 4: Persistence (The Background Worker)
**Goal:** Reliability.
*   **Worker:** Reads from Stream -> Inserts into Postgres.
*   **Reliability:** Uses `to_timestamp` for microsecond precision.
*   **Robustness:** Should handle "Duplicate Key" errors gracefully (idempotency).

---

## 3. Risk Analysis & Mitigation

| Risk | Mitigation Strategy |
| :--- | :--- |
| **"Amnesiac Counter"** (Redis Restart) | **Lazy Warm-up:** Logic checks if counter key exists. If not, acquires lock -> queries DB -> sets counter -> releases lock. |
| **"Zombie Status"** (DB/Redis Mismatch) | **Sync Hooks:** Withdrawal/Cancellation endpoints MUST update Redis. Redis is the authority during the active window. |
| **"Midnight Bug"** (Timezones) | **UTC Only:** Worker uses `datetime.fromtimestamp(ts, tz=timezone.utc)` and Postgres stores `TIMESTAMP WITH TIME ZONE`. |
| **"Ghost Config"** (Missing Limits) | **Lazy Config Load:** If `activity:{id}:config` is missing, fetch from DB and cache it indefinitely. |

---

## 4. Final Architecture Diagram

```mermaid
sequenceDiagram
    participant User
    participant API (FastAPI)
    participant Redis
    participant Worker
    participant DB (Postgres)

    Note over API: 1. Identity (0ms)
    User->>API: POST /register (JWT)
    API->>API: Verify Sig, Extract student_id

    Note over API: 2. Config (1ms)
    API->>Redis: GET activity:101:config
    Redis-->>API: {max: 500}

    Note over API: 3. Atomic Logic (2ms)
    API->>Redis: EVALSHA (Lua Script)
    Redis->>Redis: Check Receipt? (Stop if exists)
    Redis->>Redis: INCR count
    Redis->>Redis: Status = (Count <= Max) ? "REG" : "WAIT"
    Redis->>Redis: SET receipt, XADD stream

    Note over API: 4. Response (0ms)
    Redis-->>API: {status: "REG", ticket: 5}
    API-->>User: 201 Created {status: "REG"}

    Note over Worker: 5. Async Save (Later)
    Worker->>Redis: XREADGROUP
    Worker->>DB: INSERT into registrations
```
