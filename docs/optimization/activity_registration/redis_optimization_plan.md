# Redis Optimization Plan: "Hybrid Split" Architecture

**Date:** December 30, 2025
**Status:** Planned
**Target:** High-concurrency Activity Registration (The "Burst" Problem)

## 1. Executive Summary

This document outlines the architectural changes required to handle high-concurrency registration bursts (e.g., 5,000 requests/sec) without overloading PostgreSQL.

The core strategy is a **"Hybrid Split"** approach:
1.  **Non-Registered Users (The Burst):** Served 100% from Redis. (0 DB hits).
2.  **Registered Users:** served via a "Redis-then-DB" check to ensure eventual consistency while handling the "Pending" state gracefully.
3.  **Activity Details:** Cached in Redis to prevent static data DB lookups.

---

## 2. Redis Data Structures

We will use a cohesive set of keys for each activity.

| Key Pattern | Type | Content | TTL |
|-------------|------|---------|-----|
| `activity:{id}:details` | `String` (JSON) | Serialized `Activity` model (Title, Start Date, Sessions, etc.). | Until `reg_close` + 10m |
| `activity:{id}:participants` | `Hash` | Field: `student_id`<br>Value: JSON Payload `{"status": "REGISTERED", "ticket": 105, "ts": 123...}` | Until `reg_close` + 10m |
| `activity:{id}:count` | `String` (Int) | Current occupancy count. Increments/Decrements. | Until `reg_close` + 10m |
| `activity:{id}:ticket_seq` | `String` (Int) | **Monotonic** ticket sequence generator. Only goes up. | Until `reg_close` + 10m |
| `activity:{id}:warmed` | `String` (Flag) | "1" if the cache has been initialized from DB. | Until `reg_close` + 10m |

---

## 3. Workflows

### A. Initialization (Warm-up)
**Trigger:** `publish_activity` OR First access if keys missing.

1.  **Load Details:** Fetch Activity from DB -> `SET activity:{id}:details`.
2.  **Load Participants:** Fetch all `ActivityRegistration` & `RegistrationWaitlist` from DB.
3.  **Populate Redis:**
    *   `HSET activity:{id}:participants` with all existing students.
    *   `SET activity:{id}:count` to current participant count.
    *   `SET activity:{id}:ticket_seq` to current max ticket number.
    *   `SET activity:{id}:warmed "1"`.

### B. Read Path: `get_activity_for_student`
**Goal:** Answer "Can I register?" fast.

1.  **Fetch Details:** `GET activity:{id}:details`. (If missing, trigger Warm-up).
2.  **Check User Status:** `HGET activity:{id}:participants {student_id}`.
3.  **Branch A: User NOT found in Redis (The Burst)**
    *   User is definitely **NOT_REGISTERED**.
    *   **Capacity Check:** `GET activity:{id}:count`. Compare with `max_participants`.
    *   **Result:** Return `NOT_REGISTERED` or `CAPACITY_FULL` based on Redis count.
    *   **DB Hits:** 0. 🚀
4.  **Branch B: User FOUND in Redis**
    *   We have a "Receipt" (JSON payload).
    *   **DB Verification:** Query Postgres for this student's registration.
    *   **Case B1 (Synced):** DB record exists. Return DB data (Authoritative).
    *   **Case B2 (Pending):** DB record missing (Worker lagging). Return Redis data + `is_pending=True`.

### C. Write Path: Registration (`register_atomic`)
**Goal:** Atomic capacity check & reservation.

1.  **Lua Script Execution:**
    *   Check `count` vs `max_participants`.
    *   **If Spot Available:**
        *   `INCR activity:{id}:ticket_seq` -> Get Ticket #.
        *   `INCR activity:{id}:count`.
        *   `HSET activity:{id}:participants {student_id} {"status": "REGISTERED", "ticket": #...}`.
        *   `XADD` to Stream.
        *   Return `SUCCESS`.
    *   **If Full (Waitlist):**
        *   `INCR activity:{id}:ticket_seq` -> Get Ticket #.
        *   `HSET activity:{id}:participants {student_id} {"status": "WAITLIST", "ticket": #...}`.
        *   `XADD` to Stream.
        *   Return `WAITLIST`.

### D. Write Path: Withdrawal (Fast Path)
**Goal:** Allow immediate withdrawal even if worker hasn't synced DB.

1.  **Check Redis:** `HGET activity:{id}:participants {student_id}`.
2.  **Branch A: User is "Pending" (Redis only)**
    *   **Action:**
        *   `HSET activity:{id}:participants {student_id} {"status": "WITHDRAWN"}`.
        *   `DECR activity:{id}:count`.
    *   **Result:** User cancelled. Worker will see "WITHDRAWN" status and skip DB insert.
3.  **Branch B: User is "Synced" (In DB)**
    *   **Action:**
        *   Perform standard DB Withdrawal (Update status to WITHDRAWN).
        *   `HSET activity:{id}:participants {student_id} {"status": "WITHDRAWN"}` (Keep cache in sync).
        *   **Always Decrement:** `DECR activity:{id}:count` (One person leaves the system).
            *   Note: Redis count tracks total people (Registered + Waitlisted). Even if waitlist promotion happens, the total decreases by 1.

---

## 4. Background Worker (Persistence)

The worker consumes the Redis Stream to make changes permanent in Postgres.

1.  **Read Message:** `{student_id, activity_id, status, ticket...}`.
2.  **Pre-Save Check:** `HGET activity:{id}:participants {student_id}`.
    *   If payload status is `CANCELLED` or `WITHDRAWN`: **ABORT**. (User changed mind).
3.  **Save to DB:** Insert `ActivityRegistration` or `RegistrationWaitlist`.
4.  **Ack:** `XACK` message.

---

## 5. Lifecycle & Cleanup

*   **Expiration:** All Redis keys (`details`, `participants`, `count`) should have a TTL set to `registration_close_date + 10 minutes`.
*   **Result:** Once registration is over and the dust settles, Redis clears itself. The system naturally degrades to being 100% DB-driven (standard architecture) for historical viewing, attendance, and certificates.

---

## 6. Implementation Checklist

- [ ] **Step 1:** Create `ActivityService.warm_activity_cache(activity_id)` method.
- [ ] **Step 2:** Update `publish_activity` to call warm-up.
- [ ] **Step 3:** Update `ATOMIC_REGISTRATION_SCRIPT` (Lua) to use `HSET` and `ticket_seq`.
- [ ] **Step 4:** Refactor `get_activity_for_student` to use the "Hybrid Split" read logic.
- [ ] **Step 5:** Update `withdraw_registration` to handle the "Fast Path" (Redis-first check).
- [ ] **Step 6:** Update `registration_worker.py` to check Redis status before saving.

