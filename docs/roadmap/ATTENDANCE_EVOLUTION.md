# 🚀 Future Roadmap: Attendance System Evolution

This document outlines the strategic evolution of the CAMS Attendance System, moving from the current MVP (Static QR) to a fully secure, enterprise-grade system (Rotating QR & Dynamic Verification).

---

## 📍 Phase 1: The MVP (Current State)
**Goal:** Functional, simple, easy to build.

### Features
- **Single QR Token per Window:** One static string (e.g., `uuid`) generated when the window opens.
- **Time-Bound:** The QR code is valid only while the `AttendanceWindow` is `is_active=True` and within `opens_at` / `closes_at`.
- **Validation:** Checks if student is registered and if window is open.
- **Vulnerability:** Susceptible to "Screenshot Sharing" (one student sends photo to group chat).

### Database Structure (Current)
- `AttendanceWindow` has `qr_token` (static).
- `AttendanceCheck` records `student_id` and `timestamp`.

---

## 📍 Phase 2: Rotating QR Codes (Anti-Cheating)
**Goal:** Prevent "Screenshot Sharing" attacks for large events.

### Concept
Instead of one static QR code for 15 minutes, the QR code changes every 7-10 seconds. A screenshot taken at 10:00:05 is useless by 10:00:15.

### Implementation Plan
1.  **Database Changes:**
    - Add `current_qr_token` (The active code).
    - Add `previous_qr_token` (The grace period code).
    - Add `token_updated_at` (Timestamp of last rotation).
2.  **Backend Logic:**
    - **Rotation Job:** A background task or "lazy update" on read that regenerates the token if > 7 seconds have passed.
    - **Grace Period:** Accept `previous_qr_token` for ~5-7 seconds after rotation to account for network lag.
3.  **Frontend Changes:**
    - President's view polls the API every 5s to get the new QR string.

---

## 📍 Phase 3: Volunteer Mode (Dynamic Verifier)
**Goal:** Accountability for manual verification.

### Concept
Volunteers stand at doors with their own devices. We want to know *which* volunteer verified *which* student.

### Implementation Plan
1.  **Database Changes:**
    - Add `verified_by_user_id` to `AttendanceCheck` table.
2.  **Logic:**
    - Volunteer logs in as "Verifier".
    - Volunteer's device generates a QR code that embeds their `user_id`.
    - When Student scans, the system records: "Student A attended, verified by Volunteer B".

---

## 📍 Phase 4: Mixed Mode (Strategy Pattern)
**Goal:** Ultimate flexibility for different event types.

### Concept
Allow the President to choose the "Security Level" when opening a window.

### Strategies (Enum)
1.  **`QR_STATIC`** (Low Security, High Speed)
    - Best for: Small club meetings, trusted groups.
    - Behavior: MVP style. One code.
2.  **`QR_ROTATING`** (High Security)
    - Best for: Large lectures, scholarship-mandatory events.
    - Behavior: Phase 2 style. Changing codes.
3.  **`QR_DYNAMIC_VERIFIER`** (High Accountability)
    - Best for: Giving out food/swag, controlled entry.
    - Behavior: Phase 3 style.

### Implementation Plan
1.  **Database Changes:**
    - Add `attendance_type` Enum to `AttendanceWindow` table.
2.  **Logic:**
    - Refactor `AttendanceService` to use a Strategy Pattern.
    - `validate_attendance(strategy, token)` dispatches to the correct logic.

---

## 📅 Migration Strategy

1.  **Start with Phase 1 (MVP).** It works and provides 80% value.
2.  **Observe User Behavior.** Do students actually cheat? How much?
3.  **Implement Phase 2** only if cheating becomes a reported issue.
4.  **Implement Phase 3** when physical logistics (volunteers) become complex.




Registration Approval system for the CAMS because there are some activities where organization ask questions(questionary) to the registration seeker, and based on the answers organization select participants...


Another things, some activity requires participants to attend other activity that was organized before,,, we also need to add this feature....

