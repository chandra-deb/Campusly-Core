# Backend API Fix Proposal: Registration Status for `/activities/{id}/for-student`

**Date:** 2025-01-XX  
**Priority:** High  
**Status:** Proposal  
**Related Issue:** Registered users cannot withdraw after registration closes

---

## 📋 Executive Summary

The `/activities/{activity_id}/for-student` endpoint currently returns `'REGISTRATION_CLOSED'` status for **already-registered users** when `registration_close` date has passed. This prevents the frontend from showing the withdraw button, even though withdrawal is allowed until the withdrawal deadline (based on activity start, not registration close).

**Proposed Fix:** The endpoint should return `'REGISTERED'` status for users who have an active registration, regardless of whether `registration_close` has passed. The withdrawal deadline check should only happen when the user attempts to withdraw, not when viewing the activity.

---

## 🔍 Current Problem

### What's Happening Now

1. **User registers** for an activity before `registration_close` → Status: `'REGISTERED'` ✅
2. **Registration period closes** (`registration_close` date passes)
3. **User views activity** → Backend returns Status: `'REGISTRATION_CLOSED'` ❌
4. **Frontend sees** `'REGISTRATION_CLOSED'` → Shows "Registration Closed" button (disabled)
5. **User cannot withdraw** even though withdrawal is still allowed (before withdrawal deadline)

### Why This Is Wrong

According to the API documentation (`waitlist_and_registration.md` Section 2.4):

> **Withdrawal:** Allowed until `WITHDRAWAL_LOCKDOWN_HOURS` before activity **start** (`start_date - WITHDRAWAL_LOCKDOWN_HOURS`).
> 
> **Important:** Withdrawal deadline is based on activity start date, **NOT registration close date**.
> 
> Students can withdraw even after `registration_close` has passed, as long as it's before the withdrawal deadline.

**The registration status should reflect the user's actual registration state, not whether new registrations are accepted.**

---

## 📊 Current API Behavior Analysis

### Endpoint: `GET /api/activities/{activity_id}/for-student`

**Current Response Structure:**
```json
{
  "id": 1,
  "title": "Winter Coding Bootcamp",
  "registration_close": "2025-01-15T23:59:59",
  "start_date": "2025-01-20T09:00:00",
  "registration_status": {
    "status": "REGISTRATION_CLOSED",  // ❌ WRONG for registered users
    "waitlist_position": null
  }
}
```

**Frontend Model (Flutter):**
```dart
class StudentRegistrationStatus {
  final String status;  // Expected values: 'REGISTERED', 'WAITLISTED', 'NOT_REGISTERED', etc.
  final int? waitlistPosition;
  
  bool get canWithdraw => status == 'REGISTERED';  // This returns false if status is 'REGISTRATION_CLOSED'
}
```

**Frontend Button Logic:**
```dart
if (controller.canWithdraw) {
  // Show withdraw button
} else if (status == 'REGISTRATION_CLOSED') {
  // Show "Registration Closed" button (disabled)
}
```

### Problem Flow Diagram

```
┌─────────────────────────────────────────────────────────┐
│ User is REGISTERED (has active registration)            │
│ registration_close date passes                          │
└────────────────────┬────────────────────────────────────┘
                    │
                    ▼
┌─────────────────────────────────────────────────────────┐
│ Backend returns: status = 'REGISTRATION_CLOSED'        │
│ ❌ This is incorrect - user is still registered!      │
└────────────────────┬────────────────────────────────────┘
                    │
                    ▼
┌─────────────────────────────────────────────────────────┐
│ Frontend: canWithdraw = false                          │
│ Frontend shows: "Registration Closed" (disabled)      │
│ ❌ User cannot withdraw even though it's allowed!     │
└─────────────────────────────────────────────────────────┘
```

---

## ✅ Proposed Solution

### Core Principle

**The `registration_status.status` field should reflect the user's actual registration state, not whether new registrations are accepted.**

### Status Determination Logic

The backend should determine status in this priority order:

1. **Check if user has active registration** → Return `'REGISTERED'`
2. **Check if user is on waitlist** → Return `'WAITLISTED'` (with position)
3. **Check if user previously withdrew** → Return `'PREVIOUSLY_WITHDRAWN'`
4. **Check if registration period is open** → Return `'NOT_REGISTERED'` (can register)
5. **Check if registration period is closed** → Return `'REGISTRATION_CLOSED'` (cannot register)
6. **Check if activity is full** → Return `'CAPACITY_FULL'` (can join waitlist if enabled)
7. **Check if waitlist is full** → Return `'WAITLIST_FULL'`
8. **Check if activity ended** → Return `'ACTIVITY_ENDED'`
9. **Default** → Return `'NOT_AVAILABLE'`

### Key Change

**Before (Current - WRONG):**
```python
# Pseudo-code
if now > registration_close:
    return {"status": "REGISTRATION_CLOSED"}  # ❌ Wrong for registered users
```

**After (Proposed - CORRECT):**
```python
# Pseudo-code
if user_has_active_registration:
    return {"status": "REGISTERED"}  # ✅ Always return REGISTERED if user is registered
elif user_is_on_waitlist:
    return {"status": "WAITLISTED", "waitlist_position": position}
elif now > registration_close:
    return {"status": "REGISTRATION_CLOSED"}  # ✅ Only for non-registered users
```

---

## 📝 Expected Behavior Examples

### Scenario 1: Registered User After Registration Closes

**Timeline:**
- `registration_close`: 2025-01-15 23:59:59
- `start_date`: 2025-01-20 09:00:00
- `WITHDRAWAL_LOCKDOWN_HOURS`: 1 hour
- **Current time**: 2025-01-16 10:00:00 (after registration close, before withdrawal deadline)

**User State:** Has active `REGISTERED` registration

**Current Backend Response (WRONG):**
```json
{
  "registration_status": {
    "status": "REGISTRATION_CLOSED"  // ❌ Wrong
  }
}
```

**Proposed Backend Response (CORRECT):**
```json
{
  "registration_status": {
    "status": "REGISTERED"  // ✅ Correct - user is still registered
  }
}
```

**Frontend Behavior:**
- ✅ Shows "Withdraw" button (enabled)
- ✅ User can withdraw (until 2025-01-20 08:00:00)

---

### Scenario 2: Registered User After Withdrawal Deadline

**Timeline:**
- `start_date`: 2025-01-20 09:00:00
- `WITHDRAWAL_LOCKDOWN_HOURS`: 1 hour
- **Current time**: 2025-01-20 08:30:00 (less than 1 hour before start)

**User State:** Has active `REGISTERED` registration

**Proposed Backend Response:**
```json
{
  "registration_status": {
    "status": "REGISTERED"  // ✅ Still REGISTERED
  }
}
```

**Frontend Behavior:**
- ✅ Shows "Withdrawal Closed" button (disabled)
- ✅ Frontend checks withdrawal deadline client-side: `timeUntilStart < 60 minutes`
- ✅ If user tries to withdraw, backend `/withdraw` endpoint will reject with 400 error

**Note:** The frontend handles the withdrawal deadline UI check. The backend `/withdraw` endpoint already validates the deadline and returns 400 if passed.

---

### Scenario 3: Non-Registered User After Registration Closes

**Timeline:**
- `registration_close`: 2025-01-15 23:59:59
- **Current time**: 2025-01-16 10:00:00 (after registration close)

**User State:** No registration, not on waitlist

**Proposed Backend Response:**
```json
{
  "registration_status": {
    "status": "REGISTRATION_CLOSED"  // ✅ Correct - cannot register
  }
}
```

**Frontend Behavior:**
- ✅ Shows "Registration Closed" button (disabled)

---

### Scenario 4: Waitlisted User After Registration Closes

**Timeline:**
- `registration_close`: 2025-01-15 23:59:59
- **Current time**: 2025-01-16 10:00:00 (after registration close)

**User State:** On waitlist with `WAITING` status

**Proposed Backend Response:**
```json
{
  "registration_status": {
    "status": "WAITLISTED",  // ✅ Correct - user is on waitlist
    "waitlist_position": 3
  }
}
```

**Frontend Behavior:**
- ✅ Shows "Leave Waitlist" button (enabled, until withdrawal deadline)
- ✅ Shows waitlist position badge

**Note:** Waitlist entries expire when registration closes (per API docs Section 2.3), but the status should still be `'WAITLISTED'` until the entry is actually expired. The backend should handle expiration separately.

---

## 🔧 Implementation Details

### Status Priority Logic (Recommended)

```python
def get_registration_status(activity, student_id):
    """
    Determine student's registration status for an activity.
    
    Priority order:
    1. Active registration → REGISTERED
    2. Active waitlist entry → WAITLISTED
    3. Previously withdrawn → PREVIOUSLY_WITHDRAWN
    4. Registration open → NOT_REGISTERED
    5. Registration closed → REGISTRATION_CLOSED
    6. Activity full → CAPACITY_FULL
    7. Waitlist full → WAITLIST_FULL
    8. Activity ended → ACTIVITY_ENDED
    9. Default → NOT_AVAILABLE
    """
    now = datetime.now()
    
    # Priority 1: Check for active registration
    registration = get_active_registration(activity.id, student_id)
    if registration and registration.status == 'REGISTERED':
        return {
            "status": "REGISTERED",
            "waitlist_position": None
        }
    
    # Priority 2: Check for active waitlist entry
    waitlist_entry = get_active_waitlist_entry(activity.id, student_id)
    if waitlist_entry and waitlist_entry.status == 'WAITING':
        return {
            "status": "WAITLISTED",
            "waitlist_position": waitlist_entry.position
        }
    
    # Priority 3: Check if previously withdrawn
    if has_withdrawn_registration(activity.id, student_id):
        return {
            "status": "PREVIOUSLY_WITHDRAWN",
            "waitlist_position": None
        }
    
    # Priority 4-9: Check activity state (only for non-registered users)
    if activity.end_date < now:
        return {"status": "ACTIVITY_ENDED", "waitlist_position": None}
    
    if activity.registration_close and now > activity.registration_close:
        return {"status": "REGISTRATION_CLOSED", "waitlist_position": None}
    
    if activity.registration_open and now < activity.registration_open:
        return {"status": "NOT_REGISTERED", "waitlist_position": None}
    
    if activity.is_full:
        if activity.has_waitlist and not activity.waitlist_is_full:
            return {"status": "CAPACITY_FULL", "waitlist_position": None}
        elif activity.waitlist_is_full:
            return {"status": "WAITLIST_FULL", "waitlist_position": None}
        else:
            return {"status": "CAPACITY_FULL", "waitlist_position": None}
    
    return {"status": "NOT_REGISTERED", "waitlist_position": None}
```

### Key Points

1. **Always check registration/waitlist status FIRST** before checking dates
2. **Registration status is independent of registration_close date** for registered users
3. **Withdrawal deadline validation** happens in `/withdraw` endpoint, not in status determination
4. **Waitlist expiration** should be handled separately (mark entries as `EXPIRED`, but status determination should check for active entries)

---

## 🧪 Test Cases

### Test Case 1: Registered User After Registration Closes
- **Setup:** User registered before `registration_close`, now viewing after `registration_close`
- **Expected:** `status: "REGISTERED"`
- **Frontend Result:** Shows "Withdraw" button

### Test Case 2: Registered User After Withdrawal Deadline
- **Setup:** User registered, now < 1 hour before `start_date`
- **Expected:** `status: "REGISTERED"`
- **Frontend Result:** Shows "Withdrawal Closed" button (frontend checks deadline)
- **Backend Validation:** `/withdraw` endpoint should return 400 if called

### Test Case 3: Non-Registered User After Registration Closes
- **Setup:** User never registered, viewing after `registration_close`
- **Expected:** `status: "REGISTRATION_CLOSED"`
- **Frontend Result:** Shows "Registration Closed" button (disabled)

### Test Case 4: Waitlisted User After Registration Closes
- **Setup:** User on waitlist, viewing after `registration_close`
- **Expected:** `status: "WAITLISTED"` (if entry not expired)
- **Frontend Result:** Shows "Leave Waitlist" button

### Test Case 5: Previously Withdrawn User
- **Setup:** User withdrew, viewing activity
- **Expected:** `status: "PREVIOUSLY_WITHDRAWN"`
- **Frontend Result:** Shows "Previously Withdrawn" button (disabled)

---

## 📋 Status Value Reference

### Valid Status Values

| Status | Description | When Returned |
|--------|-------------|---------------|
| `REGISTERED` | User has active registration | User has `REGISTERED` registration (regardless of dates) |
| `WAITLISTED` | User is on waitlist | User has active `WAITING` waitlist entry |
| `NOT_REGISTERED` | User can register | Registration open, spots available, user not registered |
| `REGISTRATION_CLOSED` | Cannot register | Registration period closed, user not registered |
| `CAPACITY_FULL` | Activity full, can join waitlist | Activity full, waitlist enabled, user not registered |
| `WAITLIST_FULL` | Activity and waitlist full | Both full, user not registered |
| `PREVIOUSLY_WITHDRAWN` | User withdrew, cannot re-register | User has `WITHDRAWN` registration |
| `ACTIVITY_ENDED` | Activity has ended | `end_date` has passed |
| `PENDING` | Registration processing | Async registration in progress |
| `NOT_AVAILABLE` | Activity not available | Activity not published, etc. |

---

## 🎯 Benefits of This Fix

1. **Simplifies Frontend Logic**
   - Frontend can trust backend status completely
   - No need to check `registration_close` date separately
   - Single source of truth

2. **Correct User Experience**
   - Registered users can withdraw as intended
   - Aligns with API documentation
   - Consistent behavior

3. **Maintainability**
   - Clear separation of concerns
   - Status reflects actual state, not business rules
   - Easier to debug and test

4. **Future-Proof**
   - Easy to add new status values
   - Business rules can change without breaking frontend
   - Withdrawal deadline logic stays in `/withdraw` endpoint

---

## 🔄 Migration Notes

### Breaking Changes
- **None** - This is a bug fix, not a breaking change
- Existing frontend code will work correctly after fix

### Backward Compatibility
- All existing status values remain valid
- No new status values added
- Only the logic for determining status changes

---

## 📞 Questions or Concerns?

If you have questions about this proposal, please contact the Flutter team. We're happy to discuss implementation details or provide additional examples.

---

## ✅ Acceptance Criteria

This fix is complete when:

- [ ] Registered users see `'REGISTERED'` status even after `registration_close` passes
- [ ] Withdrawal button appears for registered users (until withdrawal deadline)
- [ ] Non-registered users see `'REGISTRATION_CLOSED'` after `registration_close` passes
- [ ] All test cases pass
- [ ] API documentation updated (if needed)

---

**Thank you for your time and consideration!** 🙏

