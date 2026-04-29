# Flutter Priority Registration Implementation Guide

> **Feature**: Priority-Based Registration System  
> **Backend Status**: ✅ Complete (Phases 1-6)  
> **Date**: January 31, 2026

---

## 📋 Table of Contents

1. [Feature Overview](#feature-overview)
2. [API Changes Summary](#api-changes-summary)
3. [New Fields Reference](#new-fields-reference)
4. [President Side — Activity Creation](#president-side--activity-creation)
5. [Student Side — UI Implementation](#student-side--ui-implementation)
6. [State Management Updates](#state-management-updates)
7. [UX Flow Diagrams](#ux-flow-diagrams)
8. [Code Examples](#code-examples)
9. [Testing Scenarios](#testing-scenarios)

---

## 🎯 Feature Overview

### What Changed?

Presidents can now **prioritize certain departments** when creating activities. Students from priority departments rank higher in the final registration order, even if they registered later.

### Key Concept: Two Types of Activities

| Activity Type | Registration Behavior |
|--------------|----------------------|
| **Normal Activity** | First-come-first-served (FCFS). Position is final immediately. |
| **Priority Activity** | Positions are **tentative** until registration closes. Final order determined by: 1) Priority department, 2) Registration time |

### User Experience Summary

- **Normal Activity**: Student registers → Gets position #5 → Done ✅
- **Priority Activity**: Student registers → Gets ticket #5 → Status: "Pending" → At registration close → Final position #3 (or waitlisted)

---

## 🔄 API Changes Summary

### Modified Endpoints

| Endpoint | What Changed |
|----------|--------------|
| `POST /activities` | Accepts `priority_departments` field |
| `GET /activities/{id}` | Returns `priority_departments` and `is_priority_activity` |
| `GET /activities/{id}/for-student` | Returns priority-aware status |
| `POST /activities/{id}/register` | Returns priority-aware response with new status `PENDING_PRIORITY` |

### New Response Status

The registration endpoint can now return a new status:

```
REGISTERED       → Normal activity, confirmed spot
WAITLIST         → On waitlist (both activity types)
PENDING_PRIORITY → Priority activity, awaiting final position at registration close
```

---

## 📦 New Fields Reference

### Activity Response

```dart
class ActivityResponse {
  // ... existing fields ...
  
  /// List of departments that get priority (e.g., ["AI", "CST", "IT"])
  /// Empty list = normal FCFS activity
  final List<String> priorityDepartments;
  
  /// Computed field: true if priorityDepartments is not empty
  final bool isPriorityActivity;
}
```

**JSON Example:**
```json
{
  "id": 123,
  "title": "Tech Innovation Workshop",
  "priority_departments": ["AI", "CST", "IT"],
  "is_priority_activity": true,
  ...
}
```

### Registration Response (POST /register)

```dart
class RegistrationAtomicResponse {
  /// "REGISTERED", "WAITLIST", or "PENDING_PRIORITY"
  final String status;
  
  final int ticketNumber;
  final int? waitlistPosition;
  final DateTime registeredAt;
  final int activityId;
  final int studentId;
  final String message;
  
  // NEW FIELDS for priority activities
  
  /// True if this activity uses department prioritization
  final bool isPriorityActivity;
  
  /// True if student's department is in the priority list
  final bool isStudentPriority;
  
  /// When final positions will be determined (registration_close)
  final DateTime? finalPositionAt;
}
```

**JSON Example (Priority Activity):**
```json
{
  "status": "PENDING_PRIORITY",
  "ticket_number": 42,
  "registered_at": "2026-01-31T10:00:00Z",
  "activity_id": 123,
  "student_id": 456,
  "message": "Registered! Final position determined at Feb 15, 2026 18:00 UTC.",
  "is_priority_activity": true,
  "is_student_priority": false,
  "final_position_at": "2026-02-15T18:00:00Z"
}
```

### Student Registration Status Response (GET /for-student)

```dart
class StudentRegistrationStatusResponse {
  final UserRegistrationState userState;
  final ActivityRegistrationState activityState;
  final int? waitlistPosition;
  final RegistrationStatusActions actions;
  final RegistrationStatusDeadlines deadlines;
  final bool isPending;
  
  // NEW FIELDS
  
  /// True if this activity uses department prioritization
  final bool isPriorityActivity;
  
  /// True if student's department is prioritized
  final bool isStudentPriority;
  
  /// When final positions will be determined
  final DateTime? finalPositionAt;
}
```

---

## 👑 President Side — Activity Creation

### Overview

Presidents can set `priority_departments` when **creating** or **editing** (before publish) an activity. Once published, priority departments are locked and cannot be changed.

### API Request

**POST /activities** — Create Activity Request:

```dart
class ActivityCreateRequest {
  final int orgId;
  final String title;
  final String? description;
  final String? location;
  final String? category;
  final String type;
  
  final int? maxParticipants;
  final bool hasWaitlist;
  final int? waitlistMax;
  
  final DateTime? registrationOpen;
  final DateTime? registrationClose;
  final DateTime startDate;
  final DateTime endDate;
  
  // NEW FIELD
  /// List of departments to prioritize (e.g., ["AI", "CST", "IT"])
  /// Empty list = normal FCFS activity
  final List<String> priorityDepartments;

  /// Optional coding platform students must link before registering.
  /// Use null for activities with no platform requirement.
  /// Values: HACKERRANK, LEETCODE, CODEFORCES, CODECHEF, CUSTOM
  final String? requiredPlatformForCompetition;
}
```

**JSON Example:**
```json
{
  "org_id": 1,
  "title": "AI Workshop 2026",
  "description": "Advanced AI techniques",
  "type": "WORKSHOP",
  "max_participants": 50,
  "has_waitlist": true,
  "waitlist_max": 20,
  "registration_open": "2026-02-01T00:00:00Z",
  "registration_close": "2026-02-15T18:00:00Z",
  "start_date": "2026-02-20T09:00:00Z",
  "end_date": "2026-02-20T17:00:00Z",
  "priority_departments": ["AI", "CST", "IT"],
  "required_platform_for_competition": "HACKERRANK"
}
```

### UI — Create Activity Form

**Add a "Priority Departments" section to the activity creation form:**

```
┌─────────────────────────────────────────────────────────────┐
│                   CREATE ACTIVITY                            │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  Title: [AI Workshop 2026                    ]              │
│                                                              │
│  Description: [Advanced AI techniques...     ]              │
│                                                              │
│  ... other fields ...                                        │
│                                                              │
├─────────────────────────────────────────────────────────────┤
│  ⚡ PRIORITY REGISTRATION (Optional)                        │
│  ──────────────────────────────────────                      │
│                                                              │
│  ℹ️ Students from selected departments will rank higher     │
│     when registration closes.                                │
│                                                              │
│  Priority Departments:                                       │
│  ┌─────────────────────────────────────────────────┐        │
│  │ [AI ✕] [CST ✕] [IT ✕]  [+ Add Department]      │        │
│  └─────────────────────────────────────────────────┘        │
│                                                              │
│  📋 Available: AI, CST, IT, Business, Law, Medicine...      │
│                                                              │
│  ⚠️ Requires registration_close to be set for priority      │
│     to take effect.                                          │
│                                                              │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│              [Cancel]              [Create Draft]            │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

### Department Selection Widget

**Option A: Multi-Select Dropdown**
```dart
Widget buildPriorityDepartmentsSelector({
  required List<String> selectedDepartments,
  required List<String> availableDepartments,
  required Function(List<String>) onChanged,
}) {
  return Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Text(
        'Priority Departments (Optional)',
        style: TextStyle(fontWeight: FontWeight.bold),
      ),
      const SizedBox(height: 8),
      
      // Selected chips
      Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          ...selectedDepartments.map((dept) => Chip(
            label: Text(dept),
            deleteIcon: const Icon(Icons.close, size: 18),
            onDeleted: () {
              onChanged(selectedDepartments.where((d) => d != dept).toList());
            },
          )),
          
          // Add button
          ActionChip(
            avatar: const Icon(Icons.add, size: 18),
            label: const Text('Add'),
            onPressed: () => _showDepartmentPicker(
              context,
              availableDepartments,
              selectedDepartments,
              onChanged,
            ),
          ),
        ],
      ),
      
      const SizedBox(height: 8),
      Text(
        selectedDepartments.isEmpty
          ? 'No priority set — normal first-come-first-served'
          : '${selectedDepartments.length} department(s) will have priority',
        style: TextStyle(
          fontSize: 12,
          color: Colors.grey.shade600,
          fontStyle: FontStyle.italic,
        ),
      ),
    ],
  );
}
```

**Option B: Searchable Multi-Select Dialog**
```dart
void _showDepartmentPicker(
  BuildContext context,
  List<String> availableDepartments,
  List<String> currentlySelected,
  Function(List<String>) onChanged,
) {
  showDialog(
    context: context,
    builder: (context) => AlertDialog(
      title: const Text('Select Priority Departments'),
      content: SizedBox(
        width: double.maxFinite,
        child: ListView.builder(
          shrinkWrap: true,
          itemCount: availableDepartments.length,
          itemBuilder: (context, index) {
            final dept = availableDepartments[index];
            final isSelected = currentlySelected.contains(dept);
            
            return CheckboxListTile(
              title: Text(dept),
              value: isSelected,
              onChanged: (checked) {
                final updated = List<String>.from(currentlySelected);
                if (checked == true) {
                  updated.add(dept);
                } else {
                  updated.remove(dept);
                }
                onChanged(updated);
              },
            );
          },
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('Done'),
        ),
      ],
    ),
  );
}
```

### Available Departments

The backend uses a **fixed `Department` enum** for validation. Both student registration and activity `priority_departments` are validated against this enum. This prevents silent mismatches (e.g., "Artificial Intelligence" vs "AI").

> ⚠️ **Important**: The frontend must use these exact enum values. Free-text entry is NOT allowed.

**Backend Department Enum Values:**
```dart
/// Use these exact values for priority_departments
enum Department {
  // Engineering & Technology
  CS,    // Computer Science
  CST,   // Computer Science & Technology
  AI,    // Artificial Intelligence
  IT,    // Information Technology
  EE,    // Electrical Engineering
  ME,    // Mechanical Engineering
  CE,    // Civil Engineering
  CHE,   // Chemical Engineering
  
  // Business & Economics
  BA,    // Business Administration
  ECON,  // Economics
  FIN,   // Finance
  MKT,   // Marketing
  MGT,   // Management
  
  // Sciences
  PHYS,  // Physics
  CHEM,  // Chemistry
  BIO,   // Biology
  MATH,  // Mathematics
  
  // Social Sciences & Humanities
  PSY,   // Psychology
  SOC,   // Sociology
  POL,   // Political Science
  HIST,  // History
  ENG,   // English / Literature
  
  // Other
  LAW,   // Law
  MED,   // Medicine
  ART,   // Arts & Design
  COMM,  // Communications / Media
}
```

**Dart list for dropdowns:**
```dart
const List<String> availableDepartments = [
  'CS', 'CST', 'AI', 'IT', 'EE', 'ME', 'CE', 'CHE',
  'BA', 'ECON', 'FIN', 'MKT', 'MGT',
  'PHYS', 'CHEM', 'BIO', 'MATH',
  'PSY', 'SOC', 'POL', 'HIST', 'ENG',
  'LAW', 'MED', 'ART', 'COMM',
];

/// Human-readable labels for UI display
const Map<String, String> departmentLabels = {
  'CS': 'Computer Science',
  'CST': 'Computer Science & Technology',
  'AI': 'Artificial Intelligence',
  'IT': 'Information Technology',
  'EE': 'Electrical Engineering',
  'ME': 'Mechanical Engineering',
  'CE': 'Civil Engineering',
  'CHE': 'Chemical Engineering',
  'BA': 'Business Administration',
  'ECON': 'Economics',
  'FIN': 'Finance',
  'MKT': 'Marketing',
  'MGT': 'Management',
  'PHYS': 'Physics',
  'CHEM': 'Chemistry',
  'BIO': 'Biology',
  'MATH': 'Mathematics',
  'PSY': 'Psychology',
  'SOC': 'Sociology',
  'POL': 'Political Science',
  'HIST': 'History',
  'ENG': 'English / Literature',
  'LAW': 'Law',
  'MED': 'Medicine',
  'ART': 'Arts & Design',
  'COMM': 'Communications / Media',
};
```

### Validation Rules

```dart
String? validatePriorityDepartments(
  List<String> priorityDepartments,
  DateTime? registrationClose,
) {
  // Priority departments require registration_close to be set
  if (priorityDepartments.isNotEmpty && registrationClose == null) {
    return 'Registration close time is required for priority registration';
  }
  
  return null; // Valid
}
```

### UI States for Priority Field

| Activity State | Priority Field State |
|----------------|---------------------|
| Creating new draft | Editable |
| Editing draft | Editable |
| Published | Locked (read-only) |
| Cancelled | Locked (read-only) |

**Show lock indicator after publish:**
```dart
if (activity.status == ActivityStatus.published) {
  return Column(
    children: [
      Row(
        children: [
          Icon(Icons.lock, size: 16, color: Colors.grey),
          const SizedBox(width: 4),
          Text(
            'Priority Departments (locked after publish)',
            style: TextStyle(color: Colors.grey),
          ),
        ],
      ),
      const SizedBox(height: 8),
      Wrap(
        children: activity.priorityDepartments
          .map((d) => Chip(label: Text(d)))
          .toList(),
      ),
    ],
  );
}
```

### President Activity Detail View

**Show priority status and expected behavior:**

```
┌─────────────────────────────────────────────────────────────┐
│  AI Workshop 2026                              [PUBLISHED]  │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  ⚡ PRIORITY REGISTRATION                                   │
│  ──────────────────────                                      │
│  Priority Departments: [AI] [CST] [IT]                      │
│                                                              │
│  📅 Final positions determined at:                          │
│     Feb 15, 2026 18:00 UTC                                  │
│                                                              │
│  📊 Current Registrations: 45                               │
│     • Priority dept students: 28                            │
│     • Non-priority students: 17                             │
│                                                              │
│  ℹ️ At registration close, registrations will be            │
│     reordered by priority, then by registration time.       │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

### President Dashboard — Activity List

**Show priority indicator on activity cards:**

```
┌─────────────────────────────────────────┐
│ AI Workshop 2026          [PUBLISHED]   │
│ ⚡ Priority: AI, CST, IT               │  ← Priority indicator
│ 📅 Feb 20, 2026                         │
│ 👥 45/50 registered                     │
└─────────────────────────────────────────┘

┌─────────────────────────────────────────┐
│ General Meeting            [PUBLISHED]  │
│ 📅 Feb 25, 2026                         │  ← No priority indicator
│ 👥 30/100 registered                    │
└─────────────────────────────────────────┘
```

---

## 🎨 Student Side — UI Implementation

### 1. Activity Card / List Item

**Show priority badge for priority activities:**

```
┌─────────────────────────────────────────┐
│ 🏷️ Priority Departments: AI, CST, IT   │  ← NEW badge/chip
│                                         │
│ Tech Innovation Workshop                │
│ Jan 20 - Jan 23, 2026                   │
│ 📍 Engineering Building                 │
│                                         │
│ [50 spots] [Waitlist: 20]               │
└─────────────────────────────────────────┘
```

**Conditional rendering:**
```dart
if (activity.isPriorityActivity) {
  // Show priority departments as chips/tags
  Wrap(
    children: activity.priorityDepartments
      .map((dept) => Chip(label: Text(dept)))
      .toList(),
  )
}
```

### 2. Activity Detail Screen

**Add priority information section:**

```
┌─────────────────────────────────────────┐
│ Tech Innovation Workshop                │
│                                         │
│ ⚡ PRIORITY REGISTRATION                │  ← Section header
│ ─────────────────────────────           │
│ Priority Departments: AI, CST, IT       │
│                                         │
│ ℹ️ Students from priority departments   │
│ rank higher when registration closes.   │
│                                         │
│ Final positions: Feb 15, 2026 18:00     │  ← Show registration_close
│                                         │
│ Your department: Business               │
│ Priority status: Not prioritized ⚪     │  ← or "Prioritized ⭐"
└─────────────────────────────────────────┘
```

### 3. Registration Status Display

**For Normal Activities (existing):**
```
✅ Registered - Position #5
```

**For Priority Activities (NEW):**
```
⏳ Registered - Pending Final Position
   Your ticket: #42
   Your department: Business (not prioritized)
   Final positions at: Feb 15, 2026 18:00

   ℹ️ Priority departments will be ranked first.
      Your final position may change.
```

**For Priority Activities (Student IS priority):**
```
⏳ Registered - Pending Final Position
   Your ticket: #42
   Your department: AI ⭐ (prioritized)
   Final positions at: Feb 15, 2026 18:00

   ℹ️ You're in a priority department!
      You'll rank higher in final positions.
```

### 4. Registration Confirmation Dialog/Screen

**Normal Activity:**
```
┌─────────────────────────────────────────┐
│            ✅ Registered!               │
│                                         │
│  You are #5 of 50                       │
│                                         │
│  [View Activity]     [Done]             │
└─────────────────────────────────────────┘
```

**Priority Activity:**
```
┌─────────────────────────────────────────┐
│         ⏳ Registration Pending         │
│                                         │
│  Your ticket number: #42                │
│                                         │
│  Final position determined at:          │
│  Feb 15, 2026 18:00 UTC                 │
│                                         │
│  Your department: Business              │
│  Priority status: Not prioritized       │
│                                         │
│  ℹ️ Priority departments rank higher.   │
│     Check back after registration       │
│     closes for your final position.     │
│                                         │
│  [View Activity]     [Done]             │
└─────────────────────────────────────────┘
```

### 5. Countdown Timer (Optional Enhancement)

For priority activities, show countdown to `finalPositionAt`:

```dart
if (status.isPriorityActivity && status.finalPositionAt != null) {
  final remaining = status.finalPositionAt!.difference(DateTime.now());
  
  Text('Final positions in: ${formatDuration(remaining)}');
  // e.g., "Final positions in: 2d 5h 30m"
}
```

---

## 🔧 State Management Updates

### Update Activity Model

```dart
// lib/models/activity.dart

@freezed
class Activity with _$Activity {
  const factory Activity({
    required int id,
    required String title,
    // ... existing fields ...
    
    // NEW FIELDS
    @Default([]) List<String> priorityDepartments,
    @Default(false) bool isPriorityActivity,
  }) = _Activity;

  factory Activity.fromJson(Map<String, dynamic> json) => 
    _$ActivityFromJson(json);
}
```

### Update Registration Response Model

```dart
// lib/models/registration_response.dart

@freezed
class RegistrationAtomicResponse with _$RegistrationAtomicResponse {
  const factory RegistrationAtomicResponse({
    required String status,
    required int ticketNumber,
    int? waitlistPosition,
    required DateTime registeredAt,
    required int activityId,
    required int studentId,
    required String message,
    
    // NEW FIELDS
    @Default(false) bool isPriorityActivity,
    @Default(false) bool isStudentPriority,
    DateTime? finalPositionAt,
  }) = _RegistrationAtomicResponse;

  factory RegistrationAtomicResponse.fromJson(Map<String, dynamic> json) => 
    _$RegistrationAtomicResponseFromJson(json);
}
```

### Update Registration Status Model

```dart
// lib/models/registration_status.dart

@freezed
class StudentRegistrationStatus with _$StudentRegistrationStatus {
  const factory StudentRegistrationStatus({
    required UserRegistrationState userState,
    required ActivityRegistrationState activityState,
    int? waitlistPosition,
    required RegistrationStatusActions actions,
    required RegistrationStatusDeadlines deadlines,
    @Default(false) bool isPending,
    
    // NEW FIELDS
    @Default(false) bool isPriorityActivity,
    @Default(false) bool isStudentPriority,
    DateTime? finalPositionAt,
  }) = _StudentRegistrationStatus;

  factory StudentRegistrationStatus.fromJson(Map<String, dynamic> json) => 
    _$StudentRegistrationStatusFromJson(json);
}
```

### Handle New Status in UI Logic

```dart
// In your registration status widget/bloc

String getStatusDisplayText(RegistrationAtomicResponse response) {
  switch (response.status) {
    case 'REGISTERED':
      return 'Registered - Position #${response.ticketNumber}';
    
    case 'PENDING_PRIORITY':
      return 'Registered - Pending Final Position';
    
    case 'WAITLIST':
      return 'Waitlisted - Position #${response.waitlistPosition}';
    
    default:
      return response.status;
  }
}

bool isPendingFinalPosition(String status) {
  return status == 'PENDING_PRIORITY';
}
```

---

## 📊 UX Flow Diagrams

### Normal Activity Registration Flow

```
Student opens activity
        │
        ▼
   [Register Button]
        │
        ▼
   POST /register
        │
        ▼
   status = "REGISTERED"
        │
        ▼
  ┌─────────────────┐
  │ ✅ Registered!  │
  │ Position #5     │
  └─────────────────┘
        │
        ▼
      DONE
```

### Priority Activity Registration Flow

```
Student opens activity
        │
        ▼
   Shows: "⚡ Priority Activity"
   Shows: Priority Depts: AI, CST
   Shows: Your Dept: Business (not priority)
        │
        ▼
   [Register Button]
        │
        ▼
   POST /register
        │
        ▼
   status = "PENDING_PRIORITY"
        │
        ▼
  ┌─────────────────────────────┐
  │ ⏳ Registered (Pending)     │
  │ Ticket #42                  │
  │ Final position: Feb 15      │
  └─────────────────────────────┘
        │
        ▼
   Wait for registration_close
        │
        ▼
   Backend reorders by priority
        │
        ▼
   Student checks status again
   (GET /for-student)
        │
        ▼
  ┌─────────────────────────────┐
  │ ✅ Confirmed!               │
  │ Final Position #8           │
  └─────────────────────────────┘
      OR
  ┌─────────────────────────────┐
  │ ⏳ Waitlisted               │
  │ Position #3                 │
  └─────────────────────────────┘
```

---

## 💻 Code Examples

### 1. Displaying Priority Badge

```dart
Widget buildPriorityBadge(Activity activity) {
  if (!activity.isPriorityActivity) {
    return const SizedBox.shrink();
  }
  
  return Container(
    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
    decoration: BoxDecoration(
      color: Colors.amber.shade100,
      borderRadius: BorderRadius.circular(4),
      border: Border.all(color: Colors.amber.shade700),
    ),
    child: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(Icons.star, size: 16, color: Colors.amber.shade700),
        const SizedBox(width: 4),
        Text(
          'Priority: ${activity.priorityDepartments.join(", ")}',
          style: TextStyle(
            fontSize: 12,
            color: Colors.amber.shade900,
            fontWeight: FontWeight.w500,
          ),
        ),
      ],
    ),
  );
}
```

### 2. Registration Status Widget

```dart
Widget buildRegistrationStatus(StudentRegistrationStatus status) {
  // Check if this is a pending priority registration
  if (status.isPriorityActivity && 
      status.userState == UserRegistrationState.registered) {
    return _buildPendingPriorityStatus(status);
  }
  
  // Normal status display
  return _buildNormalStatus(status);
}

Widget _buildPendingPriorityStatus(StudentRegistrationStatus status) {
  return Card(
    color: Colors.orange.shade50,
    child: Padding(
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(Icons.hourglass_empty, color: Colors.orange.shade700),
              const SizedBox(width: 8),
              Text(
                'Pending Final Position',
                style: TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.bold,
                  color: Colors.orange.shade900,
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          
          // Student priority status
          _buildPriorityIndicator(status.isStudentPriority),
          
          const SizedBox(height: 8),
          
          // Final position time
          if (status.finalPositionAt != null)
            Text(
              'Final positions at: ${_formatDateTime(status.finalPositionAt!)}',
              style: const TextStyle(fontSize: 14),
            ),
          
          const SizedBox(height: 12),
          
          // Info box
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: Colors.blue.shade50,
              borderRadius: BorderRadius.circular(8),
            ),
            child: Row(
              children: [
                Icon(Icons.info_outline, color: Colors.blue.shade700, size: 20),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    status.isStudentPriority
                      ? "You're in a priority department! You'll rank higher."
                      : "Priority departments will be ranked first. Your position may change.",
                    style: TextStyle(
                      fontSize: 13,
                      color: Colors.blue.shade900,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    ),
  );
}

Widget _buildPriorityIndicator(bool isPriority) {
  return Row(
    children: [
      Text('Your priority status: '),
      Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
        decoration: BoxDecoration(
          color: isPriority ? Colors.green.shade100 : Colors.grey.shade200,
          borderRadius: BorderRadius.circular(12),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              isPriority ? Icons.star : Icons.star_border,
              size: 16,
              color: isPriority ? Colors.green.shade700 : Colors.grey.shade600,
            ),
            const SizedBox(width: 4),
            Text(
              isPriority ? 'Prioritized' : 'Not Prioritized',
              style: TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w500,
                color: isPriority ? Colors.green.shade700 : Colors.grey.shade600,
              ),
            ),
          ],
        ),
      ),
    ],
  );
}
```

### 3. Registration Confirmation Dialog

```dart
void showRegistrationConfirmation(
  BuildContext context, 
  RegistrationAtomicResponse response,
) {
  showDialog(
    context: context,
    builder: (context) => AlertDialog(
      title: Row(
        children: [
          Icon(
            response.status == 'PENDING_PRIORITY' 
              ? Icons.hourglass_empty 
              : Icons.check_circle,
            color: response.status == 'PENDING_PRIORITY'
              ? Colors.orange
              : Colors.green,
          ),
          const SizedBox(width: 8),
          Text(
            response.status == 'PENDING_PRIORITY'
              ? 'Registration Pending'
              : 'Registration Successful',
          ),
        ],
      ),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(response.message),
          
          if (response.isPriorityActivity) ...[
            const SizedBox(height: 16),
            const Divider(),
            const SizedBox(height: 8),
            
            Text(
              'Ticket Number: #${response.ticketNumber}',
              style: const TextStyle(fontWeight: FontWeight.bold),
            ),
            
            if (response.finalPositionAt != null) ...[
              const SizedBox(height: 8),
              Text(
                'Final position at: ${_formatDateTime(response.finalPositionAt!)}',
              ),
            ],
            
            const SizedBox(height: 8),
            Text(
              response.isStudentPriority
                ? '⭐ Your department is prioritized'
                : '○ Your department is not prioritized',
            ),
          ],
        ],
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('Done'),
        ),
        ElevatedButton(
          onPressed: () {
            Navigator.pop(context);
            // Navigate to activity detail
          },
          child: const Text('View Activity'),
        ),
      ],
    ),
  );
}
```

---

## 🧪 Testing Scenarios

### Manual Test Cases

| # | Scenario | Expected Behavior |
|---|----------|-------------------|
| 1 | View normal activity | No priority badge shown |
| 2 | View priority activity | Priority badge with departments shown |
| 3 | Register for normal activity | Status = "REGISTERED", show final position |
| 4 | Register for priority activity (not priority dept) | Status = "PENDING_PRIORITY", show pending message |
| 5 | Register for priority activity (priority dept) | Status = "PENDING_PRIORITY", show "prioritized" indicator |
| 6 | View status after registration closes | Status should update to final position |
| 7 | Student gets demoted to waitlist | Show waitlist position after finalization |

### Edge Cases to Test

1. **Empty priority_departments array** → Should behave as normal activity
2. **Student department is null/empty** → Should show as "not prioritized"
3. **finalPositionAt is null** → Show generic "when registration closes" message
4. **Activity with no registration_close** → Should not be a priority activity

---

## 📝 Checklist for Flutter Team

### Models & DTOs
- [ ] Update `Activity` model with `priorityDepartments` and `isPriorityActivity`
- [ ] Update `ActivityCreateRequest` model with `priorityDepartments`
- [ ] Update `RegistrationAtomicResponse` with priority fields
- [ ] Update `StudentRegistrationStatus` with priority fields
- [ ] Run code generation (`build_runner`)

### API Layer
- [ ] Update activity creation API to send `priority_departments`
- [ ] Update activity API parsing for new response fields
- [ ] Update registration API response parsing
- [ ] Handle new `PENDING_PRIORITY` status

### President Side (Activity Creation)
- [ ] Add department list constant or fetch from config
- [ ] Create priority department selector widget (chips + add button)
- [ ] Add priority section to create activity form
- [ ] Add priority section to edit activity form (draft only)
- [ ] Show locked state for published activities
- [ ] Validate: `registration_close` required if priority departments set
- [ ] Show priority info on president's activity detail view
- [ ] Show priority indicator on president's activity list

### Student Side (Registration)
- [ ] Add priority badge component for activity cards
- [ ] Update activity detail screen with priority section
- [ ] Show student's priority status (prioritized vs not)
- [ ] Update registration status widget for pending state
- [ ] Update registration confirmation dialog/screen
- [ ] Add countdown timer to `finalPositionAt` (optional)

### State Management
- [ ] Update activity state/bloc/provider for create/edit
- [ ] Update registration state handling
- [ ] Handle `PENDING_PRIORITY` → `REGISTERED`/`WAITLISTED` transition

### Testing
- [ ] President: Create activity with priority departments
- [ ] President: Create activity without priority (backward compat)
- [ ] President: Verify priority is locked after publish
- [ ] Student: View priority activity detail
- [ ] Student: Register for priority activity (priority dept)
- [ ] Student: Register for priority activity (non-priority dept)
- [ ] Student: View status after finalization

---

## ❓ FAQ

**Q: What happens to the student's view after registration closes?**  
A: The backend runs a finalization job at `registration_close`. After that, calling `GET /activities/{id}/for-student` will return the final status (REGISTERED with final position, or WAITLISTED).

**Q: How do I know if a student was demoted to waitlist?**  
A: After finalization, the `user_state` will change from `REGISTERED` to `WAITLISTED` if they were demoted.

**Q: Should I poll for status updates?**  
A: You can poll after `finalPositionAt` has passed, or implement push notifications (future enhancement).

**Q: Can a student withdraw from a priority activity?**  
A: Yes, withdrawal works the same as normal activities. The `can_withdraw` action will be true if within the withdrawal window.

### President FAQs

**Q: Can I change priority departments after publishing?**  
A: No. Once an activity is published, `priority_departments` is locked. This prevents confusion for students who already registered.

**Q: What if I don't set a registration_close time?**  
A: Priority departments won't have any effect. The finalization job requires `registration_close` to know when to reorder registrations.

**Q: Can I set priority for an unlimited capacity activity?**  
A: Technically yes, but it has no practical effect. Priority only matters when capacity is limited and some students need to be demoted.

**Q: How do I see how many priority vs non-priority students registered?**  
A: Currently this requires checking registrations manually. A future enhancement may add analytics for this.

**Q: What departments can I choose from?**  
A: The backend uses a **fixed `Department` enum** for validation. Only the predefined department codes (e.g., `AI`, `CS`, `CST`, `IT`, `BA`, `LAW`, etc.) are accepted. Invalid department values will be rejected with a validation error. See the [Available Departments](#available-departments) section for the complete list.

---

## 📚 Related Documentation

- Backend Implementation: `docs/features/PRIORITY_REGISTRATION_IMPLEMENTATION_PLAN.md`
- Registration System: `docs/features/REGISTRATION_SYSTEM.md`
- API Reference: `/docs/api/openapi.yaml` (when generated)
