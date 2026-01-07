✦ This is the Master Plan for refactoring the Registration System to be High-Concurrency, Atomic, and Fair.

  We are shifting from a Database-First approach (slow, prone to locking) to a Redis-First approach (fast, atomic).

  ---

  1. The Core Concept: "The Vending Machine"
  Think of the new system like a vending machine.
   1. Coin Insert (API): User clicks "Register".
   2. Mechanical Lock (Lua): The machine physically ensures only one item drops at a time. It checks stock, takes the
      coin, and dispenses the item all in one motion.
   3. Restocking Log (Worker): A background camera records what happened for the inventory team (Database) to read
      later.

  ---

  2. Implementation Steps (What, Why, How)

  Step 1: The Brain (Lua Script)
  What: A script running inside Redis that acts as the single source of truth.
  Why:
   * Fairness: It increments the ticket counter and stamps the time in the exact same microsecond.
   * Speed: It runs in memory (nanoseconds), not on disk (milliseconds).
   * Safety: It prevents "Double Booking" (idempotency) natively.
  How:
  Create app/core/lua_scripts.py. The script will:
   1. Check if user_id already has a receipt (Stop if yes).
   2. Increment activity:{id}:count.
   3. Compare Count vs. Max Limit.
   4. Decide Status (REGISTERED or WAITLIST).
   5. Write Receipt to Redis (for UI).
   6. Push to Stream (for Worker).
   7. Return the result.

  Step 2: The Interface (API Service)
  What: Update RegistrationService.register_for_activity.
  Why: Currently, it tries to lock the Database row (SELECT FOR UPDATE). This is the bottleneck.
  How:
   * Old Way: Lock DB -> Check Count -> Insert Row.
   * New Way:
       1. Fetch Activity Config (Max Limit) from DB (cached or fast read).
       2. Call Lua Script.
       3. Return immediate JSON response.
       4. Zero DB writes.

  Step 3: The Archivist (Background Worker)
  What: Update app/workers/registration_worker.py.
  Why: Redis data is temporary (RAM). We need to save it to Postgres for long-term storage and complex queries.
  How:
   * Read from Redis Stream.
   * Extract ticket_number and timestamp (Unix Epoch).
   * Precision: Convert Unix Epoch to UTC Datetime (datetime.fromtimestamp(ts, tz=timezone.utc)).
   * Insert: Write to activity_registrations table.
   * Note: The worker does not check limits. It blindly trusts the Lua script.

  Step 4: The Verifier (Frontend/Status)
  What: Update get_activity_for_student (Status Check).
  Why: If the worker is 5 seconds behind, the Database says "Not Registered" but the user is registered.
  How:
   1. Check Redis Participants Hash: `HGET activity:{id}:participants {user_id}` - is there a receipt?
       * Yes: Return that status ("Confirmed!").
   2. Check Database: If no receipt, fall back to SQL.

  ---

  3. Risk Mitigation (Safety First)


  ┌────────────┬───────────────────────────────────────────────────────────────────────────────────────────────────────
  ┐
  │ Risk       │ Solution
  │
  ├────────────┼───────────────────────────────────────────────────────────────────────────────────────────────────────
  ┤
  │ **Serve... │ The Lua script writes to the Stream and the Receipt atomically. If Redis is configured with AOF (P...
  │
  │ **"Midn... │ We pass raw Unix seconds (integers) to the worker, avoiding timezone string parsing issues entirely.
  │
  │ **Doubl... │ The Lua script checks existence before incrementing. You can't get two tickets.
  │
  │ **Worke... │ If the DB insert fails (e.g., connection lost), the message stays in the Stream. The worker retries.
  │
  └────────────┴───────────────────────────────────────────────────────────────────────────────────────────────────────
  ┘

  4. Code Changes Summary

   * `app/core/lua_scripts.py`: Add ATOMIC_REGISTRATION_SCRIPT.
   * `app/services/registration_service.py`:
       * Add register_with_redis() (Calls Lua).
       * Add process_registration_from_stream() (For Worker).
   * `app/workers/registration_worker.py`: Update to parse the new Stream payload (JSON/Dict) instead of just IDs.
   * `app/api/endpoints/activities.py`: Call register_with_redis instead of the old logic.

