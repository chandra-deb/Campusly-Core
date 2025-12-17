# Topic: Attendance System Design

## Summary

Designing QR-based attendance systems for educational institutions, including anti-cheating strategies, validation flows, and extensible architecture.

## Key Learnings

### Threat Modeling First
Before building, think like an attacker:
1. **Screenshot sharing** — Send QR photo to absent friends
2. **Phone collector** — One person brings multiple phones
3. **Early leaver** — Scan check-in, then leave immediately
4. **Token leaker** — QR gets posted on social media
5. **Location spoofer** — Fake GPS if geolocation is used

### Layered Defense Principle
No single anti-cheat measure is foolproof. Combine multiple:

| Layer | Measure | Effectiveness |
|-------|---------|---------------|
| 1 | Multiple windows per session | ⭐⭐⭐⭐ |
| 2 | Time-bound QR codes | ⭐⭐⭐⭐ |
| 3 | Duplicate scan prevention | ⭐⭐⭐⭐⭐ |
| 4 | Registration verification | ⭐⭐⭐⭐ |
| 5 | Rotating QR (future) | ⭐⭐⭐⭐⭐ |
| 6 | Verification codes (future) | ⭐⭐⭐⭐⭐ |

### Why Multiple Windows is MVP-Worthy
- **Simple**: Already supported by data model
- **Effective**: Can't be in two places at once
- **Privacy-friendly**: No location/device tracking
- **Extensible**: Other measures add on top

### Validation Order
Order matters for security and UX:
1. Token exists (fast fail for invalid QR)
2. Student registered (authorization)
3. Window active (business rule)
4. Time valid (business rule)
5. Not duplicate (integrity)

### Dual Closing Mechanism
Windows should close two ways:
- **Automatic**: `NOW > closes_at` — always works
- **Manual**: `is_active = false` — president control

Check both: `is_active = true AND NOW <= closes_at`

## Code Patterns

### Secure Token Generation
```python
import secrets

def generate_qr_token() -> str:
    """URL-safe, 43 characters, cryptographically secure."""
    return secrets.token_urlsafe(32)
```

### Exception-Based Error Handling (Preferred)
Raise specific exceptions that map to HTTP status codes:
```python
# Service layer raises exceptions
if not window:
    raise NotFoundError("Invalid QR code.")  # → 404

if not is_registered:
    raise AuthorizationError("Not registered.")  # → 403

if not window.is_active:
    raise ValidationError("Window closed.")  # → 400

if existing_check:
    raise ConflictError("Already scanned.")  # → 409

# Success returns the model
return attendance_check
```

### Race Condition Safe Insert
```python
from sqlalchemy.exc import IntegrityError

try:
    session.add(attendance_check)
    await session.commit()
except IntegrityError:
    await session.rollback()
    raise ConflictError("Already scanned.")
```

### Time Window Check
```python
now = datetime.utcnow()
if now < window.opens_at:
    raise ValidationError("QR not yet active")
if now > window.closes_at:
    raise ValidationError("QR expired")
```

## Common Mistakes

### Model-Service Mismatch
Services may be written before models are finalized. Always verify:
- ID types match (str vs int)
- Field names exist
- Foreign keys are correct

### Forgetting Registration Check
Easy to skip for "simplicity" but critical for security. Always verify student is registered before recording attendance.

### Single Point of Failure
Don't rely on just one anti-cheat measure. Combine multiple layers.

### Race Condition on Check-Then-Insert
```
❌ WRONG: Check duplicate → Insert (gap allows race condition)
✅ RIGHT: Check duplicate → Try Insert → Catch IntegrityError
```
Database unique constraint is the ultimate safety net.

### Returning Dict Instead of Raising Exception
```python
# ❌ Old pattern (returns 200 for errors)
return {"success": False, "message": "Already scanned"}

# ✅ New pattern (proper HTTP status codes)
raise ConflictError("Already scanned")  # → 409
```

## Critical Insights

### Insight: Optimistic Locking Pattern
**Date:** 2025-12-02

**The Problem:**
Two simultaneous scan requests can both pass the duplicate check before either inserts.

**The Realization:**
The database unique constraint is already there — use it as a safety net! Wrap the insert in try/except and convert IntegrityError to ConflictError.

**Why It Matters:**
- Handles edge cases without complex locking
- Fast for the common case (no conflict)
- Database constraint is the source of truth

## Future Enhancements

### Rotating QR Codes
```python
def get_rotating_token(window_id: str, timestamp: datetime) -> str:
    """Token changes every 30 seconds."""
    interval = int(timestamp.timestamp()) // 30
    seed = f"{window.secret}:{interval}"
    return hashlib.sha256(seed.encode()).hexdigest()[:16]
```

### Verification Code
Display 3-digit code on projector that students must enter:
```python
def get_verification_code(window: AttendanceWindow) -> str:
    interval = int(datetime.utcnow().timestamp()) // 30
    seed = f"{window.verification_seed}:{interval}"
    hash_val = hashlib.sha256(seed.encode()).hexdigest()
    return str(int(hash_val[:8], 16) % 1000).zfill(3)
```

## Resources

- ADR: `docs/decisions/0003-mvp-attendance-anti-cheat-strategy.md`
- Feature doc: `docs/features/attendance.md`
- API doc: `docs/api/attendance.md`
- Architecture: `docs/architecture/attendance.md`

## Date Last Updated

2025-12-02
