# Database Design Document

## Business Rules & Constraints

### Activity Lifecycle & Edit Permissions

#### **Status Flow:**
```
DRAFT → PUBLISHED → ACTIVE → COMPLETED → ARCHIVED
```

#### **What Can/Cannot Be Modified After PUBLISH:**

| Element | After PUBLISH | Reason |
|---------|--------------|--------|
| **Stamp Rules** | ❌ LOCKED | Students make registration decisions based on stamps. Changing rules after publish breaks trust and is unfair. |
| **Session Dates** | ✅ EDITABLE | Real-world flexibility needed (venue issues, weather, speaker cancellations). Presidents can modify until session starts. |
| **Attendance Windows** | ✅ EDITABLE | Presidents need flexibility to add/remove/modify windows even during active sessions (technical issues, extended hours). |
| **Activity Basic Info** | ✅ EDITABLE | Title, description, location can be updated for corrections or clarifications. |
| **Registration Dates** | ⚠️ LIMITED | Can extend deadlines but cannot reduce (students already registered). |
| **Capacity** | ⚠️ LIMITED | Can increase but not decrease below current registrations. |

#### **Session-Specific Rules:**

**Before Session Date:**
- ✅ Modify session date
- ✅ Add/remove attendance windows
- ✅ Change window times
- ✅ Change total_windows count

**During Session (Active):**
- ✅ Add new attendance windows (e.g., add evening session last-minute)
- ✅ Extend window closing time (e.g., QR code expires too soon)
- ⚠️ Changing total_windows requires confirmation if students already completed
- ❌ Delete windows that already have attendance records
- ❌ Modify window times retroactively (but can extend future)

**After Session Date:**
- ❌ No modifications allowed (data integrity for stamp calculation)

#### **Why This Flexibility Matters:**

**Real-world scenarios:**
1. **Weather delay**: Multi-day outdoor activity → Day 2 postponed → President reschedules
2. **Speaker arrives late**: President extends check-in window by 30 minutes
3. **Unexpected crowd**: President adds extra QR checkpoint for crowd control
4. **Technical issues**: QR system down → President removes that window temporarily
5. **Extended hours**: Event goes longer → President adds evening attendance window

#### **Data Integrity Protection:**

While allowing flexibility, we protect:
- **Stamp rules**: Never change after publish (fairness)
- **Historical data**: Can't delete attendance records
- **Registration commitments**: Can't reduce capacity below registered count
- **Completed sessions**: Can't modify past sessions (audit trail)
- **Student progress**: Warning system when changes affect students who already completed requirements

#### **Attendance Window Changes - Warning System (Option C):**

When president attempts to modify `total_windows` for a session that already has completions:

**System Response:**
```
⚠️ Warning: 15 students have already completed 2/2 windows for this session.

Adding a new window will require these students to scan again.

Changes:
  - Current: 2/2 windows required
  - New: 3/3 windows required
  
Affected students will be:
  ✓ Notified via email/notification
  ✓ Marked as "2/3 completed" (incomplete)
  ✓ Required to scan the new window

Continue? [Confirm] [Cancel]
```

**Implementation Logic:**
1. President tries to add Window 3 to a session
2. System checks: "Any students with complete attendance (2/2)?"
3. If YES → Show warning with student count
4. President confirms → System:
   - Updates `total_windows = 3`
   - Recalculates all student attendance (2/2 becomes 2/3)
   - Sends notifications to affected students
   - Logs the change (audit trail)
5. If NO students affected → Allow change without warning

**Notification to Students:**
```
📱 Activity Update: Tech Summit - Day 1

An additional attendance checkpoint has been added.

Previous: 2 checkpoints ✓ (Completed)
Now: 3 checkpoints required (2/3 completed)

Action Required:
Please scan the new QR code at:
  📍 Location: Main Hall Exit
  ⏰ Time: 5:00 PM - 6:00 PM

This is required to maintain your Day 1 attendance status.
```

---

## Entity Relationship Diagram

```mermaid
erDiagram

    USERS ||--o| STUDENTS : "is"
    USERS ||--o{ ORGANIZATION_ROLES : "assigned"

    STUDENTS ||--o{ ORGANIZATION_ROLES : "has"
    STUDENTS ||--o{ ACTIVITY_REGISTRATIONS : registers
    STUDENTS ||--o{ ATTENDANCE_CHECKS : checks
    STUDENTS ||--o{ STAMPS : earns
    STUDENTS ||--o{ CERTIFICATES : receives

    ORGANIZATIONS ||--o{ ORGANIZATION_ROLES : "has"
    ORGANIZATIONS ||--o{ ACTIVITIES : has

    ACTIVITIES ||--o{ ACTIVITY_SESSIONS : includes
    ACTIVITIES ||--o{ ACTIVITY_REGISTRATIONS : has
    ACTIVITIES ||--o| ACTIVITY_CAPACITY : "has_limit"
    ACTIVITIES ||--o{ STAMP_RULES : defines
    ACTIVITIES ||--o{ CERTIFICATES : generates

    STAMP_RULES ||--o{ STAMPS : produces

    ACTIVITY_CAPACITY ||--o{ REGISTRATION_WAITLIST : "manages"

    ACTIVITY_SESSIONS ||--o{ ATTENDANCE_WINDOWS : has

    ATTENDANCE_WINDOWS ||--o{ ATTENDANCE_CHECKS : recorded_in

    USERS {
        string id PK
        string email UK
        string password_hash
        string name
        string user_type
        datetime created_at
        datetime last_login
        boolean is_active
    }

    STUDENTS {
        string id PK
        string user_id FK
        string student_id UK
        string department
        int year
        string phone
    }

    ORGANIZATIONS {
        string id PK
        string name
        string description
        string created_by FK
    }

    ORGANIZATION_ROLES {
        string id PK
        string student_id FK
        string org_id FK
        string role
        datetime assigned_at
        string assigned_by FK
        boolean is_active
    }

    ACTIVITIES {
        string id PK
        string org_id FK
        string title
        string description
        string category
        string type
        date registration_open
        date registration_close
        date start_date
        date end_date
        string status
    }

    ACTIVITY_SESSIONS {
        string id PK
        string activity_id FK
        int session_number
        date session_date
        int total_windows
    }

    STAMP_RULES {
        string id PK
        string activity_id FK
        string rule_type
        int required_sessions
        int from_session_number
        int to_session_number
        string name
        int order
    }

    ACTIVITY_CAPACITY {
        string id PK
        string activity_id FK
        int max_participants
        int current_count
        boolean has_waitlist
        int waitlist_max
    }

    REGISTRATION_WAITLIST {
        string id PK
        string activity_id FK
        string student_id FK
        int position
        datetime joined_at
        string status
    }

    ATTENDANCE_WINDOWS {
        string id PK
        string session_id FK
        datetime opens_at
        datetime closes_at
        string qr_code_url
    }

    ATTENDANCE_CHECKS {
        string id PK
        string window_id FK
        string student_id FK
        datetime timestamp
        boolean is_valid
    }

    ACTIVITY_REGISTRATIONS {
        string id PK
        string activity_id FK
        string student_id FK
        datetime registered_at
        string status
    }

    STAMPS {
        string id PK
        string student_id FK
        string activity_id FK
        string stamp_rule_id FK
        datetime earned_on
        string issued_by
    }

    CERTIFICATES {
        string id PK
        string activity_id FK
        string student_id FK
        string type
        datetime issued_on
        string verification_code
    }
```

---

## Implementation Notes

### Validation Logic for Edits

#### **Attendance Window Deletion:**
```python
def can_delete_attendance_window(window_id: str) -> tuple[bool, str]:
    """Check if an attendance window can be deleted."""
    attendance_count = db.query(AttendanceCheck)\
        .filter(AttendanceCheck.window_id == window_id)\
        .count()
    
    if attendance_count > 0:
        return False, f"Cannot delete window - {attendance_count} students already checked in"
    
    return True, "OK"
```

#### **Session Date Modification:**
```python
def can_modify_session_date(session_id: str) -> tuple[bool, str]:
    """Check if a session date can be modified."""
    session = db.get(ActivitySession, session_id)
    
    # Can't modify if session has already passed
    if session.session_date < date.today():
        return False, "Cannot modify past session dates"
    
    # Check if any windows already have attendance
    has_attendance = db.query(AttendanceCheck)\
        .join(AttendanceWindow)\
        .filter(AttendanceWindow.session_id == session_id)\
        .count() > 0
    
    if has_attendance:
        return False, "Cannot modify session date - attendance already recorded"
    
    return True, "OK"
```

#### **Capacity Reduction:**
```python
def can_reduce_capacity(activity_id: str, new_capacity: int) -> tuple[bool, str]:
    """Check if activity capacity can be reduced."""
    capacity = db.query(ActivityCapacity)\
        .filter(ActivityCapacity.activity_id == activity_id)\
        .first()
    
    if new_capacity < capacity.current_count:
        return False, f"Cannot reduce capacity below {capacity.current_count} (current registrations)"
    
    return True, "OK"
```

#### **Total Windows Change (Warning System):**
```python
def modify_session_windows(session_id: str, new_total_windows: int) -> tuple[bool, str, dict]:
    """
    Modify total windows for a session with warning system.
    Returns: (can_proceed, message, affected_students_data)
    """
    session = db.get(ActivitySession, session_id)
    
    # If increasing windows, check for students who already completed
    if new_total_windows > session.total_windows:
        # Find students who completed all current windows
        completed_students = db.query(
            AttendanceCheck.student_id,
            func.count(AttendanceCheck.id).label('completed_count')
        ).join(AttendanceWindow)\
         .filter(AttendanceWindow.session_id == session_id)\
         .group_by(AttendanceCheck.student_id)\
         .having(func.count(AttendanceCheck.id) == session.total_windows)\
         .all()
        
        if completed_students:
            affected_count = len(completed_students)
            return (
                True,  # Can proceed, but with warning
                f"⚠️ Warning: {affected_count} students already completed {session.total_windows}/{session.total_windows} windows. "
                f"They will need to scan {new_total_windows - session.total_windows} more window(s).",
                {
                    "affected_count": affected_count,
                    "student_ids": [s.student_id for s in completed_students],
                    "old_requirement": f"{session.total_windows}/{session.total_windows}",
                    "new_requirement": f"{session.total_windows}/{new_total_windows}"
                }
            )
    
    # If decreasing or no students affected
    return True, "OK", {"affected_count": 0}


def apply_window_change_with_notifications(session_id: str, new_total_windows: int, affected_data: dict):
    """Apply the window change and notify affected students."""
    session = db.get(ActivitySession, session_id)
    
    # Update session
    session.total_windows = new_total_windows
    db.commit()
    
    # Send notifications to affected students
    if affected_data["affected_count"] > 0:
        for student_id in affected_data["student_ids"]:
            send_notification(
                student_id=student_id,
                type="ATTENDANCE_REQUIREMENT_CHANGED",
                message=f"Additional attendance checkpoint added for {session.activity.title}. "
                        f"Please scan the new QR code to maintain your attendance status.",
                metadata={
                    "session_id": session_id,
                    "old_requirement": affected_data["old_requirement"],
                    "new_requirement": affected_data["new_requirement"]
                }
            )
    
    # Log the change
    log_audit(
        action="SESSION_WINDOWS_MODIFIED",
        entity_type="ActivitySession",
        entity_id=session_id,
        changes={
            "old_total_windows": session.total_windows,
            "new_total_windows": new_total_windows,
            "affected_students": affected_data["affected_count"]
        }
    )
```

---

## Database Enums

### **user_type** (USERS table)
- `ADMIN` - University administrator
- `STUDENT` - Student user

### **role** (ORGANIZATION_ROLES table)
- `PRESIDENT` - Organization president (can manage activities)
- `VICE_PRESIDENT` - Vice president (optional, for future)
- `MEMBER` - Regular member (optional, for future)

### **status** (ACTIVITIES table)
- `DRAFT` - Being created by president
- `PUBLISHED` - Visible to students, registration open
- `ACTIVE` - Event is currently happening
- `COMPLETED` - Event finished, stamps being processed
- `ARCHIVED` - Historical data

### **rule_type** (STAMP_RULES table)
- `SESSION_RANGE` - Earn by attending X out of Y sessions in a range
- `ALL_SESSIONS` - Must attend all sessions
- `PER_SESSION` - One stamp per session attended
- `MANUAL` - President manually issues

### **status** (ACTIVITY_REGISTRATIONS table)
- `REGISTERED` - Active registration
- `WITHDRAWN` - Student withdrew
- `CANCELLED` - Admin/president cancelled

### **status** (REGISTRATION_WAITLIST table)
- `WAITING` - On waitlist
- `PROMOTED` - Moved to active registration
- `EXPIRED` - Didn't confirm when promoted
- `CANCELLED` - Student cancelled waitlist

### **type** (ACTIVITIES table)
- `GENERAL` - Regular activity
- `COMPETITION` - Competitive activity (future: rankings, teams)
- `WORKSHOP` - Workshop/training
- `SEMINAR` - Seminar/talk
- `VOLUNTEER` - Volunteer work

### **type** (CERTIFICATES table)
- `PARTICIPATION` - Attended activity
- `COMPLETION` - Completed all requirements
- `WINNER` - Won competition (future)
- `SPECIAL` - Special recognition (manual)

---

## Constraints & Indexes

### **Unique Constraints:**
- `USERS.email` - One account per email
- `STUDENTS.student_id` - Unique university student ID
- `STUDENTS.user_id` - One student profile per user
- `(STUDENTS.id, ORGANIZATIONS.id, ORGANIZATION_ROLES.role)` - One role per student per org
- `(ACTIVITY_REGISTRATIONS.activity_id, ACTIVITY_REGISTRATIONS.student_id)` - One registration per student per activity
- `(REGISTRATION_WAITLIST.activity_id, REGISTRATION_WAITLIST.student_id)` - One waitlist entry per student per activity
- `(ATTENDANCE_CHECKS.window_id, ATTENDANCE_CHECKS.student_id)` - One check per student per window

### **Indexes (for performance):**
- `STUDENTS.user_id` - Frequent lookup
- `ORGANIZATION_ROLES.(student_id, org_id, is_active)` - Permission checks
- `ACTIVITIES.org_id` - List activities by org
- `ACTIVITIES.status` - Filter by status
- `ACTIVITY_SESSIONS.activity_id` - Load sessions for activity
- `ATTENDANCE_WINDOWS.session_id` - Load windows for session
- `ATTENDANCE_CHECKS.(student_id, window_id)` - Track attendance
- `ACTIVITY_REGISTRATIONS.(activity_id, status)` - Active registrations
- `STAMPS.(student_id, activity_id)` - Student's stamps
- `REGISTRATION_WAITLIST.(activity_id, position)` - Waitlist ordering

### **Foreign Key Cascades:**
- `STUDENTS.user_id` - CASCADE (delete user → delete student)
- `ORGANIZATION_ROLES.student_id` - CASCADE (delete student → delete roles)
- `ACTIVITIES.org_id` - RESTRICT (can't delete org with activities)
- `ACTIVITY_SESSIONS.activity_id` - CASCADE (delete activity → delete sessions)
- `ATTENDANCE_WINDOWS.session_id` - RESTRICT (can't delete session with windows that have attendance)
- `ACTIVITY_REGISTRATIONS.student_id` - CASCADE (delete student → delete registrations)
- `STAMPS.stamp_rule_id` - RESTRICT (can't delete rule if stamps exist)

---

## Next Steps

1. ✅ User/Role System - DONE
2. ✅ Activity Capacity & Waitlist - DONE
3. ✅ Flexible Edit Rules - DONE
4. ⏳ Define SQLModel schemas
5. ⏳ Implement validation logic
6. ⏳ Create database migrations
7. ⏳ Build API endpoints
