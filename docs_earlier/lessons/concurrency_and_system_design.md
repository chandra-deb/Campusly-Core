# Backend Engineering Lessons: Concurrency, Locking & System Design

**Date:** November 28, 2025
**Topic:** Registration System, Race Conditions, and Database Locking

This document summarizes key architectural lessons learned during the implementation of the Activity Registration Service.

---

## 1. The "Line Cutting" Race Condition

### The Problem
In a naive implementation of a registration system with a waitlist, a race condition exists where a new user can "steal" a spot that was meant for a waitlisted student.

**Scenario:**
1. Activity is full (30/30). Waitlist has 5 people.
2. Student A withdraws.
3. **Transaction Gap:** For a few milliseconds, the database shows 29/30 spots filled, before the system can promote the next person from the waitlist.
4. Student B (new user) clicks "Register" during this gap.
5. System checks: `current_count (29) < max_participants (30)`. **True.**
6. Student B gets the spot, skipping the 5 people waiting in line.

### The Fix: Enforcing Waitlist Priority
We must enforce a rule: **You cannot register directly if someone is waiting, even if there is a spot open.**

**❌ Before (Unfair):**
```python
# Only checks capacity
if current_count < max_participants:
    register_student() # New user steals the spot!
else:
    add_to_waitlist()
```

**✅ After (Fair):**
```python
# Checks capacity AND empty waitlist
waitlist_count = await _count_waiting_entries(...)

can_register = (
    current_count < max_participants 
    and waitlist_count == 0  # <--- Critical Guard
)

if can_register:
    register_student()
else:
    # Even if space exists (29/30), if waitlist > 0, go to back of line
    add_to_waitlist()
```

---

## 2. The "Transaction Gap"

Why is the double-check necessary if `withdraw()` triggers a promotion immediately?

Because **Withdrawal** and **Promotion** are two separate database transactions (or at least separate operations).
1. `UPDATE registrations SET status='WITHDRAWN'` (Spot opens)
2. ... milliseconds pass ...
3. `UPDATE waitlist SET status='PROMOTED'` (Spot fills)

The "Gap" is the time between step 1 and step 3. In high-concurrency systems, this gap is an eternity where "snipers" can steal resources.

---

## 3. Database Locking & Multiple Workers

### How it works with 4+ Workers
When running multiple FastAPI workers (processes), Python locks (`asyncio.Lock`) do not work because processes don't share memory.

We use **Row-Level Locking** in Postgres:
```python
stmt = select(Activity).where(Activity.id == activity_id).with_for_update()
```

**The "Traffic Cop" Analogy:**
*   **Worker 1** asks DB: "Can I lock Activity #10?" -> DB: "Yes."
*   **Worker 2** asks DB: "Can I lock Activity #10?" -> DB: "STOP. Wait."
*   Worker 2's process pauses execution until Worker 1 commits.

This guarantees that **Registration**, **Withdrawal**, and **Promotion** happen sequentially for a specific activity, ensuring data integrity across all workers.

---

## 4. System Design: Redis vs. Postgres

### The Question
*Why not use a Redis Queue to buffer writes for speed? (e.g., User clicks -> Redis -> Worker -> DB)*

### The Verdict: Stick to Postgres (Synchronous)
For limited-inventory systems (like course registration or concert tickets), the "Async Write Buffer" pattern introduces a massive UX problem: **False Hope**.

**The Risk:**
1. 1 spot left.
2. Student A and Student B both click.
3. Both get "Request Received!" (queued in Redis).
4. Worker processes Student A -> Success.
5. Worker processes Student B -> **Fail (Full).**
6. You have to email Student B: "Sorry, you actually didn't get in." -> **Angry User.**

**Why Postgres is better here:**
*   **Immediate Feedback:** The user knows *instantly* if they got the spot.
*   **Simplicity:** No need to sync Redis counters with Postgres rows (a hard distributed systems problem).
*   **Performance:** Postgres can handle thousands of writes/sec. The bottleneck is the single row lock, which Redis doesn't magically solve without complex atomic counters.

**Optimization Strategy:**
Use Redis for **Reads** (caching activity details), but keep **Writes** synchronous in Postgres to maintain the "Source of Truth."
