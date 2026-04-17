# Registration & Waitlist System (High-Concurrency)

## Summary
CAMS uses a high-performance "Vending Machine" architecture for activity registration. It utilizes Redis Lua scripts to ensure atomic, fair, and microsecond-precise spot allocation, capable of handling bursts of hundreds of requests per second.

## Problem
Traditional database-locking (`SELECT FOR UPDATE`) causes deadlocks and 504 timeouts when hundreds of students attempt to register at the exact moment a popular activity opens. The database cannot handle concurrent locks on a single row at that scale.

## Solution: The "Vending Machine"
The system treats registration like a vending machine:
1.  **Atomic Decision (Redis):** A Lua script in Redis checks capacity and grants a "Receipt" instantly. No two users can get the same ticket number.
2.  **Instant Feedback:** The user receives a `REGISTERED` or `WAITLIST` status in ~20ms.
3.  **Background Persistence (Worker):** A background worker reads the "Receipts" from a Redis Stream and saves them to the PostgreSQL database for permanent storage.

---

## User Flow

### 1. Registration Request
```mermaid
sequenceDiagram
    participant Student
    participant API
    participant Redis (Lua)
    participant Worker
    participant Postgres

    Student->>API: POST /register
    API->>Redis (Lua): Execute Atomic Script
    Note over Redis (Lua): 1. Check Idempotency<br/>2. INCR counter<br/>3. Timestamp (TIME)<br/>4. Decide Status
    Redis (Lua)-->>API: [Status, Ticket, Time]
    API->>Redis (Lua): XADD to Stream
    API-->>Student: 201 Created (Instant Result)
    
    Note over Student: Spot Secured!
    
    Worker->>Redis (Lua): Read Stream
    Worker->>Postgres: INSERT registration
    Worker->>Redis (Lua): XACK message
```

### 2. The 10-Minute Sync Window
To ensure data integrity, a fresh registration is placed in a "Sync Window":
*   **Duration:** 10 minutes (Receipt TTL).
*   **State:** The registration is visible as `REGISTERED` but actions are locked.
*   **Logic:** The system returns `is_pending: true` and disables "Withdraw" buttons until the background worker has had sufficient time to sync the record to the permanent database.

---

## Technical Details

### Atomic Lua Logic
The logic inside `app/core/lua_scripts.py` ensures:
*   **Fairness:** Tickets are assigned sequentially based on the exact microsecond the request hit Redis.
*   **Idempotency:** Re-clicking the button returns the original receipt without consuming a new ticket.
*   **Safety:** If both activity and waitlist are full, the counter is decremented back to prevent "leaking" tickets.

### Status Override Priority
When checking status (`GET /activities/{id}/for-student`), the system follows this priority:
1.  **Check Redis Receipt:** If found, user is `REGISTERED/WAITLISTED` (Syncing mode).
2.  **Check Database:** If no receipt (expired), fall back to Postgres records.
3.  **History Check:** Always check DB for `PREVIOUSLY_WITHDRAWN` to prevent re-registration.

---

## Business Rules

### High-Concurrency Rules
1.  **No Double Booking:** Lua script ensures a student ID can only hold one ticket per activity.
2.  **Capacity Enforcement:** Confirmed spots are capped at `max_participants`. Subsequent users are moved to `WAITLIST`.
3.  **Waitlist Limit:** Once `max_participants + waitlist_max` is reached, registration returns `FULL`.

### Withdrawal & Safety
1.  **Cool-down Period:** Students cannot withdraw within the first 10 minutes of registering (while `is_pending` is true).
2.  **Permanent Withdrawal:** Once a student withdraws (after the sync window), they cannot re-register.

---

## Future Considerations
*   **Dynamic TTL:** Shorten the 10-minute sync window if the worker reports low lag.
*   **Advanced Priority Policies:** Extend beyond the current close-time finalization model (for example weighted multi-factor ranking).
*   **Dead Letter Queue:** Implement error-handling for messages that fail PostgreSQL insertion multiple times.

## Related Documentation
*   [Registration API](../api/registration.md)
*   [Priority Registration Finalization](./priority-registration-finalization.md)
*   [Flutter Migration Guide](../guides/frontend/FLUTTER_REGISTRATION_MIGRATION_GUIDE.md)
*   [ADR-0007: Vending Machine Pattern](../decisions/0007-atomic-registration-vending-machine.md)