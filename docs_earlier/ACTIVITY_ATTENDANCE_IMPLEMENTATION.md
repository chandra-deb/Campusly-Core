# Activity & Attendance Engine Implementation

## Summary
Successfully implemented the core backend logic for **Activity Creation** and **Attendance Management** systems for the Campus Activity Management System (CAMS).

## What Was Built

### 1. Schemas (`app/schemas/`)
**activity.py**
- `ActivityCreateRequest` - Create activities in DRAFT status
- `ActivitySessionCreateRequest` - Add specific dates to activities
- `StampRuleCreateRequest` - Configure how students earn stamps
- `ActivityResponse`, `ActivityDetailResponse` - Return activity data

**attendance.py**
- `AttendanceWindowCreateRequest` - Create QR windows (scheduled or live)
- `QRScanRequest` - Student scans QR code
- `QRScanResponse` - Result of scan (success/failure with message)

### 2. Services (`app/services/`)
**activity_service.py**
- `create_activity()` - Create activity in DRAFT mode
- `add_session()` - Add specific date to activity (validates no duplicates)
- `add_stamp_rule()` - Configure stamp earning logic
- `publish_activity()` - Validate and publish activity (requires ≥1 session)
- `get_activity_with_details()` - Fetch activity with sessions and rules

**attendance_service.py**
- `generate_qr_token()` - Cryptographically secure token generation
- `create_window()` - Create QR window (supports both scheduled and live)
- `validate_and_record_scan()` - Core attendance logic with anti-cheat
- `get_session_windows()` - List all windows for a session
- `deactivate_window()` - Close a window early

### 3. API Endpoints (`app/api/endpoints/`)
**activities.py**
- `POST /activities/` - Create draft activity
- `POST /activities/{id}/sessions` - Add session
- `POST /activities/{id}/stamp-rules` - Add stamp rule
- `PATCH /activities/{id}/publish` - Publish activity
- `GET /activities/{id}` - Get activity with details

**attendance.py**
- `POST /attendance/sessions/{id}/windows` - Create QR window
- `POST /attendance/scan` - Student scans QR
- `GET /attendance/sessions/{id}/windows` - List windows
- `PATCH /attendance/windows/{id}/deactivate` - Deactivate window

### 4. Models
Updated models to support manual relationship loading:
- `Activity` - sessions and stamp_rules lists
- `ActivitySession` - attendance_windows list
- `AttendanceWindow` - attendance_checks list
- `StampRule` - stamps list

## Key Features Implemented

### ✅ Flexible Session Management
- Presidents can add specific dates (not just continuous ranges)
- Validates sessions fall within activity date range
- **Prevents duplicate sessions on same date** (your requirement)

### ✅ Live + Scheduled QR Windows
- **Scheduled**: President plans ahead with specific times
- **Live**: President creates window "now" with duration
- Both use the same backend logic

### ✅ Stamp Rule Flexibility
- Support for session ranges (e.g., "Attend sessions 1-2")
- Can configure multiple rules per activity
- Example: 1 stamp for days 1-2, another for day 3

### ✅ Anti-Cheat QR Scanning
The `validate_and_record_scan()` function checks:
1. QR token exists
2. Window is active
3. Current time within window
4. Student hasn't already scanned (prevents duplicates)

### ✅ Audit Trail
Records IP address and user agent for each scan for security analysis.

## Git Workflow
Followed proper feature branch workflow:
1. Created `feature/activity-attendance-engine` branch
2. Made 8 commits (1 per logical block)
3. Merged to `main` with merge commit

## Commits Made
1. `feat: Add Activity schemas for request/response validation`
2. `feat: Add Attendance schemas for QR windows and scanning`
3. `feat: Add Activity service with draft, session, rule, and publish logic`
4. `feat: Add Attendance service with QR generation and scan validation`
5. `feat: Add Activities API endpoints for CRUD operations`
6. `feat: Add Attendance API endpoints for QR window creation and scanning`
7. `feat: Register activities and attendance routers in main API`
8. `refactor: Add manual relationship fields to models for data loading`

## Next Steps (Not Implemented Yet)

### Authorization Checks
The endpoints currently authenticate users but don't verify:
- President belongs to the organization creating the activity
- Only the activity creator can publish

**TODO**: Add organization membership checks in Phase 4.

### Student Profile Loading
The `/attendance/scan` endpoint uses `user.id` as `student_id`. 

**TODO**: Fetch actual student profile in Phase 4.

### Timezone Handling
Currently assumes all datetimes are UTC.

**TODO**: Add timezone conversion for different university locations.

## Testing Recommendations

### Manual Testing Flow
1. **Create Activity** (President)
   ```json
   POST /activities/
   {
     "org_id": "org_123",
     "title": "Coding Bootcamp",
     "type": "workshop",
     "start_date": "2025-01-20",
     "end_date": "2025-01-23"
   }
   ```  

2. **Add Sessions** (President)
   ```json
   POST /activities/1/sessions
   {"session_date": "2025-01-20", "total_windows": 2}
   
   POST /activities/1/sessions
   {"session_date": "2025-01-21", "total_windows": 2}
   ```

3. **Add Stamp Rules** (President)
   ```json
   POST /activities/1/stamp-rules
   {
     "rule_type": "session_range",
     "name": "Day 1 & 2 Attendance",
     "from_session_number": 1,
     "to_session_number": 2,
     "required_sessions": 2
   }
   ```

4. **Publish** (President)
   ```
   PATCH /activities/1/publish
   ```

5. **Create Live QR Window** (President)
   ```json
   POST /attendance/sessions/{session_id}/windows
   {
     "is_live": true,
     "duration_minutes": 10
   }
   ```

6. **Student Scans** (Student)
   ```json
   POST /attendance/scan
   {
     "qr_token": "abc123..."
   }
   ```

## Architecture Notes

### Why Manual Relationships?
Models like `Activity` have fields like `sessions: list[ActivitySession] = []` instead of SQLModel's `Relationship()`.

**Reason**: Simplifies implementation for now. In Phase 8, we can enable full ORM relationships.

**Trade-off**: Must manually load related data using queries.

### Why Service Layer?
Separating business logic from API endpoints:
- **Testable**: Can test logic without HTTP
- **Reusable**: Same logic can be used by CLI, background jobs, etc.
- **Clean**: Endpoints stay thin and focused on HTTP concerns

### Security Model
All endpoints require authentication (via HTTP Basic Auth).

**Next Phase**: Add fine-grained permission checks:
- Is user a president of this org?
- Is user authorized to manage this activity?

## Files Changed
- **Created**: 17 new files (2058 lines)
- **Modified**: 5 files (model updates)

## Validation Rules Implemented
- End date ≥ Start date
- Session date within activity range
- No duplicate sessions on same date
- Session range: to_session ≥ from_session
- Window: closes_at > opens_at
- Activity must have ≥1 session before publishing

---

**Status**: ✅ Complete and merged to `main`  
**Branch**: `feature/activity-attendance-engine`  
**Merge Commit**: See git log
