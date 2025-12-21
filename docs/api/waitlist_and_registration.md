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
- **Registration:** Direct enrollment if `current_participants < max_participants`.
- **Waitlist:** Added if `current_participants >= max_participants` and `has_waitlist` is true.
- **Queue Order:** Determined by `joined_at` timestamp (earliest first).
- **Position:** 1-based index. Position 1 is next in line.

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

### 2.4 Lockdown Periods
- **Withdrawal:** Allowed until `WITHDRAWAL_LOCKDOWN_HOURS` (default: 24h) before activity start.
- **Leave Waitlist:** Allowed until `WITHDRAWAL_LOCKDOWN_HOURS` before activity start.

---

## 3. API Endpoints

### 3.1 Register (or Join Waitlist)

**Endpoint:** `POST /api/activities/{activity_id}/register`

**Logic:**
1. Checks if activity is PUBLISHED and registration window is open.
2. Checks if user is already registered or waitlisted.
3. If spots available → **Registers** (Status: `REGISTERED`).
4. If full → **Joins Waitlist** (Status: `WAITING`) if enabled.

**Response (Success - Registered):**
```json
{
  "success": true,
  "message": "Successfully registered for the activity!",
  "is_registered": true,
  "registration": {
    "id": 101,
    "activity_id": 5,
    "student_id": 200,
    "status": "REGISTERED",
    "registered_at": "2025-01-10T14:30:00Z"
  }
}
```

**Response (Success - Added to Waitlist):**
```json
{
  "success": true,
  "message": "Activity is full. You have been added to the waitlist at position 3.",
  "is_registered": false,
  "waitlist_entry": {
    "id": 55,
    "activity_id": 5,
    "student_id": 200,
    "position": 3,
    "status": "WAITING",
    "joined_at": "2025-01-10T14:35:00Z"
  }
}
```

**Error Responses:**
- `409 Conflict`: "You are already registered" or "You are already on the waitlist".
- `400 Bad Request`: "Registration closed" or "Activity full and waitlist full".

---

### 3.2 Withdraw Registration

**Endpoint:** `POST /api/activities/{activity_id}/withdraw`

**Logic:**
1. Checks if `now < start_date - LOCKDOWN_HOURS`.
2. Updates status to `WITHDRAWN`.
3. **Triggers Promotion:** Automatically checks waitlist and promotes the next person.

**Response:**
```json
{
  "success": true,
  "message": "Successfully withdrawn from the activity.",
  "registration_id": 101
}
```

**Error Responses:**
- `400 Bad Request`: "Withdrawal deadline has passed."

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

**Description:** Returns current user's history.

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
A: Call `GET /activities/{id}/for-student` or `GET /me/registrations`. The `position` field tells you your place in line (e.g., Position 1 means you are next).
