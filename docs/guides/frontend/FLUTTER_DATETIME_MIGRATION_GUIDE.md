# Flutter Datetime Migration Guide

**Target Audience**: Flutter Frontend Team  
**Migration**: Naive Time → Timezone-Aware UTC Datetimes  
**Date**: January 2025  
**API Base URL**: `http://your-api-server:8000`

---

## 📋 Table of Contents

1. [Overview](#overview)
2. [What Changed](#what-changed)
3. [Breaking Changes](#breaking-changes)
4. [Affected Endpoints](#affected-endpoints)
5. [Model Updates](#model-updates)
6. [Code Examples](#code-examples)
7. [Migration Steps](#migration-steps)
8. [Testing Checklist](#testing-checklist)
9. [Common Issues & Solutions](#common-issues-solutions)

---

## 🎯 Overview

The CAMS backend has migrated all datetime fields to use **timezone-aware UTC datetimes** for consistency across the entire backend. This ensures all timestamps are stored and compared in UTC, eliminating timezone-related bugs.

### Key Changes:
- ✅ All datetime fields now use UTC timezone-aware format
- ✅ `start_time` and `end_time` changed from `time` to `datetime` (full UTC timestamps)
- ✅ `start_time` and `end_time` are now **required** (no longer optional)
- ✅ All datetime comparisons and storage use UTC

### Benefits:
- ✅ Consistent timezone handling across all endpoints
- ✅ No timezone conversion bugs
- ✅ Easier datetime comparisons
- ✅ Better support for multi-timezone scenarios

---

## 🔄 What Changed

### 1. ActivitySession: `start_time` and `end_time`

#### Before (❌ OLD WAY)

```dart
// Model
class ActivitySession {
  final Date sessionDate;
  final Time? startTime;  // Optional, time-only (e.g., "09:00:00")
  final Time? endTime;     // Optional, time-only (e.g., "17:00:00")
}

// API Request
POST /api/activities/{activity_id}/sessions
{
  "session_date": "2025-01-20",
  "start_time": "09:00:00",  // ❌ Time string only
  "end_time": "17:00:00"     // ❌ Time string only
}
```

#### After (✅ NEW WAY)

```dart
// Model
class ActivitySession {
  final Date sessionDate;
  final DateTime startTime;  // Required, full UTC datetime
  final DateTime endTime;    // Required, full UTC datetime
}

// API Request
POST /api/activities/{activity_id}/sessions
{
  "session_date": "2025-01-20",
  "start_time": "2025-01-20T09:00:00Z",  // ✅ Full UTC datetime
  "end_time": "2025-01-20T17:00:00Z"     // ✅ Full UTC datetime
}
```

### 2. All Datetime Fields Now UTC

All datetime fields throughout the API now return and accept UTC timezone-aware datetimes:

```dart
// Before: Could be naive or local timezone
"created_at": "2025-01-20T10:00:00"

// After: Always UTC with 'Z' suffix
"created_at": "2025-01-20T10:00:00Z"
```

---

## ⚠️ Breaking Changes

### 1. ActivitySession `start_time` and `end_time`

**Change Type**: Breaking  
**Impact**: High

- ❌ **Removed**: Optional `time` fields (e.g., `"09:00:00"`)
- ✅ **Added**: Required `datetime` fields (e.g., `"2025-01-20T09:00:00Z"`)

**Migration Required**:
- Update all code that creates/updates sessions
- Update model classes
- Update form validation
- Update UI date/time pickers

### 2. All Datetime Fields

**Change Type**: Non-breaking (format change only)  
**Impact**: Low

- Datetime format changed to always include UTC timezone (`Z` suffix)
- Most Flutter `DateTime.parse()` will handle this automatically
- Ensure your code treats all datetimes as UTC

---

## 📍 Affected Endpoints

### 1. Create Activity Session

**Endpoint**: `POST /api/activities/{activity_id}/sessions`

**Request Body** (Before):
```json
{
  "session_date": "2025-01-20",
  "start_time": "09:00:00",
  "end_time": "17:00:00"
}
```

**Request Body** (After):
```json
{
  "session_date": "2025-01-20",
  "start_time": "2025-01-20T09:00:00Z",
  "end_time": "2025-01-20T17:00:00Z"
}
```

**Response** (Before):
```json
{
  "id": 1,
  "session_date": "2025-01-20",
  "start_time": "09:00:00",
  "end_time": "17:00:00",
  "created_at": "2025-01-15T10:00:00"
}
```

**Response** (After):
```json
{
  "id": 1,
  "session_date": "2025-01-20",
  "start_time": "2025-01-20T09:00:00Z",
  "end_time": "2025-01-20T17:00:00Z",
  "created_at": "2025-01-15T10:00:00Z"
}
```

### 2. Get Activity Details

**Endpoint**: `GET /api/activities/{activity_id}`

All datetime fields in the response now include UTC timezone:

```json
{
  "id": 1,
  "start_date": "2025-01-20T09:00:00Z",
  "end_date": "2025-01-23T17:00:00Z",
  "registration_open": "2025-01-01T00:00:00Z",
  "registration_close": "2025-01-15T23:59:59Z",
  "created_at": "2025-01-10T10:00:00Z",
  "updated_at": "2025-01-12T14:30:00Z",
  "sessions": [
    {
      "id": 1,
      "session_date": "2025-01-20",
      "start_time": "2025-01-20T09:00:00Z",
      "end_time": "2025-01-20T17:00:00Z",
      "created_at": "2025-01-15T10:00:00Z"
    }
  ]
}
```

### 3. All Other Endpoints

All endpoints that return datetime fields now use UTC format:
- `GET /api/activities/` - List activities
- `GET /api/me/registrations` - My registrations
- `GET /api/attendance/progress` - Attendance progress
- All other endpoints with datetime fields

---

## 📦 Model Updates

### ActivitySession Model

Update your `ActivitySession` model class:

```dart
import 'package:json_annotation/json_annotation.dart';

part 'activity_session.g.dart';

@JsonSerializable()
class ActivitySession {
  final int id;
  @JsonKey(name: 'activity_id')
  final int activityId;
  @JsonKey(name: 'session_number')
  final int sessionNumber;
  @JsonKey(name: 'session_date')
  final DateTime sessionDate;  // Date only (YYYY-MM-DD)
  
  // ✅ CHANGED: Now required DateTime (UTC)
  @JsonKey(name: 'start_time')
  final DateTime startTime;  // Required, UTC datetime
  
  @JsonKey(name: 'end_time')
  final DateTime endTime;    // Required, UTC datetime
  
  final String status;
  @JsonKey(name: 'created_at')
  final DateTime createdAt;
  
  ActivitySession({
    required this.id,
    required this.activityId,
    required this.sessionNumber,
    required this.sessionDate,
    required this.startTime,  // ✅ Now required
    required this.endTime,    // ✅ Now required
    required this.status,
    required this.createdAt,
  });
  
  factory ActivitySession.fromJson(Map<String, dynamic> json) =>
      _$ActivitySessionFromJson(json);
  
  Map<String, dynamic> toJson() => _$ActivitySessionToJson(this);
}
```

### Activity Model

Ensure all datetime fields are parsed correctly:

```dart
@JsonSerializable()
class Activity {
  final int id;
  
  // All datetime fields now UTC
  @JsonKey(name: 'start_date')
  final DateTime startDate;  // UTC
  
  @JsonKey(name: 'end_date')
  final DateTime endDate;    // UTC
  
  @JsonKey(name: 'registration_open')
  final DateTime? registrationOpen;  // UTC
  
  @JsonKey(name: 'registration_close')
  final DateTime? registrationClose;  // UTC
  
  @JsonKey(name: 'created_at')
  final DateTime createdAt;  // UTC
  
  @JsonKey(name: 'updated_at')
  final DateTime updatedAt;  // UTC
  
  @JsonKey(name: 'published_at')
  final DateTime? publishedAt;  // UTC
  
  // ... other fields
  
  Activity({
    required this.id,
    required this.startDate,
    required this.endDate,
    this.registrationOpen,
    this.registrationClose,
    required this.createdAt,
    required this.updatedAt,
    this.publishedAt,
    // ... other fields
  });
  
  factory Activity.fromJson(Map<String, dynamic> json) =>
      _$ActivityFromJson(json);
  
  Map<String, dynamic> toJson() => _$ActivityToJson(this);
}
```

---

## 💻 Code Examples

### 1. Creating a Session (Updated)

#### Before (❌ OLD WAY)

```dart
Future<void> createSession({
  required int activityId,
  required DateTime sessionDate,
  TimeOfDay? startTime,  // Optional
  TimeOfDay? endTime,    // Optional
}) async {
  final payload = {
    'session_date': formatDate(sessionDate),
    if (startTime != null) 'start_time': formatTime(startTime),
    if (endTime != null) 'end_time': formatTime(endTime),
  };
  
  await apiClient.post('/activities/$activityId/sessions', body: payload);
}
```

#### After (✅ NEW WAY)

```dart
Future<void> createSession({
  required int activityId,
  required DateTime sessionDate,
  required TimeOfDay startTime,  // Required
  required TimeOfDay endTime,   // Required
}) async {
  // Combine date with time to create UTC datetime
  final startDateTime = DateTime.utc(
    sessionDate.year,
    sessionDate.month,
    sessionDate.day,
    startTime.hour,
    startTime.minute,
  );
  
  final endDateTime = DateTime.utc(
    sessionDate.year,
    sessionDate.month,
    sessionDate.day,
    endTime.hour,
    endTime.minute,
  );
  
  final payload = {
    'session_date': formatDate(sessionDate),
    'start_time': formatApiDateTime(startDateTime),  // Required
    'end_time': formatApiDateTime(endDateTime),      // Required
  };
  
  await apiClient.post('/activities/$activityId/sessions', body: payload);
}

// Helper function
String formatApiDateTime(DateTime dateTime) {
  return dateTime.toUtc().toIso8601String();
}

String formatDate(DateTime date) {
  return '${date.year}-${date.month.toString().padLeft(2, '0')}-${date.day.toString().padLeft(2, '0')}';
}
```

### 2. Parsing Session Response

```dart
// Flutter's DateTime.parse() automatically handles UTC format
final session = ActivitySession.fromJson(responseData);

// All datetimes are already UTC
print(session.startTime);  // 2025-01-20 09:00:00.000Z
print(session.endTime);    // 2025-01-20 17:00:00.000Z

// To display in local timezone (for UI)
final localStartTime = session.startTime.toLocal();
print(localStartTime);  // Converted to device's local timezone
```

### 3. Displaying Session Times in UI

```dart
import 'package:intl/intl.dart';

class SessionTimeDisplay extends StatelessWidget {
  final ActivitySession session;
  
  @override
  Widget build(BuildContext context) {
    // Parse UTC datetime
    final startTime = session.startTime.toLocal();
    final endTime = session.endTime.toLocal();
    
    // Format for display
    final timeFormat = DateFormat('h:mm a');
    final dateFormat = DateFormat('MMM d, yyyy');
    
    return Column(
      children: [
        Text('Date: ${dateFormat.format(startTime)}'),
        Text('Time: ${timeFormat.format(startTime)} - ${timeFormat.format(endTime)}'),
      ],
    );
  }
}
```

### 4. Comparing Datetimes

```dart
// All datetimes from API are UTC, so comparisons are straightforward
final now = DateTime.now().toUtc();
final registrationClose = activity.registrationClose;

if (registrationClose != null && now > registrationClose) {
  // Registration is closed
  showMessage('Registration closed');
}

// Comparing session times
final sessionStart = session.startTime;  // Already UTC
final sessionEnd = session.endTime;     // Already UTC
final currentTime = DateTime.now().toUtc();

if (currentTime >= sessionStart && currentTime <= sessionEnd) {
  // Session is currently active
}
```

### 5. Form Input for Session Creation

```dart
class CreateSessionForm extends StatefulWidget {
  @override
  _CreateSessionFormState createState() => _CreateSessionFormState();
}

class _CreateSessionFormState extends State<CreateSessionForm> {
  DateTime? _selectedDate;
  TimeOfDay? _startTime;
  TimeOfDay? _endTime;
  
  Future<void> _submitForm() async {
    // Validate required fields
    if (_selectedDate == null || _startTime == null || _endTime == null) {
      showError('All fields are required');
      return;
    }
    
    // Validate end time is after start time
    if (_endTime!.hour < _startTime!.hour ||
        (_endTime!.hour == _startTime!.hour && _endTime!.minute <= _startTime!.minute)) {
      showError('End time must be after start time');
      return;
    }
    
    // Create UTC datetimes
    final startDateTime = DateTime.utc(
      _selectedDate!.year,
      _selectedDate!.month,
      _selectedDate!.day,
      _startTime!.hour,
      _startTime!.minute,
    );
    
    final endDateTime = DateTime.utc(
      _selectedDate!.year,
      _selectedDate!.month,
      _selectedDate!.day,
      _endTime!.hour,
      _endTime!.minute,
    );
    
    // Submit to API
    await createSession(
      activityId: widget.activityId,
      sessionDate: _selectedDate!,
      startTime: _startTime!,
      endTime: _endTime!,
    );
  }
  
  @override
  Widget build(BuildContext context) {
    return Form(
      child: Column(
        children: [
          // Date picker
          ListTile(
            title: Text('Session Date'),
            trailing: Text(_selectedDate != null
                ? DateFormat('MMM d, yyyy').format(_selectedDate!)
                : 'Select date'),
            onTap: () async {
              final date = await showDatePicker(
                context: context,
                initialDate: DateTime.now(),
                firstDate: DateTime.now(),
                lastDate: DateTime.now().add(Duration(days: 365)),
              );
              setState(() => _selectedDate = date);
            },
          ),
          
          // Start time picker (required)
          ListTile(
            title: Text('Start Time *'),
            trailing: Text(_startTime != null
                ? _startTime!.format(context)
                : 'Select time'),
            onTap: () async {
              final time = await showTimePicker(
                context: context,
                initialTime: _startTime ?? TimeOfDay.now(),
              );
              setState(() => _startTime = time);
            },
          ),
          
          // End time picker (required)
          ListTile(
            title: Text('End Time *'),
            trailing: Text(_endTime != null
                ? _endTime!.format(context)
                : 'Select time'),
            onTap: () async {
              final time = await showTimePicker(
                context: context,
                initialTime: _endTime ?? TimeOfDay.now(),
              );
              setState(() => _endTime = time);
            },
          ),
          
          ElevatedButton(
            onPressed: _submitForm,
            child: Text('Create Session'),
          ),
        ],
      ),
    );
  }
}
```

### 6. Datetime Utility Functions

Create a utility file for datetime operations:

```dart
// lib/utils/datetime_utils.dart
import 'package:intl/intl.dart';

class DateTimeUtils {
  /// Parse UTC datetime from API response
  static DateTime parseApiDateTime(String value) {
    return DateTime.parse(value).toUtc();
  }
  
  /// Format datetime for API request (UTC)
  static String formatApiDateTime(DateTime dateTime) {
    return dateTime.toUtc().toIso8601String();
  }
  
  /// Format date only for API (YYYY-MM-DD)
  static String formatApiDate(DateTime date) {
    return DateFormat('yyyy-MM-dd').format(date);
  }
  
  /// Combine date and time into UTC datetime
  static DateTime combineDateAndTime(DateTime date, TimeOfDay time) {
    return DateTime.utc(
      date.year,
      date.month,
      date.day,
      time.hour,
      time.minute,
    );
  }
  
  /// Format datetime for display (local timezone)
  static String formatDisplayDateTime(DateTime dateTime) {
    final local = dateTime.toLocal();
    return DateFormat('MMM d, yyyy h:mm a').format(local);
  }
  
  /// Format time only for display (local timezone)
  static String formatDisplayTime(DateTime dateTime) {
    final local = dateTime.toLocal();
    return DateFormat('h:mm a').format(local);
  }
  
  /// Check if datetime is in the past (UTC comparison)
  static bool isPast(DateTime dateTime) {
    return DateTime.now().toUtc().isAfter(dateTime);
  }
  
  /// Check if datetime is in the future (UTC comparison)
  static bool isFuture(DateTime dateTime) {
    return DateTime.now().toUtc().isBefore(dateTime);
  }
}
```

---

## 🔧 Migration Steps

### Step 1: Update Dependencies

Ensure you have the latest packages:

```yaml
dependencies:
  flutter:
    sdk: flutter
  intl: ^0.19.0  # For date formatting
  json_annotation: ^4.8.1
  http: ^1.1.0

dev_dependencies:
  build_runner: ^2.4.6
  json_serializable: ^6.7.1
```

### Step 2: Update Model Classes

1. Update `ActivitySession` model:
   - Change `startTime` and `endTime` from `Time?` to `DateTime` (required)
   - Update JSON serialization

2. Verify all datetime fields in other models use `DateTime` type

3. Run code generation:
   ```bash
   flutter pub run build_runner build --delete-conflicting-outputs
   ```

### Step 3: Update API Client

1. Update session creation method to send full UTC datetimes
2. Ensure all datetime serialization uses UTC format
3. Test API calls with new format

### Step 4: Update UI Components

1. Update session creation form:
   - Make start/end time fields required
   - Update validation logic
   - Update submit handler to create UTC datetimes

2. Update session display:
   - Parse UTC datetimes correctly
   - Convert to local timezone for display
   - Update date/time formatting

3. Update all datetime displays:
   - Ensure proper UTC parsing
   - Convert to local timezone for user display

### Step 5: Update Tests

1. Update unit tests with new datetime format
2. Update integration tests
3. Test session creation with required fields
4. Test datetime parsing and display

### Step 6: Deploy and Monitor

1. Deploy updated app
2. Monitor for datetime-related errors
3. Check API logs for validation errors
4. Gather user feedback

---

## ✅ Testing Checklist

### API Integration Tests

- [ ] Create session with required `start_time` and `end_time`
- [ ] Verify session creation fails without `start_time`
- [ ] Verify session creation fails without `end_time`
- [ ] Verify datetime format is correct (UTC with 'Z' suffix)
- [ ] Test parsing all datetime fields from API responses
- [ ] Test datetime comparisons (past/future checks)

### UI Tests

- [ ] Session creation form requires start/end time
- [ ] Date picker works correctly
- [ ] Time pickers work correctly
- [ ] Form validation prevents submission without times
- [ ] Form validation ensures end time > start time
- [ ] Session times display correctly in local timezone
- [ ] All datetime displays show correct local time

### Edge Cases

- [ ] Handle timezone conversion correctly
- [ ] Handle daylight saving time transitions
- [ ] Handle datetime parsing errors gracefully
- [ ] Handle null datetime fields (where allowed)
- [ ] Test with different device timezones

### Regression Tests

- [ ] All existing features still work
- [ ] Activity listing works
- [ ] Registration flow works
- [ ] Attendance tracking works
- [ ] All datetime displays work correctly

---

## 🐛 Common Issues & Solutions

### Issue 1: "start_time is required" Error

**Problem**: API returns 422 validation error when creating session.

**Solution**: Ensure you're sending both `start_time` and `end_time` as full UTC datetimes:

```dart
// ❌ Wrong
'start_time': '09:00:00'

// ✅ Correct
'start_time': '2025-01-20T09:00:00Z'
```

### Issue 2: Timezone Display Issues

**Problem**: Times display in wrong timezone.

**Solution**: Always convert UTC to local for display:

```dart
// ❌ Wrong - displays UTC time
Text(session.startTime.toString())

// ✅ Correct - displays local time
Text(DateTimeUtils.formatDisplayTime(session.startTime.toLocal()))
```

### Issue 3: DateTime Parsing Errors

**Problem**: `DateTime.parse()` fails on some datetime strings.

**Solution**: Ensure API returns ISO 8601 format with 'Z' suffix. If not, handle parsing:

```dart
DateTime parseDateTime(String value) {
  try {
    return DateTime.parse(value).toUtc();
  } catch (e) {
    // Handle parsing error
    throw FormatException('Invalid datetime format: $value');
  }
}
```

### Issue 4: Form Validation Not Working

**Problem**: Form allows submission without required times.

**Solution**: Add proper validation:

```dart
String? validateStartTime(TimeOfDay? value) {
  if (value == null) {
    return 'Start time is required';
  }
  return null;
}

String? validateEndTime(TimeOfDay? value, TimeOfDay? startTime) {
  if (value == null) {
    return 'End time is required';
  }
  if (startTime != null) {
    if (value.hour < startTime.hour ||
        (value.hour == startTime.hour && value.minute <= startTime.minute)) {
      return 'End time must be after start time';
    }
  }
  return null;
}
```

### Issue 5: Comparison Logic Broken

**Problem**: Datetime comparisons don't work correctly.

**Solution**: Always compare in UTC:

```dart
// ❌ Wrong - mixing timezones
final now = DateTime.now();
if (now > session.startTime) { ... }

// ✅ Correct - both in UTC
final now = DateTime.now().toUtc();
if (now > session.startTime) { ... }
```

---

## 📚 Additional Resources

- [Flutter DateTime Documentation](https://api.flutter.dev/flutter/dart-core/DateTime-class.html)
- [ISO 8601 Format](https://en.wikipedia.org/wiki/ISO_8601)
- [UTC Timezone Best Practices](https://en.wikipedia.org/wiki/Coordinated_Universal_Time)
- [CAMS API Documentation](../../api/README.md)

---

## 🆘 Support

If you encounter issues during migration:

1. Check this guide's [Common Issues](#common-issues-solutions) section
2. Review API error responses for validation details
3. Contact the backend team with:
   - API endpoint that's failing
   - Request payload you're sending
   - Error response you're receiving
   - Flutter/Dart version you're using

---

**Last Updated**: January 2025  
**API Version**: v1.0.0  
**Migration Deadline**: TBD









