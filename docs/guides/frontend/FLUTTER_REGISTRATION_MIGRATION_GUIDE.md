# Flutter Registration Migration Guide (Atomic Refactor)

**Target Audience**: Flutter Frontend Team  
**Migration**: Async Polling → Atomic Instant Registration  
**Date**: December 26, 2025  
**Status**: **BREAKING CHANGE**

---

## 📋 Overview

We have refactored the registration system to handle high concurrency (bursts of 500+ users). The system has moved from a **Database-First** (Async) approach to a **Redis-First** (Atomic) approach.

### Key Changes:
1.  **Instant Results**: The `/register` endpoint now returns the final status (`REGISTERED` or `WAITLIST`) immediately. **No more polling required.**
2.  **Safety Window**: Fresh registrations enter a 10-minute "Syncing" period where they cannot be withdrawn or cancelled while the background worker persists data to PostgreSQL.
3.  **New Response Schema**: A simplified atomic response object.

---

## 🔄 1. Registration Endpoint Change

### Before (❌ OLD WAY)
1.  Call `POST /register`.
2.  Receive `202 Accepted` + `request_id`.
3.  Start timer/polling `GET /for-student` every 2 seconds.
4.  Wait for status to change from `PENDING` to `REGISTERED`.

### After (✅ NEW WAY)
1.  Call `POST /register`.
2.  Receive `201 Created` + `RegistrationAtomicResponse` immediately (~20ms).
3.  Show success/waitlist screen instantly.

#### New Response Schema (`RegistrationAtomicResponse`)
```json
{
  "status": "REGISTERED", // or "WAITLIST"
  "ticket_number": 105,
  "registered_at": "2025-12-26T13:00:00.123456Z",
  "activity_id": 10,
  "student_id": 5,
  "message": "Successfully registered!"
}
```

---

## 🛡️ 2. Handling the "Syncing" State (UX)

When a user registers, they are "locked in" for **10 minutes**. During this time, the backend returns `is_pending: true` in the activity detail status.

### Status API Update: `GET /activities/{id}/for-student`

The backend now handles the "Override" logic for you. If a user is in the 10-minute sync window:
1.  `user_state` will be `REGISTERED` or `WAITLISTED`.
2.  `is_pending` will be `true`.
3.  `actions.can_withdraw` will be `false`.
4.  `actions.can_leave_waitlist` will be `false`.

### Recommended UI Implementation:

```dart
// Logic for Status Badge
if (status.userState == UserRegistrationState.registered) {
  if (status.isPending) {
    return StatusBadge(
      text: "SPOT SECURED",
      color: Colors.blue,
      icon: Icons.sync,
      tooltip: "Your spot is confirmed! Please wait a few minutes before managing your registration."
    );
  } else {
    return StatusBadge(text: "REGISTERED", color: Colors.green);
  }
}
```

---

## 💻 Flutter Code Examples

### 1. Updated Registration Call

```dart
Future<void> handleRegister(int activityId) async {
  try {
    final response = await apiClient.post('/activities/$activityId/register');
    
    if (response.statusCode == 201) {
      final result = RegistrationAtomicResponse.fromJson(jsonDecode(response.body));
      
      // ✅ SUCCESS: Navigate to result screen immediately
      if (result.status == "REGISTERED") {
        showSuccessDialog("You're in! Ticket #${result.ticket_number}");
      } else {
        showWaitlistDialog("You are on the waitlist. Position: ${result.ticket_number - limit}");
      }
    }
  } catch (e) {
    showError(e.toString());
  }
}
```

### 2. Action Button Logic (Strict Enforcement)

**Do not** try to enable "Withdraw" manually if `is_pending` is true. The backend `/withdraw` endpoint will reject the request if the database record hasn't been created yet.

```dart
Widget buildWithdrawButton(RegistrationStatus status) {
  return ElevatedButton(
    // Backend now controls this boolean strictly
    onPressed: status.actions.canWithdraw ? () => onWithdraw() : null, 
    child: Text(status.isPending ? "Syncing..." : "Withdraw"),
  );
}
```

---

## ❓ FAQ

**Q: Why is the "Withdraw" button disabled for 10 minutes?**  
A: To ensure absolute data integrity. Redis confirms the spot instantly, but the Database Worker needs time to save the record. If a user withdraws *before* the record is in the DB, the system would fail to find the registration to delete it.

**Q: Do I still need to check `is_pending`?**  
A: Yes, use it to show a "Syncing" or "Processing" indicator so the user knows why they can't withdraw yet.

**Q: What if the app crashes during the 10 minutes?**  
A: No problem. When the app restarts and calls `GET /for-student`, the backend will still see the Redis "Receipt" and return `is_pending: true` until the 10 minutes expire.

---

## ✅ Migration Checklist

- [ ] Remove `RegistrationQueuedResponse` model (Legacy).
- [ ] Add `RegistrationAtomicResponse` model.
- [ ] Remove all polling logic (`Interval` / `Timer`) from the Registration screen.
- [ ] Update `RegistrationStatus` model to include `is_pending`.
- [ ] Update UI to disable buttons based on `actions` booleans.
- [ ] Add "Syncing..." UI state for `is_pending == true`.

---
**Last Updated**: December 26, 2025  
**Backend API Version**: v0.2.0 (High-Concurrency Edition)
