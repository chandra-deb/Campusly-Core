# Future Improvements & Known Limitations

## 1. Redis Counter Initialization ("The Amnesiac Counter")

### The Issue
The current atomic registration logic relies on a Redis counter (`activity:{id}:count`) that is incremented via `INCR`. If this key does not exist (e.g., due to a Redis crash, restart, or cache eviction), Redis initializes it at 0 and increments to 1.

### The Scenario
1. An activity has **50** registered participants in the PostgreSQL database.
2. Redis is restarted (or the key is evicted).
3. A new user tries to register.
4. The Lua script executes `INCR` on the missing key -> Result: `1`.
5. Logic checks `1 <= MaxCapacity`. **Access Granted.**
6. The user receives "Ticket #1", duplicating a ticket number already held by an existing user.
7. The background worker attempts to save this to Postgres, likely failing due to a unique constraint violation (`activity_id`, `ticket_number`).

### Impact
*   **Capacity Breach:** The system essentially "forgets" about existing participants, potentially allowing registrations beyond the maximum limit.
*   **Data Inconsistency:** Duplicate ticket numbers confuse the system and require manual database cleanup.

### Proposed Solution: Lazy Initialization (Warm-up)
Implement a **Check-Then-Set** pattern in the application layer before calling the atomic registration script.

**Logic:**
1.  Check if `activity:{id}:count` exists in Redis.
2.  If **MISSING**:
    *   Acquire a distributed lock (e.g., `lock:activity:{id}:init`) to prevent race conditions.
    *   Query the PostgreSQL database for the authoritative count: `SELECT COUNT(*) ...`.
    *   `SET` the Redis key to this count.
    *   Release the lock.
3.  Proceed with the atomic Lua script.

---

## 2. Counter Drift via Withdrawals

### The Issue
When a student withdraws (`POST /withdraw`), the system updates the PostgreSQL database (sets status to `WITHDRAWN`) but **does not decrement** the Redis counter.

### The Scenario
1.  Activity Max Capacity = 100.
2.  100 users register. Redis Counter = 100.
3.  5 users withdraw. Database Active Count = 95.
4.  Redis Counter remains at 100.
5.  A new user tries to register.
6.  Lua script gets Ticket #101.
7.  Logic checks `101 <= 100`. **Access Denied (Waitlist).**

### Impact
*   **False Fullness:** Spots opened by withdrawals are not immediately recyclable via the atomic flow. The activity appears full even when it has space.

### Proposed Solution
Decouple "Ticket ID" from "Current Count".
*   **Current Approach:** One counter serves both as the unique Ticket ID generator and the Capacity Counter.
*   **Better Approach:** Use two keys.
    *   `activity:{id}:ticket_seq`: Always increments (Monotonic Ticket IDs).
    *   `activity:{id}:current_count`: Increments on Register, Decrements on Withdraw.
    *   Lua Logic: Check `current_count < MaxCapacity` but issue `ticket_seq`.

---

## 3. Worker Robustness & Dead Letter Queues

### The Issue
If the background worker encounters a non-transient error (e.g., a bug in the code, missing import, or malformed payload), the message might be discarded or block the consumer group indefinitely.

### Proposed Solution
*   Implement a **Dead Letter Queue (DLQ)** in Redis Streams for failed messages after $N$ retries.
*   Add comprehensive error logging and alerting for worker failures.
