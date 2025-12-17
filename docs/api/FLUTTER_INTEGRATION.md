# CAMS API - Flutter Integration Guide

> Complete guide for Flutter/Dart developers to integrate with the CAMS API.

## Table of Contents
1. [Authentication Setup](#authentication-setup)
2. [API Client Class](#api-client-class)
3. [Model Classes](#model-classes)
4. [Endpoint Examples](#endpoint-examples)
5. [Error Handling](#error-handling)

---

## Authentication Setup

CAMS uses **HTTP Basic Authentication**. You'll need to encode credentials in Base64.

```dart
import 'dart:convert';

String createBasicAuth(String username, String password) {
  final credentials = '$username:$password';
  final encoded = base64Encode(utf8.encode(credentials));
  return 'Basic $encoded';
}
```

---

## API Client Class

Here's a complete API client class for Flutter:

```dart
import 'dart:convert';
import 'package:http/http.dart' as http;

/// CAMS API Client for Flutter
class CamsApiClient {
  final String baseUrl;
  String? _authHeader;
  
  CamsApiClient({
    this.baseUrl = 'http://localhost:8000/api',
  });
  
  /// Set authentication credentials
  void setCredentials(String username, String password) {
    final credentials = base64Encode(utf8.encode('$username:$password'));
    _authHeader = 'Basic $credentials';
  }
  
  /// Clear authentication
  void clearCredentials() {
    _authHeader = null;
  }
  
  /// Check if authenticated
  bool get isAuthenticated => _authHeader != null;
  
  /// Common headers
  Map<String, String> get _headers => {
    if (_authHeader != null) 'Authorization': _authHeader!,
    'Content-Type': 'application/json',
    'Accept': 'application/json',
  };
  
  /// GET request
  Future<http.Response> get(String endpoint, {Map<String, String>? queryParams}) async {
    var uri = Uri.parse('$baseUrl$endpoint');
    if (queryParams != null) {
      uri = uri.replace(queryParameters: queryParams);
    }
    return http.get(uri, headers: _headers);
  }
  
  /// POST request
  Future<http.Response> post(String endpoint, {Map<String, dynamic>? body}) async {
    return http.post(
      Uri.parse('$baseUrl$endpoint'),
      headers: _headers,
      body: body != null ? jsonEncode(body) : null,
    );
  }
  
  /// PATCH request
  Future<http.Response> patch(String endpoint, {Map<String, dynamic>? body}) async {
    return http.patch(
      Uri.parse('$baseUrl$endpoint'),
      headers: _headers,
      body: body != null ? jsonEncode(body) : null,
    );
  }
  
  /// DELETE request
  Future<http.Response> delete(String endpoint) async {
    return http.delete(Uri.parse('$baseUrl$endpoint'), headers: _headers);
  }
}
```

---

## Model Classes

### Activity Model

```dart
import 'package:json_annotation/json_annotation.dart';

part 'activity.g.dart';

enum ActivityStatus { DRAFT, PUBLISHED, CANCELLED, COMPLETED }
enum ActivityType { SEMINAR, WORKSHOP, COMPETITION, VOLUNTEER, MEETING, OTHER }

@JsonSerializable()
class Activity {
  final int id;
  @JsonKey(name: 'org_id')
  final int orgId;
  final String title;
  final String? description;
  final String? location;
  final String? category;
  final ActivityType type;
  @JsonKey(name: 'max_participants')
  final int? maxParticipants;
  @JsonKey(name: 'has_waitlist')
  final bool hasWaitlist;
  @JsonKey(name: 'start_date')
  final DateTime startDate;
  @JsonKey(name: 'end_date')
  final DateTime endDate;
  final ActivityStatus status;
  @JsonKey(name: 'created_at')
  final DateTime createdAt;
  
  Activity({
    required this.id,
    required this.orgId,
    required this.title,
    this.description,
    this.location,
    this.category,
    required this.type,
    this.maxParticipants,
    required this.hasWaitlist,
    required this.startDate,
    required this.endDate,
    required this.status,
    required this.createdAt,
  });
  
  factory Activity.fromJson(Map<String, dynamic> json) => _$ActivityFromJson(json);
  Map<String, dynamic> toJson() => _$ActivityToJson(this);
}
```

### Registration Model

```dart
enum RegistrationStatus { REGISTERED, WAITLISTED, CANCELLED, WITHDRAWN }

@JsonSerializable()
class Registration {
  final int id;
  @JsonKey(name: 'activity_id')
  final int activityId;
  @JsonKey(name: 'student_id')
  final int studentId;
  final RegistrationStatus status;
  @JsonKey(name: 'registered_at')
  final DateTime registeredAt;
  
  Registration({
    required this.id,
    required this.activityId,
    required this.studentId,
    required this.status,
    required this.registeredAt,
  });
  
  factory Registration.fromJson(Map<String, dynamic> json) => _$RegistrationFromJson(json);
}
```

### User Model

```dart
enum UserType { STUDENT, ADMIN }

@JsonSerializable()
class User {
  final String id;
  final String email;
  final String name;
  @JsonKey(name: 'user_type')
  final UserType userType;
  @JsonKey(name: 'is_active')
  final bool isActive;
  @JsonKey(name: 'created_at')
  final DateTime createdAt;
  
  User({
    required this.id,
    required this.email,
    required this.name,
    required this.userType,
    required this.isActive,
    required this.createdAt,
  });
  
  factory User.fromJson(Map<String, dynamic> json) => _$UserFromJson(json);
}
```

---

## Endpoint Examples

### Authentication Test

```dart
Future<User?> testAuth(CamsApiClient client) async {
  final response = await client.get('/auth/me');
  
  if (response.statusCode == 200) {
    return User.fromJson(jsonDecode(response.body));
  } else if (response.statusCode == 401) {
    throw AuthException('Invalid credentials');
  }
  return null;
}
```

### Register Student

```dart
Future<void> registerStudent(CamsApiClient client, {
  required String email,
  required String password,
  required String name,
  required String studentId,
  required String department,
  required int year,
  required String phone,
}) async {
  final response = await client.post('/auth/register', body: {
    'email': email,
    'password': password,
    'name': name,
    'student_id': studentId,
    'department': department,
    'year': year,
    'phone': phone,
  });
  
  if (response.statusCode != 201) {
    final error = jsonDecode(response.body);
    throw ApiException(error['detail'] ?? 'Registration failed');
  }
}
```

### List Activities

```dart
Future<List<Activity>> listActivities(
  CamsApiClient client, {
  String status = 'PUBLISHED',
  int skip = 0,
  int limit = 20,
  int? orgId,
}) async {
  final queryParams = {
    'status': status,
    'skip': skip.toString(),
    'limit': limit.toString(),
    if (orgId != null) 'org_id': orgId.toString(),
  };
  
  final response = await client.get('/activities/', queryParams: queryParams);
  
  if (response.statusCode == 200) {
    final List<dynamic> data = jsonDecode(response.body);
    return data.map((json) => Activity.fromJson(json)).toList();
  }
  throw ApiException('Failed to load activities');
}
```

### Register for Activity

```dart
Future<RegistrationResult> registerForActivity(
  CamsApiClient client,
  int activityId,
) async {
  final response = await client.post('/activities/$activityId/register');
  
  switch (response.statusCode) {
    case 201:
      return RegistrationResult.fromJson(jsonDecode(response.body));
    case 400:
      throw ValidationException(jsonDecode(response.body)['detail']);
    case 409:
      throw ConflictException('Already registered for this activity');
    default:
      throw ApiException('Registration failed');
  }
}
```

### Scan QR Code (Attendance)

```dart
Future<QRScanResult> scanQRCode(
  CamsApiClient client,
  String qrToken,
) async {
  final response = await client.post('/attendance/scan', body: {
    'qr_token': qrToken,
  });
  
  if (response.statusCode == 200) {
    return QRScanResult.fromJson(jsonDecode(response.body));
  }
  throw ApiException(jsonDecode(response.body)['detail']);
}
```

### Get My Registrations

```dart
Future<MyRegistrations> getMyRegistrations(
  CamsApiClient client, {
  bool includeWithdrawn = false,
}) async {
  final response = await client.get(
    '/me/registrations',
    queryParams: {'include_withdrawn': includeWithdrawn.toString()},
  );
  
  if (response.statusCode == 200) {
    return MyRegistrations.fromJson(jsonDecode(response.body));
  }
  throw ApiException('Failed to load registrations');
}
```

---

## Error Handling

### Exception Classes

```dart
/// Base API exception
class ApiException implements Exception {
  final String message;
  ApiException(this.message);
  
  @override
  String toString() => message;
}

/// Authentication failed
class AuthException extends ApiException {
  AuthException(super.message);
}

/// Validation error (400)
class ValidationException extends ApiException {
  ValidationException(super.message);
}

/// Resource conflict (409)
class ConflictException extends ApiException {
  ConflictException(super.message);
}

/// Permission denied (403)
class ForbiddenException extends ApiException {
  ForbiddenException(super.message);
}

/// Resource not found (404)
class NotFoundException extends ApiException {
  NotFoundException(super.message);
}
```

### Response Handler

```dart
T handleResponse<T>(
  http.Response response,
  T Function(Map<String, dynamic>) fromJson,
) {
  switch (response.statusCode) {
    case 200:
    case 201:
      return fromJson(jsonDecode(response.body));
    case 400:
      throw ValidationException(jsonDecode(response.body)['detail']);
    case 401:
      throw AuthException('Authentication required');
    case 403:
      throw ForbiddenException('Permission denied');
    case 404:
      throw NotFoundException(jsonDecode(response.body)['detail']);
    case 409:
      throw ConflictException(jsonDecode(response.body)['detail']);
    default:
      throw ApiException('Request failed: ${response.statusCode}');
  }
}
```

---

## Date/Time Handling

The API uses ISO 8601 format for all datetime fields. Use this helper:

```dart
/// Parse datetime from API
DateTime parseApiDateTime(String value) {
  return DateTime.parse(value);
}

/// Format datetime for API
String formatApiDateTime(DateTime value) {
  return value.toUtc().toIso8601String();
}

/// Format date only for API
String formatApiDate(DateTime value) {
  return '${value.year}-${value.month.toString().padLeft(2, '0')}-${value.day.toString().padLeft(2, '0')}';
}
```

---

## Dependencies (pubspec.yaml)

```yaml
dependencies:
  http: ^1.1.0
  json_annotation: ^4.8.1

dev_dependencies:
  build_runner: ^2.4.6
  json_serializable: ^6.7.1
```

Run code generation:
```bash
flutter pub run build_runner build
```

---

## Quick Reference

| Action | Endpoint | Method | Auth Required |
|--------|----------|--------|---------------|
| Test auth | `/auth/me` | GET | Yes |
| Register student | `/auth/register` | POST | No |
| List activities | `/activities/` | GET | Yes |
| Get activity | `/activities/{id}` | GET | Yes |
| Register for activity | `/activities/{id}/register` | POST | Yes (Student) |
| Withdraw | `/activities/{id}/withdraw` | POST | Yes (Student) |
| Scan QR | `/attendance/scan` | POST | Yes (Student) |
| My registrations | `/me/registrations` | GET | Yes (Student) |

---

*Generated for CAMS API v0.1.0*
