---
layout: post
title: "Understanding Volunteer TOTP in CAMS (Beginner Friendly)"
date: 2026-04-07
categories: [backend, security, attendance]
tags: [totp, hmac, fastapi, qr, attendance, volunteer]
summary: "A beginner-friendly guide to how volunteer rotating QR validation works in CAMS, with real code snippets and API request flow."
draft: false
---

# Understanding Volunteer TOTP in CAMS (Beginner Friendly)

## Why I Wrote This

If you are new to backend development, TOTP and token validation can feel scary at first.
This article explains the **exact technology used in CAMS volunteer attendance** in a very simple way.

You will learn:

1. What interval, payload, token, and grace period actually mean.
2. How the backend checks current and previous interval.
3. How GET and POST requests work together in the real flow.
4. Why this design is secure and practical.

---

## Quick Mental Model

Think of volunteer QR as a classroom passcode that changes every 5 seconds.

1. Volunteer starts shift -> gets a secret.
2. Phone generates a short token from secret + current time bucket.
3. Student scans QR and sends token to backend.
4. Backend recomputes expected token and validates.

If the code is old, copied, or fake, it fails.

---

## The Core Technology

This system is **TOTP-style HMAC token validation**.

It is built on 4 pieces:

1. Secret key (per volunteer, per shift)
2. Interval (time bucket)
3. Payload (volunteer_id + window_id + interval)
4. HMAC-SHA256 token

### 1) Rotation and Grace Settings

From `app/utils/volunteer_token.py`:

```python
ROTATION_INTERVAL_SECONDS = 5
GRACE_INTERVALS = 1
```

Meaning:

1. Token changes every 5 seconds.
2. Backend accepts current interval and 1 previous interval.

---

## Unix Time and Interval (Time Bucket)

Unix time is just seconds since 1970-01-01 UTC.

Interval formula:

$$
interval = \left\lfloor \frac{unix\_time}{5} \right\rfloor
$$

From `app/utils/volunteer_token.py`:

```python
def get_current_interval() -> int:
	return int(time.time()) // ROTATION_INTERVAL_SECONDS
```

### Example

If unix time is `1712550007`:

$$
\left\lfloor 1712550007/5 \right\rfloor = 342510001
$$

At unix time `1712550011`:

$$
\left\lfloor 1712550011/5 \right\rfloor = 342510002
$$

So when time crosses each 5-second boundary, interval increments and token changes.

---

## Payload and Token Generation

From `app/utils/volunteer_token.py`:

```python
payload = f"{volunteer_id}:{window_id}:{interval}"
token = hmac.new(
	secret_key.encode('utf-8'),
	payload.encode('utf-8'),
	hashlib.sha256
).hexdigest()[:16]
```

Important idea:

1. Same secret + same payload -> same token.
2. Change volunteer_id/window_id/interval -> token changes.

That is why interval ties token to short time.

---

## How Validation Checks Current + Previous Interval

This is the exact part many juniors ask about.

From `app/utils/volunteer_token.py`:

```python
current_interval = get_current_interval()

for offset in range(GRACE_INTERVALS + 1):
	interval = current_interval - offset
	expected_token = generate_token_for_interval(
		secret_key,
		volunteer_id,
		window_id,
		interval
	)
	if hmac.compare_digest(provided_token.lower(), expected_token.lower()):
		return interval

return None
```

With `GRACE_INTERVALS = 1`:

1. `offset = 0` -> checks current interval token.
2. `offset = 1` -> checks previous interval token.

That is why two tokens can pass at one moment.

---

## Why People Say 5 + 5 = About 10 Seconds

Current window is 5 seconds.
Previous window is another 5 seconds.

So max accepted age is about:

$$
5s + 5s = 10s
$$

This gives small delay tolerance without making replay attacks easy.

---

## GET/POST Request Flow (Real CAMS Flow)

### Step A: Volunteer starts shift (GET)

Endpoint (from `app/api/endpoints/volunteer.py`):

```python
@router.get("/{session_id}/volunteer/start", response_model=StartShiftResponse)
async def start_shift(...):
	return await VolunteerService.start_shift(...)
```

Service logic (from `app/services/volunteer_service.py`):

```python
secret_key = generate_secret_key()
now = datetime.now(timezone.utc)
server_time = int(now.timestamp())

volunteer.secret_key = secret_key
volunteer.shift_started_at = now
...

return StartShiftResponse(
	assignment_id=volunteer.id,
	student_id=student_id,
	secret_key=secret_key,
	server_time=server_time,
	...
)
```

This gives frontend everything needed to generate rotating QR locally.

### Important identifier rule

From `app/schemas/volunteer.py`:

```python
# Use student_id for QR generation, NOT assignment_id
assignment_id: int
student_id: int
secret_key: str
```

---

### Step B: Student marks attendance (POST)

Endpoint (from `app/api/endpoints/attendance.py`):

```python
@router.post("/mark", response_model=AttendanceMarkResponse)
async def mark_attendance(request: AttendanceMarkRequest, ...):
	if request.type == "volunteer":
		return await AttendanceService.mark_attendance_volunteer(...)
```

Volunteer request shape (from `app/schemas/attendance.py`):

```python
class AttendanceMarkRequest(BaseModel):
	token: str
	type: Optional[str] = None
	window_id: Optional[int] = None
	volunteer_id: Optional[int] = None

	@model_validator(mode='after')
	def check_volunteer_mode_fields(self):
		if self.type == "volunteer":
			if not self.window_id:
				raise ValueError("window_id is required for volunteer mode")
			if not self.volunteer_id:
				raise ValueError("volunteer_id is required for volunteer mode")
		return self
```

Example payload:

```json
{
  "type": "volunteer",
  "window_id": 123,
  "volunteer_id": 456,
  "token": "a1b2c3d4e5f6g7h8"
}
```

---

## How Frontend Complements This Technology

Frontend and backend do the same token math, but for different purposes.

### What frontend does exactly

1. Frontend receives `secret_key` when volunteer starts shift.
2. Every 5 seconds, frontend computes interval:

$$
interval = \left\lfloor \frac{unix\_time}{5} \right\rfloor
$$

How frontend gets `unix_time`:

1. Basic way: read current device time in seconds.
2. Better way: calibrate with `server_time` from start-shift response.
3. Practical formula: `adjusted_unix_time = device_unix_time + (server_time - device_time_when_shift_started)`.

This keeps interval calculation stable even if the phone clock is slightly off.

3. Frontend builds payload string:

`volunteer_id:window_id:interval`

4. Frontend computes token:

`token = HMAC_SHA256(secret_key, payload)` then take first 16 hex chars.

5. Frontend shows QR containing related data (`type`, `window_id`, `volunteer_id`, `token`).

### What backend does after scan

1. Student app sends scanned data to backend.
2. Backend recomputes token from stored secret using:
	current interval and previous interval.
3. If one recomputed token matches, request continues.
4. If none matches, backend rejects as invalid/expired.

That is the key collaboration: **frontend generates for speed, backend recomputes for trust**.

---

## What Happens Inside POST Validation

Inside `AttendanceService.mark_attendance_volunteer` (`app/services/attendance_service.py`), backend checks:

1. Window exists
2. Student has not already marked
3. Volunteer token is valid (`VolunteerService.validate_volunteer_token`)
4. Window mode is `VOLUNTEER`
5. Student is registered for activity
6. Window is active and current time is between opens and closes
7. Save attendance check and save volunteer scan log

Snippet:

```python
volunteer = await VolunteerService.validate_volunteer_token(
	session=session,
	window_id=window_id,
	volunteer_id=volunteer_id,
	provided_token=token,
)

if window.attendance_mode != AttendanceMode.VOLUNTEER:
	raise ValidationError("This window uses static QR mode. ...")

attendance_check = AttendanceCheck(
	student_id=student_id,
	window_id=window.id,
	verified_by_student_id=volunteer_id,
	verification_mode=VerificationMode.VOLUNTEER_VERIFIED,
)

scan_log = VolunteerScanLog(
	session_volunteer_id=volunteer.id,
	attendance_check_id=attendance_check.id,
	window_id=window_id,
	scanned_student_id=student_id,
)
```

---

## Database Design That Supports This

### `session_volunteers`

From `app/models/session_volunteer.py`:

1. one volunteer assignment per `(session_id, student_id)` (unique index)
2. has `secret_key` and `shift_started_at`
3. `is_on_shift` is true when secret+shift time both exist

### `attendance_checks`

From `app/models/attendance_check.py`:

1. unique `(window_id, student_id)` prevents duplicate attendance
2. has `verification_mode` and `verified_by_student_id`

### `volunteer_scan_logs`

From `app/models/volunteer_scan_log.py`:

1. links volunteer to attendance check
2. stores who verified whom for analytics/audit

---

## Why This Design Works Well

1. Strong anti-screenshot behavior (very short token lifetime)
2. Efficient backend (frontend generates QR token locally)
3. Great traceability (attendance + volunteer audit log)
4. Good UX balance (small grace period handles delay)

---


## Super Short Interview/Presentation Summary

"In CAMS volunteer mode, each volunteer gets a per-shift secret key. The phone generates an HMAC token every 5 seconds using `volunteer_id:window_id:interval`. Backend validates token against current and previous interval to allow small delay, then enforces session, mode, registration, and duplicate checks before writing attendance and audit logs."

---

## Final Note

If you understood this, you now understand one of the most useful real-world backend patterns:

**short-lived, context-bound, server-verified tokens with database-backed business constraints.**


