# Backend Counter-Proposal: Enhanced Registration Status Response

**Date:** 2025-01-XX  
**Priority:** High  
**Status:** ✅ Agreed  
**From:** Backend Team  
**To:** Frontend (Flutter) Team  
**Related:** `registration-status-fix-proposal.md`

---

## 📋 Executive Summary

We've reviewed the frontend team's proposal and **fully agree with the core diagnosis**. The bug is real and the priority order fix is correct.

However, we propose an **enhanced response structure** that provides richer information, eliminating the need for the frontend to calculate withdrawal deadlines or infer available actions from status values.

**Key Enhancements:**
1. Split the overloaded `status` field into `user_state` + `activity_state`
2. Add explicit `can_withdraw` boolean with `withdrawal_deadline`
3. Add `can_leave_waitlist` for waitlisted users
4. Frontend derives "Completed" display from `user_state == REGISTERED && activity_state == ACTIVITY_ENDED`

---

## 🔍 Root Cause Analysis

Looking at the current implementation in `app/services/activity_service.py`:

```python
# Current (BUGGY) decision order:
# 1. Activity not PUBLISHED/ACTIVE → NOT_AVAILABLE
# 2. Activity end_date passed → ACTIVITY_ENDED        ← Checked TOO EARLY
# 3. Registration closed → REGISTRATION_CLOSED        ← BUG: Before checking user state!
# 4. Student previously withdrew → PREVIOUSLY_WITHDRAWN
# 5. Student is registered → REGISTERED
# 6. Student is on waitlist → WAITLISTED
# ...
```

**The Problem:** Steps 2 and 3 short-circuit before we ever check the user's actual registration status (steps 4-6).

**The Fix:** Check user-specific state FIRST, then fall back to activity-level state.

---

## ✅ What We Agree On

| Frontend Proposal | Our Position |
|-------------------|--------------|
| Status should reflect user's state, not registration availability | ✅ **Fully agree** |
| Check registration/waitlist status BEFORE dates | ✅ **Fully agree** |
| `PREVIOUSLY_WITHDRAWN` is a valid permanent state | ✅ **Fully agree** (users cannot re-register) |
| Withdrawal deadline validation stays in `/withdraw` endpoint | ✅ **Fully agree** |
| Waitlist expiration handled by background job | ✅ **Already implemented** via `SchedulerService` |

---

## 🚀 Enhanced Response Structure

### Current Response (Limited)

```json
{
  "registration_status": {
    "status": "REGISTERED",
    "waitlist_position": null
  }
}
```

**Problems:**
- Frontend must calculate `withdrawal_deadline` from `start_date - WITHDRAWAL_LOCKDOWN_HOURS`
- Frontend must maintain business logic for `canWithdraw`
- Single `status` field is overloaded (user state vs. activity state)

### Proposed Response (Enhanced)

```json
{
  "registration_status": {
    "user_state": "REGISTERED",
    "activity_state": "REGISTRATION_CLOSED",
    "waitlist_position": null,
    
    "actions": {
      "can_register": false,
      "can_join_waitlist": false,
      "can_withdraw": true,
      "can_leave_waitlist": false
    },
    
    "deadlines": {
      "withdrawal_deadline": "2025-01-20T08:00:00Z"
    }
  }
}
```

**Benefits:**
- ✅ `user_state` answers: "What is my registration state?"
- ✅ `activity_state` answers: "What's the activity's registration period state?"
- ✅ `actions` answers: "What can I do right now?" (no frontend business logic needed)
- ✅ `deadlines` enables countdown timers without calculations

---

## 📊 Field Definitions

### `user_state` (Required)

The student's personal registration state. **This is what determines the primary UI.**

| Value | Description | Primary UI |
|-------|-------------|------------|
| `NOT_REGISTERED` | No registration or waitlist entry | "Register" button |
| `REGISTERED` | Active registration exists | "Withdraw" button (or "Completed" if activity ended) |
| `WAITLISTED` | On waitlist (WAITING status) | "Leave Waitlist" button |
| `PREVIOUSLY_WITHDRAWN` | Withdrew, cannot re-register | "Previously Withdrawn" (disabled) |

> **Note:** There is no `COMPLETED` state. The "Completed" display is derived by the frontend when `user_state == REGISTERED && activity_state == ACTIVITY_ENDED`. This keeps `user_state` as a pure registration state, while "completed" is a UI concept combining two fields.

### `activity_state` (Required)

The activity's registration period state. **Used for informational display.**

| Value | Description | Secondary UI (badge/info) |
|-------|-------------|---------------------------|
| `REGISTRATION_OPEN` | Registration period is open | (no badge needed) |
| `REGISTRATION_CLOSED` | Registration period has ended | "Registration Closed" badge |
| `CAPACITY_FULL` | No seats, but waitlist available | "Full - Waitlist Available" |
| `WAITLIST_FULL` | No seats AND waitlist is full | "Full" badge |
| `ACTIVITY_ENDED` | Activity end_date has passed | "Ended" badge |
| `NOT_AVAILABLE` | Activity not published/active | "Not Available" |

### `actions` (Required)

Explicit booleans for what the user can do. **Frontend uses these directly.**

| Field | Type | Description |
|-------|------|-------------|
| `can_register` | `boolean` | Can click "Register" (not registered, registration open, seats available) |
| `can_join_waitlist` | `boolean` | Can click "Join Waitlist" (not registered, activity full, waitlist has space) |
| `can_withdraw` | `boolean` | Can click "Withdraw" (registered, before withdrawal deadline) |
| `can_leave_waitlist` | `boolean` | Can click "Leave Waitlist" (waitlisted, before deadline) |

### `deadlines` (Optional)

Only included when relevant (user is registered or waitlisted).

| Field | Type | Description |
|-------|------|-------------|
| `withdrawal_deadline` | `datetime \| null` | Last moment to withdraw (ISO 8601) |

### `waitlist_position` (Optional)

Only populated when `user_state` is `WAITLISTED`.

---

## 📝 Response Examples

### Example 1: Registered User, Registration Closed, Can Still Withdraw

**Scenario:** User registered before deadline. Registration period closed. Activity starts in 5 hours.

```json
{
  "registration_status": {
    "user_state": "REGISTERED",
    "activity_state": "REGISTRATION_CLOSED",
    "waitlist_position": null,
    "actions": {
      "can_register": false,
      "can_join_waitlist": false,
      "can_withdraw": true,
      "can_leave_waitlist": false
    },
    "deadlines": {
      "withdrawal_deadline": "2025-01-20T08:00:00Z"
    }
  }
}
```

**Frontend renders:**
- Primary: "Withdraw" button (enabled)
- Info: "Registration Closed" badge
- Countdown: "Withdraw by 8:00 AM"

---

### Example 2: Registered User, Within Lockdown Period

**Scenario:** User is registered. Less than 1 hour until activity starts.

```json
{
  "registration_status": {
    "user_state": "REGISTERED",
    "activity_state": "REGISTRATION_CLOSED",
    "waitlist_position": null,
    "actions": {
      "can_register": false,
      "can_join_waitlist": false,
      "can_withdraw": false,
      "can_leave_waitlist": false
    },
    "deadlines": {
      "withdrawal_deadline": "2025-01-20T08:00:00Z"
    }
  }
}
```

**Frontend renders:**
- Primary: "Withdrawal Closed" button (disabled)
- Info: "Registration Closed" badge

---

### Example 3: Registered User, Activity Ended (Frontend shows "Completed") ✨

**Scenario:** User was registered. Activity has ended.

```json
{
  "registration_status": {
    "user_state": "REGISTERED",
    "activity_state": "ACTIVITY_ENDED",
    "waitlist_position": null,
    "actions": {
      "can_register": false,
      "can_join_waitlist": false,
      "can_withdraw": false,
      "can_leave_waitlist": false
    },
    "deadlines": {
      "withdrawal_deadline": null
    }
  }
}
```

**Frontend derives "Completed":**
```dart
bool get isCompleted => userState == 'REGISTERED' && activityState == 'ACTIVITY_ENDED';
```

**Frontend renders:**
- Primary: "Completed" badge (green, celebratory) ✨
- Can link to attendance history, certificates, etc.

---

### Example 4: Non-Registered User, Activity Ended

**Scenario:** User never registered. Activity has ended.

```json
{
  "registration_status": {
    "user_state": "NOT_REGISTERED",
    "activity_state": "ACTIVITY_ENDED",
    "waitlist_position": null,
    "actions": {
      "can_register": false,
      "can_join_waitlist": false,
      "can_withdraw": false,
      "can_leave_waitlist": false
    },
    "deadlines": {
      "withdrawal_deadline": null
    }
  }
}
```

**Frontend renders:**
- Primary: "Activity Ended" (greyed out)
- No action available

**Contrast with Example 3:** Non-registered users see "Activity Ended", while registered users see "Completed" — both derive their display from the same two fields.

---

### Example 5: Waitlisted User, Can Leave

**Scenario:** User is on waitlist at position 3. Activity starts in 2 hours.

```json
{
  "registration_status": {
    "user_state": "WAITLISTED",
    "activity_state": "REGISTRATION_CLOSED",
    "waitlist_position": 3,
    "actions": {
      "can_register": false,
      "can_join_waitlist": false,
      "can_withdraw": false,
      "can_leave_waitlist": true
    },
    "deadlines": {
      "withdrawal_deadline": "2025-01-20T08:00:00Z"
    }
  }
}
```

**Frontend renders:**
- Primary: "Leave Waitlist" button (enabled)
- Badge: "Position #3"
- Info: "Registration Closed"

---

### Example 6: Previously Withdrawn User

**Scenario:** User withdrew earlier. Cannot re-register (business rule).

```json
{
  "registration_status": {
    "user_state": "PREVIOUSLY_WITHDRAWN",
    "activity_state": "REGISTRATION_OPEN",
    "waitlist_position": null,
    "actions": {
      "can_register": false,
      "can_join_waitlist": false,
      "can_withdraw": false,
      "can_leave_waitlist": false
    },
    "deadlines": {
      "withdrawal_deadline": null
    }
  }
}
```

**Frontend renders:**
- Primary: "Previously Withdrawn" (disabled, greyed out)
- Info: Can show "You withdrew from this activity" tooltip

---

### Example 7: Non-Registered, Can Register

**Scenario:** User not registered. Registration open. Seats available.

```json
{
  "registration_status": {
    "user_state": "NOT_REGISTERED",
    "activity_state": "REGISTRATION_OPEN",
    "waitlist_position": null,
    "actions": {
      "can_register": true,
      "can_join_waitlist": false,
      "can_withdraw": false,
      "can_leave_waitlist": false
    },
    "deadlines": {
      "withdrawal_deadline": null
    }
  }
}
```

**Frontend renders:**
- Primary: "Register" button (enabled) — uses `actions.can_register`

---

### Example 8: Non-Registered, Activity Full, Can Join Waitlist

**Scenario:** No seats left, but waitlist has space.

```json
{
  "registration_status": {
    "user_state": "NOT_REGISTERED",
    "activity_state": "CAPACITY_FULL",
    "waitlist_position": null,
    "actions": {
      "can_register": false,
      "can_join_waitlist": true,
      "can_withdraw": false,
      "can_leave_waitlist": false
    },
    "deadlines": {
      "withdrawal_deadline": null
    }
  }
}
```

**Frontend renders:**
- Primary: "Join Waitlist" button (enabled) — uses `actions.can_join_waitlist`
- Info: "Activity Full" badge

---

## 🔧 Backend Implementation: New Decision Tree

```python
def get_registration_status_v2(activity, student_id, now):
    """
    Enhanced registration status with separated concerns.
    
    NEW PRIORITY ORDER:
    1. Check if activity is available (PUBLISHED/ACTIVE)
    2. Get user's registration/waitlist records (do this ONCE)
    3. Determine user_state (user-specific)
    4. Determine activity_state (activity-level)
    5. Calculate actions (can_withdraw, can_leave_waitlist)
    6. Build response
    """
    
    # Step 1: Activity availability check
    if activity.status not in (PUBLISHED, ACTIVE):
        return build_response(
            user_state="NOT_REGISTERED",
            activity_state="NOT_AVAILABLE"
        )
    
    # Step 2: Fetch user's records (single query)
    registration = get_registration(activity.id, student_id)
    waitlist_entry = get_waitlist_entry(activity.id, student_id)
    
    # Step 3: Determine user_state (USER-SPECIFIC - CHECK FIRST!)
    if registration:
        if registration.status == WITHDRAWN:
            user_state = "PREVIOUSLY_WITHDRAWN"
        elif registration.status == REGISTERED:
            user_state = "REGISTERED"  # Frontend derives "Completed" when activity_state == ACTIVITY_ENDED
    elif waitlist_entry and waitlist_entry.status == WAITING:
        user_state = "WAITLISTED"
    else:
        user_state = "NOT_REGISTERED"
    
    activity_ended = activity.end_date < now
    
    # Step 4: Determine activity_state (ACTIVITY-LEVEL)
    if activity_ended:
        activity_state = "ACTIVITY_ENDED"
    elif activity.registration_close and now > activity.registration_close:
        activity_state = "REGISTRATION_CLOSED"
    elif is_full(activity):
        if has_waitlist_space(activity):
            activity_state = "CAPACITY_FULL"
        else:
            activity_state = "WAITLIST_FULL"
    else:
        activity_state = "REGISTRATION_OPEN"
    
    # Step 5: Calculate actions
    withdrawal_deadline = activity.start_date - timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)
    within_deadline = now < withdrawal_deadline
    
    # All four action booleans
    can_register = (
        user_state == "NOT_REGISTERED" and 
        activity_state == "REGISTRATION_OPEN"
    )
    can_join_waitlist = (
        user_state == "NOT_REGISTERED" and 
        activity_state == "CAPACITY_FULL"  # Means waitlist has space
    )
    can_withdraw = (user_state == "REGISTERED" and within_deadline)
    can_leave_waitlist = (user_state == "WAITLISTED" and within_deadline)
    
    # Step 6: Build response
    return {
        "user_state": user_state,
        "activity_state": activity_state,
        "waitlist_position": waitlist_entry.position if user_state == "WAITLISTED" else None,
        "actions": {
            "can_register": can_register,
            "can_join_waitlist": can_join_waitlist,
            "can_withdraw": can_withdraw,
            "can_leave_waitlist": can_leave_waitlist
        },
        "deadlines": {
            "withdrawal_deadline": withdrawal_deadline.isoformat() if user_state in ("REGISTERED", "WAITLISTED") else None
        }
    }
```

---

## 🔄 Migration & Compatibility

### Decision: Clean Break (No Backward Compatibility)

We will **remove the legacy `status` field** entirely and use the new structure. Frontend and backend will coordinate deployment.

```json
{
  "registration_status": {
    "user_state": "REGISTERED",
    "activity_state": "REGISTRATION_CLOSED",
    "waitlist_position": null,
    "actions": { ... },
    "deadlines": { ... }
  }
}
```

**Rationale:** No need to maintain two response formats. Cleaner API, less confusion.

---

## 📋 Updated Schema Definition

```python
class RegistrationStatusActions(BaseModel):
    """All possible actions a user can take. Frontend uses these directly for button states."""
    can_register: bool          # Can click "Register"
    can_join_waitlist: bool     # Can click "Join Waitlist"  
    can_withdraw: bool          # Can click "Withdraw"
    can_leave_waitlist: bool    # Can click "Leave Waitlist"

class RegistrationStatusDeadlines(BaseModel):
    withdrawal_deadline: Optional[datetime] = None

class StudentRegistrationStatusResponse(BaseModel):
    """New response schema (replaces old single-status response)."""
    user_state: UserRegistrationState
    activity_state: ActivityRegistrationState
    waitlist_position: Optional[int] = None
    actions: RegistrationStatusActions
    deadlines: RegistrationStatusDeadlines
```

New enums:

```python
class UserRegistrationState(str, Enum):
    """The user's personal registration state (pure, no derived states)."""
    NOT_REGISTERED = "NOT_REGISTERED"
    REGISTERED = "REGISTERED"
    WAITLISTED = "WAITLISTED"
    PREVIOUSLY_WITHDRAWN = "PREVIOUSLY_WITHDRAWN"
    # NOTE: No COMPLETED state - frontend derives this from REGISTERED + ACTIVITY_ENDED

class ActivityRegistrationState(str, Enum):
    """The activity's registration period state."""
    REGISTRATION_OPEN = "REGISTRATION_OPEN"
    REGISTRATION_CLOSED = "REGISTRATION_CLOSED"
    CAPACITY_FULL = "CAPACITY_FULL"
    WAITLIST_FULL = "WAITLIST_FULL"
    ACTIVITY_ENDED = "ACTIVITY_ENDED"
    NOT_AVAILABLE = "NOT_AVAILABLE"
```

---

## 🎯 Frontend Simplification

### Before (Complex Logic)

```dart
class RegistrationStatusController {
  bool get canWithdraw {
    if (status != 'REGISTERED') return false;
    
    // Frontend must know WITHDRAWAL_LOCKDOWN_HOURS = 1
    final deadline = activity.startDate.subtract(Duration(hours: 1));
    return DateTime.now().isBefore(deadline);
  }
  
  String get buttonText {
    switch (status) {
      case 'REGISTERED':
        if (canWithdraw) return 'Withdraw';
        return 'Withdrawal Closed';
      case 'REGISTRATION_CLOSED':
        // BUG: What if user is registered? This is wrong!
        return 'Registration Closed';
      // ... many more cases
    }
  }
}
```

### After (Simple)

```dart
class RegistrationStatusController {
  // All actions come directly from backend - no business logic needed!
  bool get canRegister => registrationStatus.actions.canRegister;
  bool get canJoinWaitlist => registrationStatus.actions.canJoinWaitlist;
  bool get canWithdraw => registrationStatus.actions.canWithdraw;
  bool get canLeaveWaitlist => registrationStatus.actions.canLeaveWaitlist;
  
  // "Completed" is derived from the combination of user_state and activity_state
  bool get isCompleted => 
      registrationStatus.userState == 'REGISTERED' && 
      registrationStatus.activityState == 'ACTIVITY_ENDED';
  
  String get buttonText {
    // Handle "Completed" first (derived state)
    if (isCompleted) {
      return 'Completed';  // ✨ Derived from REGISTERED + ACTIVITY_ENDED
    }
    
    switch (registrationStatus.userState) {
      case 'REGISTERED':
        return canWithdraw ? 'Withdraw' : 'Withdrawal Closed';
      case 'WAITLISTED':
        return canLeaveWaitlist ? 'Leave Waitlist' : 'Waitlist Locked';
      case 'PREVIOUSLY_WITHDRAWN':
        return 'Previously Withdrawn';
      case 'NOT_REGISTERED':
        return _getNotRegisteredButtonText();
    }
  }
  
  String _getNotRegisteredButtonText() {
    // Use action booleans directly!
    if (canRegister) return 'Register';
    if (canJoinWaitlist) return 'Join Waitlist';
    
    // Fallback to activity_state for disabled states
    switch (registrationStatus.activityState) {
      case 'WAITLIST_FULL': return 'Full';
      case 'REGISTRATION_CLOSED': return 'Registration Closed';
      case 'ACTIVITY_ENDED': return 'Activity Ended';
      default: return 'Not Available';
    }
  }
}
```

> **Design Decision:** "Completed" is not a backend state — it's a **derived UI concept**. 
> The backend provides pure states (`user_state`, `activity_state`), and the frontend 
> combines them for display. This is intentional because:
> - `can_withdraw`, `can_register`, etc. require business logic → Backend provides them
> - "Completed" is just an AND of two fields → Frontend can easily derive it
> - Keeps `user_state` enum clean and focused on registration states only

---

## ✅ Acceptance Criteria (Updated)

### Bug Fix (Must Have)
- [ ] Registered users see `user_state: "REGISTERED"` after `registration_close`
- [ ] Registered users see `user_state: "REGISTERED"` + `activity_state: "ACTIVITY_ENDED"` after activity ends
- [ ] Waitlisted users see `user_state: "WAITLISTED"` after `registration_close`
- [ ] Non-registered users see `activity_state: "REGISTRATION_CLOSED"` appropriately

### Backend Enhancements (Should Have)
- [ ] `actions.can_register` is `true` when user can register
- [ ] `actions.can_join_waitlist` is `true` when activity full but waitlist has space
- [ ] `actions.can_withdraw` correctly reflects withdrawal deadline
- [ ] `actions.can_leave_waitlist` correctly reflects deadline
- [ ] `deadlines.withdrawal_deadline` is populated for registered/waitlisted users

### Frontend Requirements
- [ ] Derive "Completed" display from `user_state == REGISTERED && activity_state == ACTIVITY_ENDED`
- [ ] Show "Completed" badge (green, celebratory) for completed activities
- [ ] Show "Activity Ended" for non-registered users when `activity_state == ACTIVITY_ENDED`

### Tests
- [ ] All 8 example scenarios pass
- [ ] Edge case: User registered, exactly at withdrawal deadline
- [ ] Edge case: User registered, activity status changes to CANCELLED

---

## 📐 Responsibility Matrix

| Concept | Who Calculates | Why |
|---------|----------------|-----|
| `user_state` | **Backend** | Requires DB queries for registration/waitlist records |
| `activity_state` | **Backend** | Requires DB queries for capacity counts |
| `can_register` | **Backend** | Requires checking user state + activity state + capacity |
| `can_join_waitlist` | **Backend** | Requires checking user state + waitlist availability |
| `can_withdraw` | **Backend** | Requires `WITHDRAWAL_LOCKDOWN_HOURS` constant (business logic) |
| `can_leave_waitlist` | **Backend** | Same as above |
| `withdrawal_deadline` | **Backend** | Same as above |
| "Completed" display | **Frontend** | Simple AND of two fields already provided (`user_state == REGISTERED && activity_state == ACTIVITY_ENDED`) |
| Button text/styling | **Frontend** | UI concern |

---

## 🤝 Decisions Made

| Discussion Point | Decision |
|------------------|----------|
| **Backward compatibility** | ❌ Not needed. Clean break with new structure. |
| **Additional actions** | ✅ Added `can_register` and `can_join_waitlist` for symmetry. |
| **Activity cancelled state** | ❌ Not needed. Students cannot see cancelled activities. |
| **"Completed" UI text** | Frontend decides wording ("Completed", "Participated", etc.) |

---

## 📅 Proposed Timeline

| Phase | Task | Duration |
|-------|------|----------|
| 1 | Backend: Implement new response structure | 2 days |
| 2 | Backend: Write tests for all scenarios | 1 day |
| 3 | Frontend: Update models and controllers | 2 days |
| 4 | Integration testing | 1 day |
| 5 | Deploy to staging | 1 day |
| 6 | Production release | 1 day |

---

**Looking forward to your feedback!** 🚀

— Backend Team

