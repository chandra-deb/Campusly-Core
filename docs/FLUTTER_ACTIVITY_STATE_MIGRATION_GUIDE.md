# Flutter Migration Guide: REGISTRATION_NOT_STARTED State

**Date:** January 6, 2026  
**Backend Commit:** `4dda334`  
**Impact:** Medium - UI text changes required

---

## 🎯 What Changed

The activity registration status API now returns a **new state** to distinguish between:
- Registration **hasn't opened yet** (NEW: `REGISTRATION_NOT_STARTED`)
- Registration **has ended** (existing: `REGISTRATION_CLOSED`)

Previously, both scenarios incorrectly returned `REGISTRATION_CLOSED`, causing confusion.

---

## 📊 API Response Changes

### Before
```json
{
  "user_state": "NOT_REGISTERED",
  "activity_state": "REGISTRATION_CLOSED",  // ❌ Ambiguous - not open yet OR ended?
  "actions": {
    "can_register": false,
    "can_join_waitlist": false
  }
}
```

### After
```json
{
  "user_state": "NOT_REGISTERED",
  "activity_state": "REGISTRATION_NOT_STARTED",  // ✅ Clear - not open yet
  "actions": {
    "can_register": false,
    "can_join_waitlist": false
  }
}
```

---

## 🔧 Required Changes

### 1. Update Enum Definition

Add the new state to your `ActivityRegistrationState` enum:

```dart
// lib/models/activity_registration_state.dart

enum ActivityRegistrationState {
  @JsonValue('REGISTRATION_NOT_STARTED')
  registrationNotStarted,  // ← ADD THIS
  
  @JsonValue('REGISTRATION_OPEN')
  registrationOpen,
  
  @JsonValue('REGISTRATION_CLOSED')
  registrationClosed,
  
  @JsonValue('CAPACITY_FULL')
  capacityFull,
  
  @JsonValue('WAITLIST_FULL')
  waitlistFull,
  
  @JsonValue('ACTIVITY_ENDED')
  activityEnded,
  
  @JsonValue('NOT_AVAILABLE')
  notAvailable,
}
```

### 2. Update UI Display Logic

**Before:**
```dart
// ❌ OLD - Shows same message for "not open yet" and "ended"
String getStatusMessage(ActivityRegistrationState state) {
  switch (state) {
    case ActivityRegistrationState.registrationOpen:
      return 'Register now!';
    case ActivityRegistrationState.registrationClosed:
      return 'Registration closed';  // Ambiguous!
    case ActivityRegistrationState.capacityFull:
      return 'Full - Waitlist available';
    // ...
  }
}
```

**After:**
```dart
// ✅ NEW - Clear distinction between states
String getStatusMessage(ActivityRegistrationState state, DateTime? registrationOpen) {
  switch (state) {
    case ActivityRegistrationState.registrationNotStarted:
      if (registrationOpen != null) {
        final opens = DateFormat('MMM d, h:mm a').format(registrationOpen);
        return 'Opens $opens';  // "Opens Jan 10, 2:00 PM"
      }
      return 'Registration not open yet';
      
    case ActivityRegistrationState.registrationOpen:
      return 'Register now!';
      
    case ActivityRegistrationState.registrationClosed:
      return 'Registration has ended';  // Now unambiguous
      
    case ActivityRegistrationState.capacityFull:
      return 'Full - Waitlist available';
      
    case ActivityRegistrationState.waitlistFull:
      return 'Full - No spots available';
      
    case ActivityRegistrationState.activityEnded:
      return 'Activity completed';
      
    case ActivityRegistrationState.notAvailable:
      return 'Not available';
  }
}
```

### 3. Update Badge/Chip Colors

Add visual distinction for the new state:

```dart
Color getStatusColor(ActivityRegistrationState state) {
  switch (state) {
    case ActivityRegistrationState.registrationNotStarted:
      return Colors.blue;  // ← ADD THIS (info color)
      
    case ActivityRegistrationState.registrationOpen:
      return Colors.green;
      
    case ActivityRegistrationState.registrationClosed:
      return Colors.grey;  // Now only for "ended"
      
    case ActivityRegistrationState.capacityFull:
      return Colors.orange;
      
    case ActivityRegistrationState.waitlistFull:
      return Colors.red;
      
    case ActivityRegistrationState.activityEnded:
      return Colors.grey.shade700;
      
    case ActivityRegistrationState.notAvailable:
      return Colors.grey.shade400;
  }
}
```

### 4. Update Icon Selection (Optional)

```dart
IconData getStatusIcon(ActivityRegistrationState state) {
  switch (state) {
    case ActivityRegistrationState.registrationNotStarted:
      return Icons.schedule;  // ← Clock icon for "coming soon"
      
    case ActivityRegistrationState.registrationOpen:
      return Icons.check_circle;
      
    case ActivityRegistrationState.registrationClosed:
      return Icons.cancel;  // Now clearly means "ended"
      
    // ... other cases
  }
}
```

---

## 🎨 UI Examples

### Activity Card Widget

```dart
Widget buildActivityStatusBadge(ActivityDetailResponse activity) {
  final state = activity.registrationStatus.activityState;
  
  return Container(
    padding: EdgeInsets.symmetric(horizontal: 12, vertical: 6),
    decoration: BoxDecoration(
      color: getStatusColor(state).withOpacity(0.1),
      borderRadius: BorderRadius.circular(16),
      border: Border.all(color: getStatusColor(state)),
    ),
    child: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(getStatusIcon(state), size: 16, color: getStatusColor(state)),
        SizedBox(width: 4),
        Text(
          getStatusMessage(state, activity.registrationOpen),
          style: TextStyle(
            color: getStatusColor(state),
            fontWeight: FontWeight.w600,
            fontSize: 12,
          ),
        ),
      ],
    ),
  );
}
```

### Countdown Timer (Enhanced UX)

For `REGISTRATION_NOT_STARTED`, show a countdown:

```dart
Widget buildRegistrationCountdown(DateTime registrationOpen) {
  return StreamBuilder<Duration>(
    stream: Stream.periodic(Duration(seconds: 1), (_) {
      return registrationOpen.difference(DateTime.now());
    }),
    builder: (context, snapshot) {
      if (!snapshot.hasData) return SizedBox.shrink();
      
      final remaining = snapshot.data!;
      if (remaining.isNegative) {
        return Text('Registration open!');
      }
      
      final days = remaining.inDays;
      final hours = remaining.inHours % 24;
      final minutes = remaining.inMinutes % 60;
      
      return Column(
        children: [
          Icon(Icons.timer, color: Colors.blue),
          SizedBox(height: 8),
          Text(
            'Opens in',
            style: TextStyle(fontSize: 12, color: Colors.grey),
          ),
          Text(
            days > 0 
              ? '$days days, $hours hours'
              : '$hours hours, $minutes minutes',
            style: TextStyle(
              fontSize: 16,
              fontWeight: FontWeight.bold,
              color: Colors.blue,
            ),
          ),
        ],
      );
    },
  );
}
```

---

## 🧪 Testing Checklist

- [ ] Enum parses `REGISTRATION_NOT_STARTED` without errors
- [ ] UI shows "Opens on X" for activities not yet open
- [ ] UI shows "Registration ended" for closed activities
- [ ] Badge colors distinguish between not-started (blue) and closed (grey)
- [ ] No crashes when receiving the new state
- [ ] Countdown timer works correctly (if implemented)

---

## 📝 Backend Compatibility

| Backend Version | Frontend Support |
|----------------|------------------|
| Before `4dda334` | Returns `REGISTRATION_CLOSED` for both cases (confusing) |
| After `4dda334` | Returns `REGISTRATION_NOT_STARTED` or `REGISTRATION_CLOSED` (clear) |

**Migration Strategy:**
- ✅ Safe to deploy frontend first (backend still works, just less clear)
- ✅ Safe to deploy backend first (frontend will treat unknown state as closed - graceful degradation)
- ⚠️ For best UX, deploy both together

**Fallback Handling:**
```dart
ActivityRegistrationState parseState(String value) {
  try {
    return ActivityRegistrationState.values.firstWhere(
      (e) => e.toString().split('.').last == value,
    );
  } catch (e) {
    // Unknown state - treat as closed for safety
    return ActivityRegistrationState.registrationClosed;
  }
}
```

---

## 💡 UX Improvement Ideas

1. **Add reminder functionality**: Let users set a notification for when registration opens
2. **Show registration window**: Display both open and close dates upfront
3. **Color-coded timeline**: Visual timeline showing where we are in the registration lifecycle
4. **Smart sorting**: Show "opening soon" activities before "already closed" ones in lists

---

## 🔗 Related Documentation

- [Backend Commit](../commits/4dda334) - Full implementation details
- [API Response Schema](./api/activity_registration_status.md)
- [Enum Documentation](../app/models/enums.py)

---

## ❓ Questions?

Contact the backend team or check:
- `/api/activities/{id}/for-student` endpoint documentation
- OpenAPI docs at `http://localhost:8000/docs`
