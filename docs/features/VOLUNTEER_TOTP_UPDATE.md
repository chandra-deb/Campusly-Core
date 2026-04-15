# 🔄 Volunteer QR Token Update — Frontend Changes Required

## TL;DR
**Token rotation interval changed from 10s to 5s.** Frontend must regenerate QR every 5 seconds instead of waiting for interval change.

---

## What Changed

### Backend (✅ Already Done)
- `ROTATION_INTERVAL_SECONDS`: 10s → **5s**
- Grace window: ±1 interval → **backward only** (1 previous interval)
- Max token lifetime: ~15s → **~10s**

### Frontend (🚨 TODO)
You need to update the **VolunteerTokenGenerator** and **QR refresh timer** in the shift controller.

---

## Frontend Changes Required

### 1. Update Token Generation Interval

**File:** `lib/app/data/models/volunteer_models.dart`

```dart
// CHANGE THIS:
static const int rotationIntervalSeconds = 10;

// TO THIS:
static const int rotationIntervalSeconds = 5;
```

### 2. Update QR Refresh Timer (if not already dynamic)

**File:** `lib/app/modules/volunteer/controllers/volunteer_shift_controller.dart`

The QR code should refresh **every 5 seconds**, not when the interval changes.

**Before** (if it was interval-based):
```dart
// Refresh only when interval changes (was ~10s apart)
void _updateQR() {
  final newInterval = _tokenGenerator.getCurrentInterval();
  if (newInterval != _currentInterval) {
    _currentInterval = newInterval;
    _regenerateQR();  // Only happens every 10s
  }
}
```

**After** (time-based refresh):
```dart
// Refresh every 5 seconds regardless of interval
// The token changes every 5 seconds, QR updates every 5 seconds

Timer.periodic(Duration(seconds: 5), (_) {
  _regenerateQR();  // Called every 5 seconds
});
```

---

## How It Works Now

### Token Timeline
```
Time:       0-4s    5-9s    10-14s   15-19s
Interval:    0       1        2        3
QR shows: token(0) token(1) token(2) token(3)
```

### Max Token Lifetime: ~10 Seconds
- Token is valid for **current interval + 1 previous** only
- Older tokens are rejected
- More secure than before (15s → 10s)

### Student Experience
- QR rotates visually **every 5 seconds** (more responsive feel)
- Same scanning behavior — just scan and submit
- If they wait >10 seconds, the token expires (as intended)

---

## Testing Checklist

- [ ] QR regenerates every **5 seconds** (check timestamp in QR data)
- [ ] Volunteer can scan and mark attendance
- [ ] Student scanning works with tokens from this and previous interval only
- [ ] Tokens >10s old are rejected by backend
- [ ] Time sync detection still works (if clock is >15s off, shows warning)

---

## Why This Change?

✅ **Faster expiration** — tokens only live ~10s instead of ~15s (more secure)  
✅ **Better UX** — QR visually updates every 5s (feels more dynamic)  
✅ **Same security** — HMAC tokens unchanged, just rotate faster  
✅ **Clock drift tolerance** — still accepts ~5s clock drift (backward only)

---

## Questions?

- Token generation algorithm: Unchanged (still HMAC-SHA256)
- Secret key format: Unchanged (still 64-char hex)
- QR payload format: Unchanged (still `?t=v&w={id}&v={id}&k={token}`)
- Grace period: Only backward (handles volunteer's clock being slow)

**No frontend API changes needed** — just the timer duration.
