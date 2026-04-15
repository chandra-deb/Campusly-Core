# Attendance API Documentation for Flutter Developers

This documentation details the API endpoints for managing attendance in the Campus Activity Management System (CAMS), with specific focus on Flutter integration.

## Base URL
`https://api.cams-system.com/api/v1` (Replace with actual base URL)

## Authentication
All endpoints require JWT authentication.
`Authorization: Bearer <jwt_token>`

---

## Important Changes (2025-01-XX)

### ⚠️ Breaking Changes

1. **ActivitySession Model Changes:**
   - ❌ **Removed:** `total_windows` field
   - ✅ **Added:** `start_time` (optional) and `end_time` (optional) fields

2. **Session Creation Request:**
   - ❌ **Removed:** `total_windows` parameter
   - ✅ **Added:** `start_time` and `end_time` parameters (both optional)

3. **QR Scan Response:**
   - Updated response format (see details below)

### ✅ Non-Breaking Changes

- Performance improvements (internal)
- Additional validation (may return new error messages)
- Timezone standardization (internal)

---

## President Endpoints

### 1. Create Attendance Window

**Endpoint:** `POST /attendance/sessions/{session_id}/windows`

**Description:**
Create a new QR code attendance window for a session. Can be created as "live" (starts immediately) or "scheduled" (future time).

**Path Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| session_id | int | Activity session ID |

**Request Body:**

**For Live Window (starts immediately):**
```json
{
  "is_live": true,
  "duration_minutes": 10,
  "attendance_mode": "STATIC_QR"
}
```

**For Scheduled Window:**
```json
{
  "is_live": false,
  "opens_at": "2025-01-20T09:00:00Z",
  "closes_at": "2025-01-20T09:15:00Z",
  "attendance_mode": "STATIC_QR"
}
```

**For Volunteer Mode Window:**
```json
{
  "is_live": true,
  "duration_minutes": 30,
  "attendance_mode": "VOLUNTEER"
}
```

**Request Fields:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| is_live | bool | Yes | If true, window starts immediately |
| duration_minutes | int | If is_live | Duration in minutes (1-60) |
| opens_at | datetime | If not is_live | Scheduled open time (ISO 8601) |
| closes_at | datetime | If not is_live | Scheduled close time (ISO 8601) |
| attendance_mode | string | No | `STATIC_QR` (default) or `VOLUNTEER` |

**Response:** `201 Created`
```json
{
  "id": 1,
  "session_id": 5,
  "window_number": 1,
  "qr_token": "Abc123SecureToken456...",
  "opens_at": "2025-01-20T09:00:00Z",
  "closes_at": "2025-01-20T09:10:00Z",
  "is_active": true,
  "attendance_mode": "STATIC_QR",
  "created_at": "2025-01-20T09:00:00Z"
}
```

**Flutter Example:**
```dart
Future<AttendanceWindow> createLiveWindow(int sessionId, int durationMinutes) async {
  final response = await http.post(
    Uri.parse('$baseUrl/attendance/sessions/$sessionId/windows'),
    headers: {
      'Authorization': 'Bearer $token',
      'Content-Type': 'application/json',
    },
    body: jsonEncode({
      'is_live': true,
      'duration_minutes': durationMinutes,
    }),
  );
  
  if (response.statusCode == 201) {
    return AttendanceWindow.fromJson(jsonDecode(response.body));
  } else {
    throw Exception('Failed to create window: ${response.body}');
  }
}
```

**Error Responses:**
- `400` - Validation error (overlapping windows, invalid times, etc.)
- `403` - Not president of this organization
- `404` - Session not found

---

### 2. List Session Windows

**Endpoint:** `GET /attendance/sessions/{session_id}/windows`

**Description:**
Get all attendance windows for a session, ordered by window number.

**Response:** `200 OK`
```json
[
  {
    "id": 1,
    "session_id": 5,
    "window_number": 1,
    "qr_token": "Abc123...",
    "opens_at": "2025-01-20T09:00:00Z",
    "closes_at": "2025-01-20T09:10:00Z",
    "is_active": true,
    "attendance_mode": "STATIC_QR",
    "created_at": "2025-01-20T09:00:00Z"
  },
  {
    "id": 2,
    "session_id": 5,
    "window_number": 2,
    "qr_token": "Def456...",
    "opens_at": "2025-01-20T10:30:00Z",
    "closes_at": "2025-01-20T10:40:00Z",
    "is_active": true,
    "attendance_mode": "VOLUNTEER",
    "created_at": "2025-01-20T10:30:00Z"
  }
]
```

---

### 3. Get Window Details

**Endpoint:** `GET /attendance/windows/{window_id}`

**Description:**
Get details of a specific attendance window, including QR token for display.

**Response:** `200 OK`
```json
{
  "id": 1,
  "session_id": 5,
  "window_number": 1,
  "qr_token": "Abc123SecureToken456...",
  "opens_at": "2025-01-20T09:00:00Z",
  "closes_at": "2025-01-20T09:10:00Z",
  "is_active": true,
  "attendance_mode": "STATIC_QR",
  "created_at": "2025-01-20T09:00:00Z"
}
```

**Flutter QR Code Display Example:**
```dart
import 'package:qr_flutter/qr_flutter.dart';

Widget buildQRCode(AttendanceWindow window) {
  // Construct QR code URL
  final qrUrl = 'https://cams.edu/scan?token=${window.qrToken}';
  
  return QrImageView(
    data: qrUrl,
    version: QrVersions.auto,
    size: 200.0,
  );
}
```

---

### 4. Close Window Early

**Endpoint:** `POST /attendance/windows/{window_id}/close`

**Description:**
Manually close an attendance window to stop accepting scans, even if time hasn't expired.

**Response:** `200 OK`
```json
{
  "id": 1,
  "session_id": 5,
  "window_number": 1,
  "qr_token": "Abc123...",
  "opens_at": "2025-01-20T09:00:00Z",
  "closes_at": "2025-01-20T09:10:00Z",
  "is_active": false,
  "created_at": "2025-01-20T09:00:00Z"
}
```

---

## Student Endpoints

### 5. Scan QR Code

**Endpoint:** `POST /attendance/scan`

**Description:**
Scan a QR code to record attendance. Validates registration, window status, and time constraints.

**Request Body:**
```json
{
  "qr_token": "Abc123SecureToken456..."
}
```

**Request Fields:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| qr_token | string | Yes | Token from scanned QR code |

**Response (Success):** `200 OK`
```json
{
  "message": "Attendance recorded successfully!",
  "attendance_check_id": 42
}
```

**Flutter Example:**
```dart
Future<QRScanResult> scanQRCode(String qrToken) async {
  final response = await http.post(
    Uri.parse('$baseUrl/attendance/scan'),
    headers: {
      'Authorization': 'Bearer $token',
      'Content-Type': 'application/json',
    },
    body: jsonEncode({
      'qr_token': qrToken,
    }),
  );
  
  if (response.statusCode == 200) {
    return QRScanResult.fromJson(jsonDecode(response.body));
  } else {
    final error = jsonDecode(response.body);
    throw AttendanceException(error['detail'] ?? 'Scan failed');
  }
}
```

**Error Responses:**

| Status | Condition | Response Body |
|--------|-----------|---------------|
| `400` | Window closed or QR expired | `{"detail": "This QR code has expired..."}` |
| `403` | Not registered for activity | `{"detail": "You are not registered..."}` |
| `404` | Invalid QR code | `{"detail": "Invalid QR code..."}` |
| `409` | Already scanned | `{"detail": "You have already scanned..."}` |

**Flutter Error Handling:**
```dart
try {
  final result = await scanQRCode(qrToken);
  showSuccessSnackBar(result.message);
} on AttendanceException catch (e) {
  if (e.statusCode == 409) {
    showInfoSnackBar('You have already scanned this QR code');
  } else if (e.statusCode == 403) {
    showErrorSnackBar('You are not registered for this activity');
  } else {
    showErrorSnackBar(e.message);
  }
}
```

---

### 6. View Attendance Progress

**Endpoint:** `GET /attendance/activities/{activity_id}/progress`

**Description:**
View your attendance progress for an activity, showing per-session and per-window attendance status.

**Path Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| activity_id | int | Activity ID |

**Response:** `200 OK`
```json
{
  "activity_id": 10,
  "activity_title": "Leadership Workshop",
  "sessions": [
    {
      "session_id": 5,
      "session_number": 1,
      "session_date": "2025-01-20",
      "total_windows": 3,
      "attended_windows": 3,
      "is_complete": true,
      "windows": [
        {
          "window_id": 1,
          "window_number": 1,
          "attended": true,
          "scanned_at": "2025-01-20T09:05:00Z"
        },
        {
          "window_id": 2,
          "window_number": 2,
          "attended": true,
          "scanned_at": "2025-01-20T10:35:00Z"
        },
        {
          "window_id": 3,
          "window_number": 3,
          "attended": true,
          "scanned_at": "2025-01-20T11:55:00Z"
        }
      ]
    },
    {
      "session_id": 6,
      "session_number": 2,
      "session_date": "2025-01-21",
      "total_windows": 3,
      "attended_windows": 1,
      "is_complete": false,
      "windows": [
        {
          "window_id": 4,
          "window_number": 1,
          "attended": true,
          "scanned_at": "2025-01-21T09:03:00Z"
        },
        {
          "window_id": 5,
          "window_number": 2,
          "attended": false,
          "scanned_at": null
        },
        {
          "window_id": 6,
          "window_number": 3,
          "attended": false,
          "scanned_at": null
        }
      ]
    }
  ],
  "summary": {
    "total_sessions": 2,
    "completed_sessions": 1,
    "total_windows": 6,
    "attended_windows": 4
  }
}
```

**Important Notes:**
- `total_windows` is now **calculated dynamically** from actual window count
- No longer stored in database - always reflects current window count
- `total_windows` in response = `len(windows)` for that session

**Flutter Example:**
```dart
Future<AttendanceProgress> getAttendanceProgress(int activityId) async {
  final response = await http.get(
    Uri.parse('$baseUrl/attendance/activities/$activityId/progress'),
    headers: {
      'Authorization': 'Bearer $token',
    },
  );
  
  if (response.statusCode == 200) {
    return AttendanceProgress.fromJson(jsonDecode(response.body));
  } else {
    throw Exception('Failed to load progress: ${response.body}');
  }
}
```

**Flutter UI Example:**
```dart
Widget buildProgressCard(SessionAttendanceDetail session) {
  return Card(
    child: Column(
      children: [
        Text('Session ${session.sessionNumber}'),
        Text('${session.attendedWindows}/${session.totalWindows} windows'),
        LinearProgressIndicator(
          value: session.attendedWindows / session.totalWindows,
        ),
        if (session.isComplete)
          Icon(Icons.check_circle, color: Colors.green),
        // Show window details
        ...session.windows.map((window) => 
          ListTile(
            leading: window.attended 
              ? Icon(Icons.check, color: Colors.green)
              : Icon(Icons.close, color: Colors.red),
            title: Text('Window ${window.windowNumber}'),
            subtitle: window.scannedAt != null
              ? Text('Scanned: ${formatDateTime(window.scannedAt)}')
              : Text('Not scanned'),
          ),
        ),
      ],
    ),
  );
}
```

---

## Data Models

### AttendanceWindow
```dart
enum AttendanceMode { staticQr, volunteer }

class AttendanceWindow {
  final int id;
  final int sessionId;
  final int windowNumber;
  final String qrToken;
  final DateTime opensAt;
  final DateTime closesAt;
  final bool isActive;
  final AttendanceMode attendanceMode;
  final DateTime createdAt;
  
  AttendanceWindow({
    required this.id,
    required this.sessionId,
    required this.windowNumber,
    required this.qrToken,
    required this.opensAt,
    required this.closesAt,
    required this.isActive,
    required this.attendanceMode,
    required this.createdAt,
  });
  
  factory AttendanceWindow.fromJson(Map<String, dynamic> json) {
    return AttendanceWindow(
      id: json['id'],
      sessionId: json['session_id'],
      windowNumber: json['window_number'],
      qrToken: json['qr_token'],
      opensAt: DateTime.parse(json['opens_at']),
      closesAt: DateTime.parse(json['closes_at']),
      isActive: json['is_active'],
      attendanceMode: json['attendance_mode'] == 'VOLUNTEER' 
          ? AttendanceMode.volunteer 
          : AttendanceMode.staticQr,
      createdAt: DateTime.parse(json['created_at']),
    );
  }
  
  /// Returns true if this window uses volunteer verification
  bool get isVolunteerMode => attendanceMode == AttendanceMode.volunteer;
}
```

### QRScanResult
```dart
class QRScanResult {
  final String message;
  final int attendanceCheckId;
  
  QRScanResult({
    required this.message,
    required this.attendanceCheckId,
  });
  
  factory QRScanResult.fromJson(Map<String, dynamic> json) {
    return QRScanResult(
      message: json['message'],
      attendanceCheckId: json['attendance_check_id'],
    );
  }
}
```

### AttendanceProgress
```dart
class AttendanceProgress {
  final int activityId;
  final String activityTitle;
  final List<SessionAttendanceDetail> sessions;
  final AttendanceSummary summary;
  
  AttendanceProgress({
    required this.activityId,
    required this.activityTitle,
    required this.sessions,
    required this.summary,
  });
  
  factory AttendanceProgress.fromJson(Map<String, dynamic> json) {
    return AttendanceProgress(
      activityId: json['activity_id'],
      activityTitle: json['activity_title'],
      sessions: (json['sessions'] as List)
          .map((s) => SessionAttendanceDetail.fromJson(s))
          .toList(),
      summary: AttendanceSummary.fromJson(json['summary']),
    );
  }
}

class SessionAttendanceDetail {
  final int sessionId;
  final int sessionNumber;
  final String sessionDate;
  final int totalWindows;  // Calculated dynamically
  final int attendedWindows;
  final bool isComplete;
  final List<WindowAttendanceDetail> windows;
  
  // ... fromJson implementation
}

class WindowAttendanceDetail {
  final int windowId;
  final int windowNumber;
  final bool attended;
  final DateTime? scannedAt;
  
  // ... fromJson implementation
}
```

---

## Migration Guide for Flutter Team

### Step 1: Update ActivitySession Model

**Remove:**
```dart
final int totalWindows;  // ❌ Remove this field
```

**Add:**
```dart
final TimeOfDay? startTime;  // ✅ Add this field
final TimeOfDay? endTime;    // ✅ Add this field
```

### Step 2: Update Session Creation

**Before:**
```dart
final request = {
  'session_date': '2025-01-20',
  'total_windows': 2,  // ❌ Remove this
};
```

**After:**
```dart
final request = {
  'session_date': '2025-01-20',
  'start_time': '09:00:00',  // ✅ Optional
  'end_time': '17:00:00',    // ✅ Optional
};
```

### Step 3: Update QR Scan Response Handling

**Before:**
```dart
// Old response had: success, session_number, window_number
if (response['success']) {
  // ...
}
```

**After:**
```dart
// New response has: message, attendance_check_id
final result = QRScanResult.fromJson(response);
showMessage(result.message);
```

### Step 4: Update Progress Display

**Note:** `total_windows` in progress response is now calculated dynamically. No code changes needed, but be aware:
- `total_windows` = actual count of windows created for that session
- If a window is deleted, `total_windows` will decrease
- If a window is added, `total_windows` will increase

---

## Best Practices

### 1. QR Code Scanning
- Always validate QR token format before sending to API
- Show clear error messages for each error type (403, 404, 409, 400)
- Handle network errors gracefully
- Consider adding retry logic for network failures

### 2. Progress Display
- Show loading state while fetching progress
- Display progress percentage: `attended_windows / total_windows`
- Use visual indicators (checkmarks, progress bars) for better UX
- Show timestamps for scanned windows

### 3. Window Management (Presidents)
- Refresh window list after creating/closing windows
- Show window status (active/inactive) clearly
- Display countdown timer for active windows
- Allow quick close action for active windows

### 4. Error Handling
```dart
class AttendanceException implements Exception {
  final String message;
  final int? statusCode;
  
  AttendanceException(this.message, [this.statusCode]);
  
  @override
  String toString() => message;
}

// Usage
try {
  await scanQRCode(token);
} on AttendanceException catch (e) {
  // Handle specific error types
  switch (e.statusCode) {
    case 403:
      // Not registered
      break;
    case 409:
      // Already scanned
      break;
    default:
      // Other errors
  }
}
```

---

## Testing Checklist

- [ ] Test QR code scanning with valid token
- [ ] Test QR code scanning with invalid token
- [ ] Test scanning when not registered (403)
- [ ] Test scanning expired window (400)
- [ ] Test scanning already-scanned window (409)
- [ ] Test creating live window
- [ ] Test creating scheduled window
- [ ] Test closing window early
- [ ] Test viewing attendance progress
- [ ] Test progress with multiple sessions
- [ ] Test progress with partial attendance
- [ ] Verify `total_windows` is calculated correctly
- [ ] Test session creation with new time fields
- [ ] Test session creation without time fields (backward compatibility)

---

## Related Documentation

- [Attendance System Updates](../features/ATTENDANCE_SYSTEM_UPDATES.md)
- [Attendance API (General)](attendance.md)
- [Activities API Flutter](activities_api_flutter.md)

---

## Support

For questions or issues, contact the backend team or refer to the main API documentation.
