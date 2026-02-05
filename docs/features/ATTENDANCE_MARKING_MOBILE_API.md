# 📱 Attendance Marking - Mobile App Integration Guide

> **Version**: 1.0  
> **Last Updated**: January 7, 2026  
> **Backend Contact**: Backend Team

---

## 📋 Overview

This document describes the API integration for the **Attendance Marking** feature in the mobile app. Students scan a QR code to mark their attendance for activity sessions.

### User Flow
```
1. Student scans QR code at venue
2. Deep link opens app → Attendance Marking page
3. App calls GET /check to verify eligibility
4. If eligible: Show "Mark Attendance" button
5. User taps button → Math puzzle appears (frontend only)
6. User solves puzzle → App calls POST /mark
7. Success animation → Done!
```

---

## 🔗 Deep Link Format

When a student scans the QR code, it contains a URL in this format:

```
https://cams.app/attendance?token=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...
```

### Parsing the Deep Link

```dart
// Flutter example
void handleDeepLink(Uri uri) {
  if (uri.host == 'cams.app' && uri.path == '/attendance') {
    final token = uri.queryParameters['token'];
    if (token != null) {
      // Navigate to AttendanceMarkingPage with token
      Get.toNamed('/attendance', arguments: {'token': token});
    }
  }
}
```

---

## 🔌 API Endpoints

### Base URL
```
Production: https://api.cams.app/api
Development: http://localhost:8000/api
```

### Authentication
All endpoints require JWT authentication:
```
Authorization: Bearer <access_token>
```

---

## 1️⃣ Check Attendance Eligibility

Check if the student can mark attendance for the given QR token.

### Request

```http
GET /api/attendance/check?token={qr_token}
Authorization: Bearer <access_token>
```

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `token` | string | Yes | The JWT token from QR code |

### Response

```json
{
  "status": "ready",
  "marked_at": null,
  "message": null
}
```

### Response Fields

| Field | Type | Description |
|-------|------|-------------|
| `status` | string | Status code (see table below) |
| `marked_at` | datetime \| null | When attendance was marked (only for `completed` status) |
| `message` | string \| null | Human-readable message (for error states) |

### Status Codes

| Status | Meaning | UI Action |
|--------|---------|-----------|
| `ready` | Can mark attendance | Show "Mark Attendance" button |
| `completed` | Already marked | Show success state with `marked_at` timestamp |
| `window_closed` | Window has ended | Show error: "Attendance window has closed" |
| `window_not_open` | Window not started yet | Show error: "Please wait, window not open yet" |
| `not_enrolled` | Not registered for activity | Show error: "You're not registered for this activity" |
| `invalid_token` | QR code invalid/expired | Show error: "Invalid or expired QR code" |

### Example Responses

#### ✅ Ready to Mark
```json
{
  "status": "ready",
  "marked_at": null,
  "message": null
}
```

#### ✅ Already Marked
```json
{
  "status": "completed",
  "marked_at": "2026-01-07T14:05:23Z",
  "message": null
}
```

#### ❌ Window Closed
```json
{
  "status": "window_closed",
  "marked_at": null,
  "message": "The attendance window has closed."
}
```

#### ❌ Not Enrolled
```json
{
  "status": "not_enrolled",
  "marked_at": null,
  "message": "You are not registered for this activity."
}
```

#### ❌ Invalid Token
```json
{
  "status": "invalid_token",
  "marked_at": null,
  "message": "This QR code has expired."
}
```

---

## 2️⃣ Mark Attendance

Submit attendance after the user solves the math puzzle.

### Request

```http
POST /api/attendance/mark
Authorization: Bearer <access_token>
Content-Type: application/json

{
  "token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `token` | string | Yes | The JWT token from QR code |

### Success Response (201 Created)

```json
{
  "success": true,
  "marked_at": "2026-01-07T14:05:23Z",
  "message": "Attendance marked successfully!"
}
```

### Error Responses

#### 400 Bad Request - Window Closed
```json
{
  "detail": "The attendance window has closed."
}
```

#### 403 Forbidden - Not Enrolled
```json
{
  "detail": "You are not registered for this activity."
}
```

#### 409 Conflict - Already Marked
```json
{
  "detail": "You have already marked attendance for this window."
}
```

---

## 🎨 UI Implementation Guide

### Page States

```dart
enum AttendancePageState {
  loading,      // Initial load, checking eligibility
  ready,        // Can mark attendance
  completed,    // Already marked (show success)
  error,        // Show error message
}
```

### State Machine

```
┌─────────────────────────────────────────────────────────────┐
│                                                             │
│  [Page Opens] → Loading                                     │
│       │                                                     │
│       ▼                                                     │
│  GET /check                                                 │
│       │                                                     │
│       ├─→ status="ready" ────────→ [Ready State]           │
│       │                                  │                  │
│       │                                  ▼                  │
│       │                           User taps button          │
│       │                                  │                  │
│       │                                  ▼                  │
│       │                           [Math Puzzle]             │
│       │                                  │                  │
│       │                                  ▼                  │
│       │                           User solves               │
│       │                                  │                  │
│       │                                  ▼                  │
│       │                           POST /mark                │
│       │                                  │                  │
│       │                                  ▼                  │
│       ├─→ status="completed" ────→ [Success State]         │
│       │                                                     │
│       └─→ other status ──────────→ [Error State]           │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

---

## 📱 Screen Mockups

### 1. Loading State
```
┌─────────────────────────────────────┐
│  ⬅️  Attendance                     │
├─────────────────────────────────────┤
│                                     │
│         ⏳ Loading...               │
│                                     │
│    Checking your eligibility...     │
│                                     │
└─────────────────────────────────────┘
```

### 2. Ready State (status="ready")
```
┌─────────────────────────────────────┐
│  ⬅️  Attendance                     │
├─────────────────────────────────────┤
│                                     │
│    📋 Mark Your Attendance          │
│                                     │
│    Ready to mark your attendance!   │
│                                     │
│  ┌───────────────────────────────┐ │
│  │     ⚡ Mark Attendance         │ │
│  └───────────────────────────────┘ │
│                                     │
│  💡 Tap to solve a quick puzzle     │
│                                     │
└─────────────────────────────────────┘
```

### 3. Math Puzzle (Frontend Only)
```
┌─────────────────────────────────────┐
│  🧮 Quick Verification              │
├─────────────────────────────────────┤
│                                     │
│    Solve this to confirm:           │
│                                     │
│       ┌─────────────────┐          │
│       │    24 + 13 = ?  │          │
│       └─────────────────┘          │
│                                     │
│    ┌─────────────────────────┐     │
│    │  [          ]           │     │
│    └─────────────────────────┘     │
│                                     │
│    ⏱️  30 seconds remaining         │
│                                     │
│  ┌───────────────────────────────┐ │
│  │     ✓ Submit Answer            │ │
│  └───────────────────────────────┘ │
│                                     │
└─────────────────────────────────────┘
```

### 4. Success State (status="completed")
```
┌─────────────────────────────────────┐
│  ⬅️  Attendance                     │
├─────────────────────────────────────┤
│                                     │
│         ✨ 🎉 ✨                    │
│                                     │
│     ✅ Attendance Marked!           │
│                                     │
│    Marked at: 2:05 PM               │
│                                     │
│  ┌───────────────────────────────┐ │
│  │     🏠 Back to Home            │ │
│  └───────────────────────────────┘ │
│                                     │
└─────────────────────────────────────┘
```

### 5. Error State
```
┌─────────────────────────────────────┐
│  ⬅️  Attendance                     │
├─────────────────────────────────────┤
│                                     │
│         ⚠️ Cannot Mark              │
│                                     │
│    {error message from API}         │
│                                     │
│  ┌───────────────────────────────┐ │
│  │     🏠 Back to Home            │ │
│  └───────────────────────────────┘ │
│                                     │
└─────────────────────────────────────┘
```

---

## 🧮 Math Puzzle Implementation

The math puzzle is **entirely frontend** - no backend involvement.

### Requirements
- Random addition/subtraction questions
- Numbers between 1-50
- Result always positive (no negative answers)
- 30 second time limit
- New question on wrong answer
- 3 attempts max, then lock for 30 seconds

### Example Implementation

```dart
class MathPuzzle {
  late int num1;
  late int num2;
  late String operator;
  late int correctAnswer;
  
  void generateQuestion() {
    final random = Random();
    num1 = random.nextInt(50) + 1;  // 1-50
    num2 = random.nextInt(50) + 1;  // 1-50
    
    // Randomly choose + or -
    if (random.nextBool()) {
      operator = '+';
      correctAnswer = num1 + num2;
    } else {
      // Ensure result is positive
      if (num1 >= num2) {
        operator = '-';
        correctAnswer = num1 - num2;
      } else {
        operator = '-';
        // Swap so larger number comes first
        final temp = num1;
        num1 = num2;
        num2 = temp;
        correctAnswer = num1 - num2;
      }
    }
  }
  
  bool checkAnswer(int userAnswer) {
    return userAnswer == correctAnswer;
  }
  
  String get questionText => '$num1 $operator $num2 = ?';
}
```

---

## 🔄 Complete Flutter Example

### Controller

```dart
class AttendanceMarkingController extends GetxController {
  final String token;
  
  final status = 'loading'.obs;
  final markedAt = Rxn<DateTime>();
  final errorMessage = Rxn<String>();
  final isSubmitting = false.obs;
  
  AttendanceMarkingController({required this.token});
  
  @override
  void onInit() {
    super.onInit();
    checkEligibility();
  }
  
  Future<void> checkEligibility() async {
    try {
      final response = await _attendanceRepository.checkEligibility(token);
      
      status.value = response.status;
      markedAt.value = response.markedAt;
      errorMessage.value = response.message;
      
    } catch (e) {
      status.value = 'error';
      errorMessage.value = 'Failed to check eligibility. Please try again.';
    }
  }
  
  Future<void> markAttendance() async {
    isSubmitting.value = true;
    
    try {
      final response = await _attendanceRepository.markAttendance(token);
      
      status.value = 'completed';
      markedAt.value = response.markedAt;
      
    } on DioException catch (e) {
      if (e.response?.statusCode == 409) {
        // Already marked - refresh status
        await checkEligibility();
      } else {
        errorMessage.value = e.response?.data['detail'] ?? 'Failed to mark attendance';
        status.value = 'error';
      }
    } finally {
      isSubmitting.value = false;
    }
  }
}
```

### View

```dart
class AttendanceMarkingPage extends GetView<AttendanceMarkingController> {
  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text('Attendance')),
      body: Obx(() {
        switch (controller.status.value) {
          case 'loading':
            return _buildLoading();
          case 'ready':
            return _buildReady();
          case 'completed':
            return _buildSuccess();
          default:
            return _buildError();
        }
      }),
    );
  }
  
  Widget _buildLoading() {
    return Center(
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          CircularProgressIndicator(),
          SizedBox(height: 16),
          Text('Checking eligibility...'),
        ],
      ),
    );
  }
  
  Widget _buildReady() {
    return Center(
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(Icons.check_circle_outline, size: 64, color: Colors.green),
          SizedBox(height: 16),
          Text('Ready to mark your attendance!'),
          SizedBox(height: 24),
          ElevatedButton(
            onPressed: () => _showMathPuzzle(),
            child: Text('⚡ Mark Attendance'),
          ),
        ],
      ),
    );
  }
  
  Widget _buildSuccess() {
    return Center(
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(Icons.check_circle, size: 80, color: Colors.green),
          SizedBox(height: 16),
          Text('✅ Attendance Marked!', style: TextStyle(fontSize: 24)),
          SizedBox(height: 8),
          if (controller.markedAt.value != null)
            Text(
              'Marked at: ${_formatTime(controller.markedAt.value!)}',
              style: TextStyle(color: Colors.grey),
            ),
          SizedBox(height: 24),
          OutlinedButton(
            onPressed: () => Get.offAllNamed('/home'),
            child: Text('🏠 Back to Home'),
          ),
        ],
      ),
    );
  }
  
  Widget _buildError() {
    return Center(
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(Icons.error_outline, size: 64, color: Colors.red),
          SizedBox(height: 16),
          Text(
            controller.errorMessage.value ?? 'Something went wrong',
            textAlign: TextAlign.center,
          ),
          SizedBox(height: 24),
          OutlinedButton(
            onPressed: () => Get.back(),
            child: Text('🏠 Back to Home'),
          ),
        ],
      ),
    );
  }
  
  void _showMathPuzzle() {
    // Show math puzzle dialog/bottom sheet
    // On success, call controller.markAttendance()
  }
  
  String _formatTime(DateTime dt) {
    return DateFormat('h:mm a').format(dt.toLocal());
  }
}
```

---

## ⚠️ Error Handling

### HTTP Status Codes

| Code | Meaning | Action |
|------|---------|--------|
| 200 | Success (check endpoint) | Parse response, update UI |
| 201 | Created (mark endpoint) | Show success state |
| 400 | Bad Request | Show error message from `detail` |
| 401 | Unauthorized | Redirect to login |
| 403 | Forbidden | Show "Not registered" error |
| 409 | Conflict | Already marked - show success |
| 500 | Server Error | Show generic error, allow retry |

### Retry Logic

```dart
// For check endpoint - retry on network error
Future<void> checkWithRetry() async {
  for (int i = 0; i < 3; i++) {
    try {
      await checkEligibility();
      return;
    } catch (e) {
      if (i == 2) rethrow;
      await Future.delayed(Duration(seconds: 1));
    }
  }
}
```

---

## 🧪 Testing

### Test Scenarios

| Scenario | Token | Expected Status |
|----------|-------|-----------------|
| Can mark | Valid token, within window | `ready` |
| Already marked | Valid token, student marked | `completed` |
| Window closed | Valid token, window ended | `window_closed` |
| Not enrolled | Valid token, student not registered | `not_enrolled` |
| Expired token | Expired JWT | `invalid_token` |
| Invalid token | Random string | `invalid_token` |

### Mock Response for Development

```dart
// For local testing without backend
AttendanceEligibilityResponse mockCheckResponse(String status) {
  switch (status) {
    case 'ready':
      return AttendanceEligibilityResponse(status: 'ready');
    case 'completed':
      return AttendanceEligibilityResponse(
        status: 'completed',
        markedAt: DateTime.now().subtract(Duration(minutes: 5)),
      );
    case 'window_closed':
      return AttendanceEligibilityResponse(
        status: 'window_closed',
        message: 'The attendance window has closed.',
      );
    default:
      return AttendanceEligibilityResponse(
        status: 'invalid_token',
        message: 'Invalid QR code.',
      );
  }
}
```

---

## 📝 Checklist

Before release, verify:

- [ ] Deep link handling works from QR scanner
- [ ] Loading state shows while checking
- [ ] "Ready" state shows mark button
- [ ] "Completed" state shows timestamp
- [ ] All error states display correctly
- [ ] Math puzzle generates random questions
- [ ] Math puzzle has 30s timer
- [ ] Wrong answers generate new questions
- [ ] Success animation plays after marking
- [ ] Back navigation works from all states
- [ ] Works offline (shows appropriate error)
- [ ] Works with poor network (retry logic)

---

## 🆘 Support

For questions or issues:
- **Backend Issues**: Create ticket with API request/response
- **Slack**: #mobile-dev channel

---

*Document maintained by Backend Team*
