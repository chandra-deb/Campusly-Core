# Flutter Waitlist Leave Restriction Migration Guide

**Target Audience**: Flutter Frontend Team  
**Migration**: Add support for `PREVIOUSLY_LEFT_WAITLIST` state  
**Date**: January 2025  
**Breaking Change**: No (additive only)

---

## 🎯 Overview

The backend now prevents users who previously left a waitlist from re-registering or re-joining the waitlist. This adds a new user state: `PREVIOUSLY_LEFT_WAITLIST`.

### What Changed:
- ✅ New user state: `PREVIOUSLY_LEFT_WAITLIST`
- ✅ Backend blocks registration if user previously left waitlist
- ✅ Status API returns new state when applicable

### Impact:
- **Low** - Only affects users who left a waitlist
- **Additive** - No breaking changes to existing functionality
- **UI Update Required** - Handle new state in registration status UI

---

## 🔄 What Changed

### New User State

The `UserRegistrationState` enum now includes:

```dart
enum UserRegistrationState {
  NOT_REGISTERED,
  REGISTERED,
  WAITLISTED,
  PREVIOUSLY_WITHDRAWN,
  PREVIOUSLY_LEFT_WAITLIST,  // ← NEW
}
```

### API Response

The `GET /api/activities/{id}/for-student` endpoint may now return:

```json
{
  "registration_status": {
    "user_state": "PREVIOUSLY_LEFT_WAITLIST",
    "activity_state": "REGISTRATION_OPEN",
    "actions": {
      "can_register": false,
      "can_join_waitlist": false,
      "can_withdraw": false,
      "can_leave_waitlist": false
    }
  }
}
```

---

## 📦 Model Updates

### Update Your Enum/Model

```dart
// lib/models/user_registration_state.dart
enum UserRegistrationState {
  notRegistered,
  registered,
  waitlisted,
  previouslyWithdrawn,
  previouslyLeftWaitlist,  // ← ADD THIS

  // Factory method for parsing from API
  factory UserRegistrationState.fromString(String value) {
    switch (value) {
      case 'NOT_REGISTERED':
        return UserRegistrationState.notRegistered;
      case 'REGISTERED':
        return UserRegistrationState.registered;
      case 'WAITLISTED':
        return UserRegistrationState.waitlisted;
      case 'PREVIOUSLY_WITHDRAWN':
        return UserRegistrationState.previouslyWithdrawn;
      case 'PREVIOUSLY_LEFT_WAITLIST':  // ← ADD THIS
        return UserRegistrationState.previouslyLeftWaitlist;
      default:
        throw ArgumentError('Unknown UserRegistrationState: $value');
    }
  }

  String toApiString() {
    switch (this) {
      case UserRegistrationState.notRegistered:
        return 'NOT_REGISTERED';
      case UserRegistrationState.registered:
        return 'REGISTERED';
      case UserRegistrationState.waitlisted:
        return 'WAITLISTED';
      case UserRegistrationState.previouslyWithdrawn:
        return 'PREVIOUSLY_WITHDRAWN';
      case UserRegistrationState.previouslyLeftWaitlist:  // ← ADD THIS
        return 'PREVIOUSLY_LEFT_WAITLIST';
    }
  }
}
```

---

## 💻 UI Updates

### Registration Status Widget

Update your registration status handling to include the new state:

```dart
Widget buildRegistrationButton(RegistrationStatus status) {
  switch (status.userState) {
    case UserRegistrationState.notRegistered:
      if (status.actions.canRegister) {
        return ElevatedButton(
          onPressed: () => registerForActivity(),
          child: Text('Register'),
        );
      }
      if (status.actions.canJoinWaitlist) {
        return ElevatedButton(
          onPressed: () => joinWaitlist(),
          child: Text('Join Waitlist'),
        );
      }
      return _buildDisabledButton('Not Available');
      
    case UserRegistrationState.registered:
      if (status.actions.canWithdraw) {
        return ElevatedButton(
          onPressed: () => withdrawFromActivity(),
          child: Text('Withdraw'),
        );
      }
      return _buildDisabledButton('Withdrawal Deadline Passed');
      
    case UserRegistrationState.waitlisted:
      if (status.actions.canLeaveWaitlist) {
        return ElevatedButton(
          onPressed: () => leaveWaitlist(),
          child: Text('Leave Waitlist'),
        );
      }
      return _buildDisabledButton('Leave Waitlist Deadline Passed');
      
    case UserRegistrationState.previouslyWithdrawn:
      return _buildDisabledButton('Previously Withdrawn');
      
    case UserRegistrationState.previouslyLeftWaitlist:  // ← ADD THIS
      return _buildDisabledButton('Previously Left Waitlist');
      
    default:
      return _buildDisabledButton('Not Available');
  }
}

Widget _buildDisabledButton(String message) {
  return ElevatedButton(
    onPressed: null,
    child: Text(message),
  );
}
```

### Status Display

Update any status display widgets:

```dart
String getStatusMessage(RegistrationStatus status) {
  switch (status.userState) {
    case UserRegistrationState.notRegistered:
      return 'You can register for this activity';
    case UserRegistrationState.registered:
      return 'You are registered for this activity';
    case UserRegistrationState.waitlisted:
      return 'You are on the waitlist (Position ${status.waitlistPosition})';
    case UserRegistrationState.previouslyWithdrawn:
      return 'You previously withdrew from this activity';
    case UserRegistrationState.previouslyLeftWaitlist:  // ← ADD THIS
      return 'You previously left the waitlist for this activity';
    default:
      return 'Status unknown';
  }
}
```

---

## 🔧 Migration Steps

### Step 1: Update Enum/Model (5 minutes)
1. Add `PREVIOUSLY_LEFT_WAITLIST` to your `UserRegistrationState` enum
2. Update `fromString()` factory method
3. Update `toApiString()` method (if used)

### Step 2: Update UI Components (10 minutes)
1. Add case for `previouslyLeftWaitlist` in registration button widget
2. Add case in status message widget
3. Test with mock data

### Step 3: Test (5 minutes)
1. Test registration flow for normal users (should work as before)
2. Test with user who left waitlist (should show disabled button)
3. Verify error handling

### Step 4: Deploy
1. Deploy updated app
2. Monitor for any issues

**Total Time**: ~20 minutes

---

## ✅ Testing Checklist

- [ ] Enum/model updated with new state
- [ ] Registration button handles new state (shows disabled)
- [ ] Status message displays correctly for new state
- [ ] Error handling works (if API returns unexpected state)
- [ ] Existing functionality still works (regression test)

---

## 🐛 Common Issues

### Issue: "Unknown UserRegistrationState" Error

**Problem**: App crashes when parsing API response.

**Solution**: Ensure you added `PREVIOUSLY_LEFT_WAITLIST` to your `fromString()` method.

```dart
// ✅ Correct
case 'PREVIOUSLY_LEFT_WAITLIST':
  return UserRegistrationState.previouslyLeftWaitlist;
```

### Issue: Button Still Shows "Register"

**Problem**: UI doesn't handle new state, shows default case.

**Solution**: Add explicit case for `previouslyLeftWaitlist` in your switch statement.

---

## 📚 Related Documentation

- [Registration Status API](./api/activities_api_flutter.md#get-activity-for-student)
- [User Registration States](../decisions/0004-student-registration-status-calculation.md)

---

## 🆘 Support

If you encounter issues:

1. Check that enum includes `PREVIOUSLY_LEFT_WAITLIST`
2. Verify switch statements handle all cases
3. Check API response format matches expected structure
4. Contact backend team with:
   - API endpoint used
   - Response received
   - Error message (if any)

---

**Last Updated**: January 2025  
**API Version**: v1.0.0  
**Migration Deadline**: None (additive change, backward compatible)

