# Registration & Waitlist API Documentation

This guide details the API logic for student registrations, waitlist management, and the automated rules governing them (expiration, promotion, etc.).

## 1. Overview

The system implements a **FIFO (First-In, First-Out)** waitlist.
- When an activity is full, new registrations are added to the waitlist.
- When a spot opens (via withdrawal or cancellation), the first person in the waitlist is **automatically promoted**.
- Waitlist entries **expire** when the registration period closes.

---

## 2. Key Concepts & Rules

### 2.1 Capacity & Queueing
- **Registration:** Direct enrollment if `current_participants < max_participants` **AND** no one is waiting in the waitlist.
- **Waitlist Priority:** If there are people waiting in the waitlist, new registrations must join the waitlist (FIFO fairness) even if capacity allows. Spots are reserved for waitlisted users first.
- **Waitlist:** Added if `current_participants >= max_participants` OR if waitlist has entries (even if capacity allows).
- **Queue Order:** Determined by `joined_at` timestamp (earliest first) for FIFO ordering.
- **Position:** Calculated dynamically based on `joined_at` ordering. Position = count of WAITING entries with earlier `joined_at` + 1. Position is always accurate and sequential (1, 2, 3, ...) with no gaps. Position 1 is next in line.

### 2.2 Auto-Promotion
- Triggered immediately when a confirmed participant **withdraws** or is **cancelled**.
- The system locks the activity to prevent race conditions.
- The student at **Position 1** is moved to `REGISTERED` status.
- Their waitlist entry status changes to `PROMOTED`.

### 2.3 Expiration (Lazy Expiry)
- **Rule:** Waitlist entries are valid only during the registration period.
- **Trigger:** When `registration_close` time passes.
- **Effect:** All `WAITING` entries are marked `EXPIRED`.
- **Logic:** Checked during promotion attempts. If the window is closed, no one is promoted, and the list is expired.
- **Note:** This is separate from withdrawal deadlines. Waitlist expiration happens when registration closes, but withdrawals can still occur after registration closes (see Section 2.4).

### 2.4 Lockdown Periods
- **Withdrawal:** Allowed until `WITHDRAWAL_LOCKDOWN_HOURS` before activity **start** (`start_date - WITHDRAWAL_LOCKDOWN_HOURS`).
  - **Default:** 1 hour before activity starts (configured server-side in `WITHDRAWAL_LOCKDOWN_HOURS`).
  - **Important:** Withdrawal deadline is based on activity start date, NOT registration close date.
  - Students can withdraw even after `registration_close` has passed, as long as it's before the withdrawal deadline.
- **Leave Waitlist:** Allowed until `WITHDRAWAL_LOCKDOWN_HOURS` before activity **start** (`start_date - WITHDRAWAL_LOCKDOWN_HOURS`).
  - **Default:** 1 hour before activity starts (same as withdrawal, configured server-side).
  - Same deadline as withdrawal - based on activity start, not registration close.

---

## 3. API Endpoints

### 3.1 Register (or Join Waitlist)

**Endpoint:** `POST /api/activities/{activity_id}/register`

**Mechanism:** This endpoint uses an **asynchronous queue pattern** for high-concurrency registration handling.

**Flow:**
1. **Phase 1 (Synchronous):** Fast validation checks:
   - Activity exists and is PUBLISHED
   - Registration window is open (`registration_open` ≤ now ≤ `registration_close`)
   - User is not already registered or waitlisted
2. **Phase 2 (Asynchronous):** Request is queued:
   - Sets a pending key in Redis (prevents duplicate requests)
   - Pushes registration request to Redis Stream for background processing
   - Returns `202 Accepted` immediately
3. **Phase 3 (Background Worker):** Worker processes the request:
   - Acquires pessimistic lock on activity
   - Checks capacity and waitlist status
   - Registers student OR adds to waitlist
   - Removes pending key

**Response (202 Accepted):**
```json
{
  "request_id": "1234567890-0",
  "status": "PENDING",
  "message": "Registration request received. Processing your spot..."
}
```

**Client Behavior:**
- After receiving `202 Accepted`, poll `GET /api/activities/{activity_id}/for-student` to check final status
- The `registration_status` field will show:
  - `PENDING` → Request is being processed
  - `REGISTERED` → Successfully registered
  - `WAITLISTED` → Added to waitlist (includes position)
  - Other statuses → See error details

**Registration Logic (Background Worker):**
1. If spots available AND no one waiting → **Registers** (Status: `REGISTERED`)
2. If full OR waitlist has entries → **Joins Waitlist** (Status: `WAITING`) if enabled

**Error Responses (Synchronous):**
- `404 Not Found`: Activity doesn't exist
- `400 Bad Request`: "Registration closed" or "Activity not published"
- `409 Conflict`: "You are already registered" or "You are already on the waitlist"

---

### 3.2 Withdraw Registration

**Endpoint:** `POST /api/activities/{activity_id}/withdraw`

**Logic:**
1. Checks if `now < start_date - WITHDRAWAL_LOCKDOWN_HOURS` (deadline is based on activity start, NOT registration close).
2. Updates status to `WITHDRAWN`.
3. **Triggers Promotion:** Automatically checks waitlist and promotes the next person (if waitlist hasn't expired).

**Important:** Withdrawal can occur even after `registration_close` has passed, as long as it's before the withdrawal deadline (`start_date - WITHDRAWAL_LOCKDOWN_HOURS`).

**Response:**
```json
{
  "success": true,
  "message": "Successfully withdrawn from the activity.",
  "registration_id": 101
}
```

**Error Responses:**
- `400 Bad Request`: "Withdrawal deadline has passed." (Occurs when `now >= start_date - WITHDRAWAL_LOCKDOWN_HOURS`)

---

### 3.3 Leave Waitlist

**Endpoint:** `POST /api/activities/{activity_id}/waitlist/leave`

**Logic:**
1. Checks if `now < start_date - LOCKDOWN_HOURS`.
2. Updates waitlist entry status to `CANCELLED`.
3. **Note:** Does NOT reorder positions. Gaps in position numbers (e.g., 1, 3, 4) are expected and handled by the system.

**Response:**
```json
{
  "success": true,
  "message": "Successfully removed from the waitlist.",
  "waitlist_entry_id": 55
}
```

---

### 3.4 Get My Registrations & Waitlist

**Endpoint:** `GET /api/me/registrations`

**Description:** Returns current user's registration and waitlist history.

**Query Parameters:**
- `include_withdrawn` (optional, default: `false`): Include withdrawn and cancelled registrations

**Response:**
```json
{
  "registrations": [
    {
      "id": 101,
      "activity_id": 5,
      "status": "REGISTERED",
      "activity_title": "Python Workshop",
      "registered_at": "..."
    }
  ],
  "waitlist_entries": [
    {
      "id": 55,
      "activity_id": 8,
      "status": "WAITING",
      "position": 2,
      "activity_title": "Design Seminar",
      "joined_at": "..."
    }
  ],
  "total_registered": 1,
  "total_waitlisted": 1
}
```

---

### 3.5 Cancel Registration (President/Admin Only)

**Endpoint:** `POST /api/activities/{activity_id}/registrations/{student_id}/cancel`

**Permission:** President or Admin (activity owner)

**Logic:**
1. Verifies user has permission to manage the activity
2. Finds active registration (REGISTERED status)
3. Updates status to `CANCELLED`
4. Records cancellation reason and who cancelled
5. **Triggers Promotion:** Automatically checks waitlist and promotes the next person

**Request Body:**
```json
{
  "reason": "Violation of activity rules"
}
```

**Response:**
```json
{
  "success": true,
  "message": "Registration cancelled for student 200.",
  "registration_id": 101,
  "student_id": 200,
  "cancelled_by": "user-123",
  "reason": "Violation of activity rules"
}
```

**Error Responses:**
- `404 Not Found`: "No active registration found"
- `403 Forbidden`: User doesn't have permission to manage this activity

---

## 4. State Transitions

### Registration States
| From | To | Trigger |
|------|----|---------|
| `(None)` | `REGISTERED` | User registers (spots available) or Promoted from waitlist. |
| `REGISTERED` | `WITHDRAWN` | User withdraws before deadline. |
| `REGISTERED` | `CANCELLED` | Admin/President cancels registration. |

### Waitlist States
| From | To | Trigger |
|------|----|---------|
| `(None)` | `WAITING` | User registers (activity full). |
| `WAITING` | `PROMOTED` | Spot opens (withdrawal/cancellation). Moved to Registration table. |
| `WAITING` | `CANCELLED` | User leaves waitlist. |
| `WAITING` | `EXPIRED` | Registration period closes. |

---

## 5. FAQs

**Q: What happens if I withdraw?**
A: You are removed from the active list. The system immediately checks the waitlist. If someone is waiting, they are promoted to take your spot.

**Q: Can I re-register after withdrawing?**
A: **No.** Once withdrawn, you cannot register again for the same activity (Status: `WITHDRAWN` prevents re-entry).

**Q: How do I know my waitlist position?**
A: Call `GET /api/activities/{id}/for-student` or `GET /api/me/registrations`. The `position` field tells you your place in line (e.g., Position 1 means you are next). Note that position numbers may have gaps after promotions, but the system uses `joined_at` timestamp for true FIFO ordering.

**Q: Why did I get a 202 Accepted instead of immediate registration?**
A: The registration endpoint uses an asynchronous queue pattern to handle high concurrency safely. After receiving `202 Accepted`, poll `GET /api/activities/{id}/for-student` to check your final status (`PENDING`, `REGISTERED`, or `WAITLISTED`).

**Q: What if there's a spot available but I'm still added to the waitlist?**
A: This happens when there are people already waiting in the waitlist. The system ensures FIFO fairness by reserving available spots for those already in line. You'll be promoted automatically when it's your turn.
