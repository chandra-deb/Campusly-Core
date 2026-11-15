# Authentication API Documentation for Flutter Developers

This documentation details the API endpoints for authentication in the Campus Activity Management System (CAMS).

## Base URL
`https://api.cams-system.com/api/v1` (Replace with actual base URL)

---

## Overview

The authentication system supports two types of users:
- **Students** - University students who participate in activities
- **Admins** - University administrators who manage organizations and activities

### Current: HTTP Basic Authentication

All authenticated endpoints currently use HTTP Basic Auth:
```
Authorization: Basic base64(email:password)
```

> ⚠️ **Migration Planned:** JWT Bearer token authentication is planned for a future release. This documentation will be updated when that migration occurs.

---

## 1. Register Student

**Endpoint:** `POST /auth/register`

**Description:**
Register a new student account. After successful registration, the user must login to receive access tokens.

**Headers:**
| Header | Value |
|---|---|
| `Content-Type` | `application/json` |

**Request Body:**

```json
{
  "email": "student@university.edu",
  "password": "SecurePass123",
  "name": "John Doe",
  "student_id": "STU2024001",
  "department": "Computer Science",
  "year": 3,
  "phone": "+1234567890"
}
```

**Request Fields:**
| Field | Type | Required | Description | Validation |
|---|---|---|---|---|
| `email` | `String` | Yes | University email address | Valid email format |
| `password` | `String` | Yes | Account password | Min 8 chars, must contain 1 digit and 1 letter |
| `name` | `String` | Yes | Full name | 2-255 characters |
| `student_id` | `String` | Yes | University student ID | 5-50 characters |
| `department` | `String` | Yes | Department name | 2-255 characters |
| `year` | `int` | Yes | Current academic year | 1-10 |
| `phone` | `String` | Yes | Phone number | Max 20 characters |

**Response:** `201 Created`

```json
{
  "message": "Registration successful! Please login."
}
```

**Error Responses:**

| Status | Description |
|---|---|
| `400 Bad Request` | Validation error (invalid email, weak password, etc.) |
| `409 Conflict` | Email or student_id already exists |

**Validation Error Example:**
```json
{
  "detail": [
    {
      "loc": ["body", "password"],
      "msg": "Password must contain at least one digit",
      "type": "value_error"
    }
  ]
}
```

---

## 2. Register Admin

**Endpoint:** `POST /auth/register/admin`

**Description:**
Register a new admin account. This endpoint creates a university administrator user.

> Requires an existing active administrator's bearer token in every environment;
> this is not a public signup or first-admin bootstrap endpoint.

**Headers:**
| Header | Value |
|---|---|
| `Authorization` | `Bearer <admin_access_token>` |
| `Content-Type` | `application/json` |

**Request Body:**

```json
{
  "email": "admin@university.edu",
  "password": "SecureAdminPass123",
  "name": "Admin User"
}
```

**Request Fields:**
| Field | Type | Required | Description | Validation |
|---|---|---|---|---|
| `email` | `String` | Yes | Admin email address | Valid email format |
| `password` | `String` | Yes | Account password | Min 8 chars, max 100 chars |
| `name` | `String` | Yes | Full name | 2-255 characters |

**Response:** `201 Created`

```json
{
  "message": "Admin registration successful! Please login."
}
```

**Error Responses:**

| Status | Description |
|---|---|
| `400 Bad Request` | Validation error |
| `409 Conflict` | Email already exists |

---

## 3. Get Current User Profile

**Endpoint:** `GET /auth/me`

**Description:**
Retrieve the authenticated user's profile information. This endpoint requires a valid access token.

**Headers:**
| Header | Value |
|---|---|
| `Authorization` | `Basic base64(email:password)` |

> 💡 **Note:** Currently uses HTTP Basic Auth. Will migrate to `Bearer <token>` when JWT is implemented.

**Response:** `200 OK`

The response returns the full User object. For students, this includes their student profile.

**Student Response Example:**
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "email": "student@university.edu",
  "name": "John Doe",
  "user_type": "STUDENT",
  "is_active": true,
  "created_at": "2024-01-15T10:00:00",
  "last_login": "2024-01-20T14:30:00"
}
```

**Admin Response Example:**
```json
{
  "id": "660e8400-e29b-41d4-a716-446655440000",
  "email": "admin@university.edu",
  "name": "Admin User",
  "user_type": "ADMIN",
  "is_active": true,
  "created_at": "2024-01-10T08:00:00",
  "last_login": "2024-01-20T09:00:00"
}
```

**Error Responses:**

| Status | Description |
|---|---|
| `401 Unauthorized` | Missing or invalid credentials |
| `403 Forbidden` | User account deactivated |

---

## Flutter Implementation

### 1. Models

Create Dart models to represent the API data:

```dart
// lib/models/auth_models.dart

class RegisterRequest {
  final String email;
  final String password;
  final String name;
  final String studentId;
  final String department;
  final int year;
  final String phone;

  RegisterRequest({
    required this.email,
    required this.password,
    required this.name,
    required this.studentId,
    required this.department,
    required this.year,
    required this.phone,
  });

  Map<String, dynamic> toJson() => {
    'email': email,
    'password': password,
    'name': name,
    'student_id': studentId,
    'department': department,
    'year': year,
    'phone': phone,
  };
}

class RegisterAdminRequest {
  final String email;
  final String password;
  final String name;

  RegisterAdminRequest({
    required this.email,
    required this.password,
    required this.name,
  });

  Map<String, dynamic> toJson() => {
    'email': email,
    'password': password,
    'name': name,
  };
}

class MessageResponse {
  final String message;

  MessageResponse({required this.message});

  factory MessageResponse.fromJson(Map<String, dynamic> json) {
    return MessageResponse(message: json['message']);
  }
}

class User {
  final String id;
  final String email;
  final String name;
  final String userType;
  final bool isActive;
  final DateTime createdAt;
  final DateTime? lastLogin;

  User({
    required this.id,
    required this.email,
    required this.name,
    required this.userType,
    required this.isActive,
    required this.createdAt,
    this.lastLogin,
  });

  factory User.fromJson(Map<String, dynamic> json) {
    return User(
      id: json['id'],
      email: json['email'],
      name: json['name'],
      userType: json['user_type'],
      isActive: json['is_active'],
      createdAt: DateTime.parse(json['created_at']),
      lastLogin: json['last_login'] != null 
          ? DateTime.parse(json['last_login']) 
          : null,
    );
  }

  bool get isStudent => userType == 'STUDENT';
  bool get isAdmin => userType == 'ADMIN';
}
```

### 2. Auth Service

```dart
// lib/services/auth_service.dart

import 'dart:convert';
import 'package:http/http.dart' as http;
import '../models/auth_models.dart';

class AuthService {
  static const String baseUrl = 'https://api.cams-system.com/api/v1';
  
  // Current: HTTP Basic Auth credentials
  // TODO: Migrate to JWT tokens when backend implements it
  String? _email;
  String? _password;

  // Check if user is logged in
  bool get isLoggedIn => _email != null && _password != null;

  // Set credentials (call after successful login)
  void setCredentials(String email, String password) {
    _email = email;
    _password = password;
  }

  // Clear credentials (call on logout)
  void clearCredentials() {
    _email = null;
    _password = null;
  }

  // Generate Basic Auth header
  String? get _basicAuthHeader {
    if (_email == null || _password == null) return null;
    final credentials = base64Encode(utf8.encode('$_email:$_password'));
    return 'Basic $credentials';
  }

  /// Register a new student account
  Future<MessageResponse> registerStudent(RegisterRequest request) async {
    final response = await http.post(
      Uri.parse('$baseUrl/auth/register'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode(request.toJson()),
    );

    if (response.statusCode == 201) {
      return MessageResponse.fromJson(jsonDecode(response.body));
    } else if (response.statusCode == 409) {
      throw AuthException('Email or student ID already exists');
    } else if (response.statusCode == 400) {
      final error = jsonDecode(response.body);
      throw ValidationException(error['detail']);
    } else {
      throw AuthException('Registration failed: ${response.body}');
    }
  }

  /// Register a new admin account using an existing active admin's token
  Future<MessageResponse> registerAdmin(RegisterAdminRequest request, String adminAccessToken) async {
    final response = await http.post(
      Uri.parse('$baseUrl/auth/register/admin'),
      headers: {
        'Content-Type': 'application/json',
        'Authorization': 'Bearer $adminAccessToken',
      },
      body: jsonEncode(request.toJson()),
    );

    if (response.statusCode == 201) {
      return MessageResponse.fromJson(jsonDecode(response.body));
    } else if (response.statusCode == 409) {
      throw AuthException('Email already exists');
    } else if (response.statusCode == 400) {
      final error = jsonDecode(response.body);
      throw ValidationException(error['detail']);
    } else {
      throw AuthException('Registration failed: ${response.body}');
    }
  }

  /// Get current user profile
  Future<User> getCurrentUser() async {
    if (_basicAuthHeader == null) {
      throw AuthException('Not authenticated');
    }

    final response = await http.get(
      Uri.parse('$baseUrl/auth/me'),
      headers: {
        'Content-Type': 'application/json',
        'Authorization': _basicAuthHeader!,
      },
    );

    if (response.statusCode == 200) {
      return User.fromJson(jsonDecode(response.body));
    } else if (response.statusCode == 401) {
      throw AuthException('Invalid credentials');
    } else {
      throw AuthException('Failed to get user profile');
    }
  }

  /// Validate credentials by calling /me endpoint
  /// Call this to "login" - if successful, credentials are valid
  Future<User> login(String email, String password) async {
    // Temporarily set credentials to test them
    final credentials = base64Encode(utf8.encode('$email:$password'));
    
    final response = await http.get(
      Uri.parse('$baseUrl/auth/me'),
      headers: {
        'Content-Type': 'application/json',
        'Authorization': 'Basic $credentials',
      },
    );

    if (response.statusCode == 200) {
      // Credentials valid - store them
      setCredentials(email, password);
      return User.fromJson(jsonDecode(response.body));
    } else if (response.statusCode == 401) {
      throw AuthException('Invalid email or password');
    } else {
      throw AuthException('Login failed');
    }
  }

  /// Logout - clear stored credentials
  void logout() {
    clearCredentials();
  }
}

// Custom exceptions
class AuthException implements Exception {
  final String message;
  AuthException(this.message);
  
  @override
  String toString() => message;
}

class ValidationException implements Exception {
  final dynamic errors;
  ValidationException(this.errors);
  
  @override
  String toString() => 'Validation failed: $errors';
}
```

### 3. Usage Examples

#### Registration Screen

```dart
// lib/screens/register_screen.dart

import 'package:flutter/material.dart';
import '../services/auth_service.dart';
import '../models/auth_models.dart';

class RegisterScreen extends StatefulWidget {
  @override
  _RegisterScreenState createState() => _RegisterScreenState();
}

class _RegisterScreenState extends State<RegisterScreen> {
  final _formKey = GlobalKey<FormState>();
  final _authService = AuthService();
  
  final _emailController = TextEditingController();
  final _passwordController = TextEditingController();
  final _nameController = TextEditingController();
  final _studentIdController = TextEditingController();
  final _departmentController = TextEditingController();
  final _phoneController = TextEditingController();
  int _year = 1;
  
  bool _isLoading = false;

  Future<void> _register() async {
    if (!_formKey.currentState!.validate()) return;

    setState(() => _isLoading = true);

    try {
      final request = RegisterRequest(
        email: _emailController.text.trim(),
        password: _passwordController.text,
        name: _nameController.text.trim(),
        studentId: _studentIdController.text.trim(),
        department: _departmentController.text.trim(),
        year: _year,
        phone: _phoneController.text.trim(),
      );

      final response = await _authService.registerStudent(request);
      
      // Show success message
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(response.message)),
      );
      
      // Navigate to login
      Navigator.pushReplacementNamed(context, '/login');
      
    } on ValidationException catch (e) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Validation error: ${e.message}')),
      );
    } on AuthException catch (e) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(e.message)),
      );
    } finally {
      setState(() => _isLoading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text('Register')),
      body: Padding(
        padding: EdgeInsets.all(16.0),
        child: Form(
          key: _formKey,
          child: ListView(
            children: [
              TextFormField(
                controller: _emailController,
                decoration: InputDecoration(labelText: 'Email'),
                keyboardType: TextInputType.emailAddress,
                validator: (v) => v!.isEmpty ? 'Email required' : null,
              ),
              TextFormField(
                controller: _passwordController,
                decoration: InputDecoration(labelText: 'Password'),
                obscureText: true,
                validator: (v) {
                  if (v == null || v.length < 8) {
                    return 'Password must be at least 8 characters';
                  }
                  if (!v.contains(RegExp(r'[0-9]'))) {
                    return 'Password must contain a digit';
                  }
                  if (!v.contains(RegExp(r'[a-zA-Z]'))) {
                    return 'Password must contain a letter';
                  }
                  return null;
                },
              ),
              TextFormField(
                controller: _nameController,
                decoration: InputDecoration(labelText: 'Full Name'),
                validator: (v) => v!.isEmpty ? 'Name required' : null,
              ),
              TextFormField(
                controller: _studentIdController,
                decoration: InputDecoration(labelText: 'Student ID'),
                validator: (v) => v!.length < 5 ? 'Min 5 characters' : null,
              ),
              TextFormField(
                controller: _departmentController,
                decoration: InputDecoration(labelText: 'Department'),
                validator: (v) => v!.isEmpty ? 'Department required' : null,
              ),
              TextFormField(
                controller: _phoneController,
                decoration: InputDecoration(labelText: 'Phone'),
                keyboardType: TextInputType.phone,
                validator: (v) => v!.isEmpty ? 'Phone required' : null,
              ),
              DropdownButtonFormField<int>(
                value: _year,
                decoration: InputDecoration(labelText: 'Year'),
                items: List.generate(10, (i) => i + 1)
                    .map((y) => DropdownMenuItem(value: y, child: Text('Year $y')))
                    .toList(),
                onChanged: (v) => setState(() => _year = v!),
              ),
              SizedBox(height: 24),
              ElevatedButton(
                onPressed: _isLoading ? null : _register,
                child: _isLoading 
                    ? CircularProgressIndicator() 
                    : Text('Register'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
```

#### Login Example

```dart
// Example: Login with email and password

Future<void> handleLogin(String email, String password) async {
  final authService = AuthService();
  
  try {
    final user = await authService.login(email, password);
    print('Logged in as: ${user.name}');
    
    // Save credentials securely for future requests
    await SecureStorage.saveCredentials(email, password);
    
    // Navigate based on user type
    if (user.isAdmin) {
      Navigator.pushReplacementNamed(context, '/admin/dashboard');
    } else {
      Navigator.pushReplacementNamed(context, '/student/home');
    }
  } on AuthException catch (e) {
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(e.message)),
    );
  }
}
```

#### Check Auth Status on App Startup

```dart
// Example: Restore session on app startup

Future<void> checkAuthStatus() async {
  final authService = AuthService();
  
  // Load saved credentials from secure storage
  final savedEmail = await SecureStorage.getEmail();
  final savedPassword = await SecureStorage.getPassword();
  
  if (savedEmail != null && savedPassword != null) {
    try {
      // Validate credentials are still valid
      final user = await authService.login(savedEmail, savedPassword);
      print('Session restored: ${user.name}');
      
      // Navigate based on user type
      if (user.isAdmin) {
        Navigator.pushReplacementNamed(context, '/admin/dashboard');
      } else {
        Navigator.pushReplacementNamed(context, '/student/home');
      }
    } on AuthException {
      // Credentials invalid, clear and redirect to login
      await SecureStorage.clearCredentials();
      Navigator.pushReplacementNamed(context, '/login');
    }
  } else {
    Navigator.pushReplacementNamed(context, '/login');
  }
}
```

---

## Password Validation Rules

The password must meet the following requirements:
- Minimum 8 characters
- Maximum 100 characters
- Must contain at least one digit (0-9)
- Must contain at least one letter (a-z or A-Z)

**Client-side validation example:**

```dart
bool isValidPassword(String password) {
  if (password.length < 8 || password.length > 100) return false;
  if (!password.contains(RegExp(r'[0-9]'))) return false;
  if (!password.contains(RegExp(r'[a-zA-Z]'))) return false;
  return true;
}
```

---

## User Types Enum

```dart
enum UserType {
  student('STUDENT'),
  admin('ADMIN');

  final String value;
  const UserType(this.value);

  static UserType fromString(String value) {
    return UserType.values.firstWhere(
      (e) => e.value == value.toUpperCase(),
      orElse: () => UserType.student,
    );
  }
}
```

---

## Error Handling Best Practices

1. **Always handle all possible error states:**
   - `400` - Validation errors (show field-specific messages)
   - `401` - Unauthorized (redirect to login)
   - `403` - Forbidden (show access denied)
   - `409` - Conflict (duplicate email/student_id)
   - `500` - Server error (show generic error)

2. **Store credentials securely:**
   Use `flutter_secure_storage` package for storing email/password.
   ```dart
   // Example SecureStorage helper
   class SecureStorage {
     static final _storage = FlutterSecureStorage();
     
     static Future<void> saveCredentials(String email, String password) async {
       await _storage.write(key: 'email', value: email);
       await _storage.write(key: 'password', value: password);
     }
     
     static Future<String?> getEmail() => _storage.read(key: 'email');
     static Future<String?> getPassword() => _storage.read(key: 'password');
     
     static Future<void> clearCredentials() async {
       await _storage.delete(key: 'email');
       await _storage.delete(key: 'password');
     }
   }
   ```

3. **Prepare for JWT migration:**
   When JWT is implemented, you'll need to:
   - Store access/refresh tokens instead of credentials
   - Implement token refresh logic
   - Update Authorization header to `Bearer <token>`

---

## Current Limitations & Planned Improvements

### Current: HTTP Basic Auth
- Credentials sent with every request
- No token expiration/refresh mechanism
- Login = calling `/auth/me` with credentials to validate

### Planned: JWT Authentication
The following will be implemented in a future release:
- `POST /auth/login` - Login and receive JWT tokens
- `POST /auth/refresh` - Refresh access token
- `POST /auth/logout` - Logout and invalidate tokens
- `POST /auth/forgot-password` - Request password reset
- `POST /auth/reset-password` - Reset password with token

> 📝 When JWT is implemented, this documentation will be updated with the new authentication flow.

---

## Related Documentation

- [Activities API](./activities_api_flutter.md) - Activity management endpoints
- [Attendance API](./attendance.md) - Attendance and QR code endpoints
- [Flutter Integration Guide](./FLUTTER_INTEGRATION.md) - Complete integration guide
