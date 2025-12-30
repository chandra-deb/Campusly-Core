# Flutter Migration Guide: Activity Registration Optimization

## Overview
We have optimized the Activity Registration system to handle high-concurrency "Burst" traffic (e.g., thousands of students registering in the first minute).

The new system uses a **Hybrid Redis/Postgres** architecture.
- **Registration** is instant (handled by Redis).
- **Processing** happens in the background (Worker -> Postgres).
- **Withdrawal** happens in the Database (after processing).

---

## 🚨 Key UX Change: The "10-Minute Lockout"

To prevent data corruption and race conditions, **users cannot modify their registration while it is being processed.**

This means that immediately after registering, the user enters a **"Pending State"** for a few minutes (usually < 10 seconds, but up to 10 minutes under extreme load).

During this time:
1.  They show as **Registered** or **Waitlisted**.
2.  **ALL Actions** (Withdraw, Leave Waitlist) are **DISABLED**.
3.  Once the background worker syncs their data to the database, the actions are **ENABLED**.

---

## 🛠️ API Changes & Frontend Logic

### 1. `POST /register` (Instant Feedback)

The response now includes instant status information, including the waitlist position.

```json
{
  "status": "WAITLIST",
  "ticket_number": 55,
  "waitlist_position": 5, // <--- 🚀 NEW: Instant position feedback!
  "message": "Activity is full. You are #5 on the waitlist."
}
```

**UI Requirement:**
You can immediately show: "You are #5 on the waitlist" without waiting for a refresh.

### 2. `GET /activities/{id}/for-student`

The `registration_status` object has updated logic for `is_pending` and `actions`.

#### A. Handling `is_pending` (The Spinner)

*   **`is_pending: true`**: The user's registration is in the queue.
    *   **UI Requirement:** Show a "Syncing..." or "Processing..." indicator next to the status.
    *   **Context:** This happens immediately after `POST /register`.
*   **`is_pending: false`**: The state is final and synced.
    *   **UI Requirement:** Show the standard status (Registered, Withdrawn, etc.).

**Corner Case Logic:**
- If Status is `WITHDRAWN` or `CANCELLED`, `is_pending` will correctly be `false`. **Do NOT show a spinner for withdrawn users.**

#### B. Handling `actions` (The Buttons)

The backend now enforces the lockout by setting action flags to `false`.

```json
// Response Example (During Processing)
{
  "user_state": "REGISTERED",
  "is_pending": true,
  "actions": {
    "can_register": false,
    "can_withdraw": false,      // <--- DISABLED (Grey out button)
    "can_join_waitlist": false,
    "can_leave_waitlist": false // <--- DISABLED (Grey out button)
  }
}
```

**UI Requirement:**
You must strictly respect these booleans.
- If `can_withdraw` is `false`, **disable the Withdraw button**.
- If the user somehow clicks it, the API will return `404 Not Found` or `400 Bad Request` because the database record doesn't exist yet.

---

## 🚀 Bonus: Instant Waitlist Feedback (Even while Pending)

Even while the user is in the **Pending** state (`is_pending: true`), the API provides an **immediate waitlist position** if they are waitlisted.

*   **API Response:**
    ```json
    {
      "user_state": "WAITLISTED",
      "is_pending": true,
      "waitlist_position": 5,  // <--- Populated immediately from Redis!
      "actions": { ... all false ... }
    }
    ```

*   **Recommended UI:**
    > "Processing... You are **#5** on the waitlist."

**Note:** This position is a "Conservative Estimate" from Redis. After the background sync finishes, the real position from the database might actually be **better** (e.g., #4) if someone else withdrew in the meantime. It will never be worse.

---

## 🕵️ Transparency: Microsecond Precision

To prevent disputes about registration order, the public participant list now includes high-precision timestamps (including **microseconds**).

### `GET /activities/{id}/participants`

*   **Participants:** Now include `registered_at` (ISO 8601 with 6 decimal places).
*   **Waitlist:** Now include `joined_at` (ISO 8601 with 6 decimal places).

**Frontend Recommendation:**
Display the time in a format like `HH:mm:ss.SSSSSS` next to the student's name on the participants page. This allows students to see exactly why someone is ahead of them in line.


---

## 🔄 User Flow Examples

### Scenario 1: Successful Registration
1.  User clicks **"Register"**.
2.  App calls `POST /register`. Success (201).
3.  App refreshes `GET /for-student`.
4.  **Response:**
    *   `user_state`: `REGISTERED`
    *   `is_pending`: `true`
    *   `can_withdraw`: `false`
5.  **UI:** Shows "Registered (Processing...)" with a **Disabled** Withdraw button.
6.  *(Wait 5-10 seconds)* -> User pulls to refresh.
7.  **Response:**
    *   `user_state`: `REGISTERED`
    *   `is_pending`: `false`
    *   `can_withdraw`: `true`
8.  **UI:** Shows "Registered" with an **Active** Withdraw button.

### Scenario 2: Withdrawal
1.  User clicks **"Withdraw"**.
2.  App calls `POST /withdraw`. Success (200).
3.  App refreshes `GET /for-student`.
4.  **Response:**
    *   `user_state`: `PREVIOUSLY_WITHDRAWN`
    *   `is_pending`: `false` (Fixed!)
    *   `can_register`: `false`
5.  **UI:** Shows "Withdrawn". No spinner. Button is disabled (cannot re-register).

---

## 🧪 Testing Notes
To test the "Pending" state in development:
1.  Stop the background worker (`registration_worker.py`).
2.  Register for an activity.
3.  You will be stuck in the "Processing..." state with disabled buttons (simulating the burst backlog).
4.  Start the worker.
5.  Refresh. The state should clear and buttons should enable.