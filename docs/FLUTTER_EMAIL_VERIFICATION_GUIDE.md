# Flutter Integration Guide: Email Verification & Password Reset

> **Base URL:** `https://your-api.com/api`  
> **Content-Type:** `application/json` for all requests

---

## Overview

The system uses **6-digit verification codes** sent via email (not clickable links).  
This is designed for mobile-first UX — users stay in the app and enter the code directly.

### Flow Summary

```
REGISTRATION:
  Register → Email with code → Enter code in app → Verified → Can login

PASSWORD RESET:
  Forgot password → Email with code → Enter code + new password → Done
```

---

## 1. Student Registration (Updated)

After registration, the user **cannot log in** until they verify their email.

### `POST /auth/register`

**Request:**
```json
{
  "email": "student@university.edu",
  "password": "MyPass123",
  "name": "Zhang Wei",
  "student_id": "2024001",
  "department": "CS",
  "year": 2,
  "phone": "13800138000"
}
```

**Response (201):**
```json
{
  "message": "Registration successful! Please check your email for your verification code."
}
```

**What happens on the backend:**
1. User created with `email_verified = false`
2. 6-digit code generated and stored in Redis (24hr TTL)
3. Email sent with the code

**Flutter action after success:**
→ Navigate to **Verify Email Screen** (pass the email as a parameter)

---

## 2. Verify Email

User enters the 6-digit code they received via email.

### `POST /auth/verify-email`

**Request:**
```json
{
  "email": "student@university.edu",
  "code": "482917"
}
```

**Response (200):**
```json
{
  "message": "Email verified successfully! You can now log in."
}
```

**Error responses:**

| Status | Message | Flutter Action |
|--------|---------|---------------|
| 401 | `"Verification code has expired. Please request a new one."` | Show "Resend Code" button |
| 401 | `"Invalid verification code"` | Show error, let user retry |
| 404 | `"No account found with this email"` | Navigate to registration |
| 400 | `"Email is already verified. You can log in."` | Navigate to login |

**Flutter action after success:**
→ Navigate to **Login Screen** with a success snackbar

---

## 3. Resend Verification Code

If the code expired or the email wasn't received.

### `POST /auth/resend-verification`

**Request:**
```json
{
  "email": "student@university.edu"
}
```

**Response (200) — always the same for security:**
```json
{
  "message": "If this email is registered and not yet verified, a new verification code has been sent."
}
```

**Flutter notes:**
- Always show success message (prevents email enumeration)
- Add a cooldown timer (e.g., 60 seconds) to prevent spam
- The old code is automatically replaced when a new one is sent

---

## 4. Login (Updated Behavior)

### `POST /auth/login`

**Request:**
```json
{
  "email": "student@university.edu",
  "password": "MyPass123"
}
```

**Success Response (200):**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "refresh_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer"
}
```

**New error case — unverified email:**

| Status | Message | Flutter Action |
|--------|---------|---------------|
| 401 | `"Email not verified. Please check your inbox and verify your email before logging in."` | Navigate to Verify Email Screen |

**Flutter tip:** Check the error message for "not verified" to distinguish from wrong password:
```dart
if (error.message.contains('not verified')) {
  // Navigate to verify email screen with the email pre-filled
  navigator.push(VerifyEmailScreen(email: loginEmail));
} else {
  // Show "Wrong email or password" error
  showError(error.message);
}
```

---

## 5. Forgot Password (Request Reset Code)

User requests a password reset code. 

### `POST /auth/forgot-password`

**Request:**
```json
{
  "email": "student@university.edu"
}
```

**Response (200) — always the same for security:**
```json
{
  "message": "If this email is registered, a password reset code has been sent."
}
```

**Flutter action after success:**
→ Navigate to **Reset Password Screen** (pass the email)

**Notes:**
- Response is always 200, even if email doesn't exist (security)
- Code is valid for 1 hour
- Only works if the user's email is already verified

---

## 6. Reset Password (With Code)

User enters the code from email + their new password.

### `POST /auth/reset-password`

**Request:**
```json
{
  "email": "student@university.edu",
  "code": "371024",
  "new_password": "NewSecure456"
}
```

**Response (200):**
```json
{
  "message": "Password reset successfully! You can now log in with your new password."
}
```

**Error responses:**

| Status | Message | Flutter Action |
|--------|---------|---------------|
| 401 | `"Reset code has expired. Please request a new one."` | Navigate back to Forgot Password |
| 401 | `"Invalid reset code"` | Show error, let user retry |
| 404 | `"No account found with this email"` | Show error |
| 422 | Validation error (weak password) | Show specific validation message |

**Password requirements:**
- Minimum 8 characters
- Maximum 72 characters (bytes)
- Must contain at least 1 digit
- Must contain at least 1 letter

**Flutter action after success:**
→ Navigate to **Login Screen** with success snackbar

---

## Flutter Screen Flow

```
┌─────────────┐
│   Welcome    │
│   Screen     │
└──────┬───┬──┘
       │   │
       │   └──────────────────────┐
       ▼                          ▼
┌─────────────┐           ┌─────────────┐
│   Register   │           │    Login     │
│   Screen     │           │    Screen    │
└──────┬──────┘           └──┬───────┬──┘
       │                     │       │
       ▼                     │       ▼
┌─────────────┐              │  ┌──────────────┐
│ Verify Email │◄─────────────┘  │   Forgot     │
│   Screen     │  (if unverified)│  Password    │
│              │                 └──────┬───────┘
│ [6-digit     │                        │
│  code input] │                        ▼
│              │                 ┌──────────────┐
│ [Resend Code]│                 │    Reset     │
└──────┬──────┘                 │  Password    │
       │                        │              │
       │                        │ [6-digit code]│
       ▼                        │ [new password]│
┌─────────────┐                 └──────┬───────┘
│    Login     │                        │
│   Screen     │◄───────────────────────┘
└─────────────┘
```

---

## Recommended Flutter Widget: Code Input

For the 6-digit code input, use a PIN code style widget:

```dart
// Using pin_code_fields package (recommended)
// pubspec.yaml: pin_code_fields: ^8.0.1

PinCodeTextField(
  appContext: context,
  length: 6,
  keyboardType: TextInputType.number,
  animationType: AnimationType.fade,
  pinTheme: PinTheme(
    shape: PinCodeFieldShape.box,
    borderRadius: BorderRadius.circular(8),
    fieldHeight: 50,
    fieldWidth: 40,
    activeFillColor: Colors.white,
  ),
  onCompleted: (code) {
    // Auto-submit when all 6 digits entered
    _verifyEmail(code);
  },
  onChanged: (value) {},
)
```

---

## Dart Service Example

```dart
class AuthService {
  final Dio _dio;

  AuthService(this._dio);

  /// Register and navigate to verification screen
  Future<void> register(RegisterRequest request) async {
    await _dio.post('/auth/register', data: request.toJson());
    // On success → navigate to VerifyEmailScreen(email: request.email)
  }

  /// Verify email with 6-digit code
  Future<void> verifyEmail(String email, String code) async {
    await _dio.post('/auth/verify-email', data: {
      'email': email,
      'code': code,
    });
    // On success → navigate to LoginScreen
  }

  /// Resend verification code
  Future<void> resendVerification(String email) async {
    await _dio.post('/auth/resend-verification', data: {
      'email': email,
    });
  }

  /// Request password reset code
  Future<void> forgotPassword(String email) async {
    await _dio.post('/auth/forgot-password', data: {
      'email': email,
    });
    // On success → navigate to ResetPasswordScreen(email: email)
  }

  /// Reset password with code
  Future<void> resetPassword(String email, String code, String newPassword) async {
    await _dio.post('/auth/reset-password', data: {
      'email': email,
      'code': code,
      'new_password': newPassword,
    });
    // On success → navigate to LoginScreen
  }
}
```

---

## Timing & Limits

| Setting | Value | Notes |
|---------|-------|-------|
| Verification code TTL | 24 hours | Stored in Redis |
| Reset code TTL | 1 hour | More sensitive, shorter window |
| Code format | 6 digits (000000–999999) | Numeric only |
| Code usage | One-time | Deleted from Redis after successful use |
| Resend behavior | Overwrites old code | Old code becomes invalid |

---

## Error Handling Pattern

All error responses follow the same structure:

```json
{
  "detail": "Error message string here"
}
```

For validation errors (422):
```json
{
  "detail": [
    {
      "loc": ["body", "new_password"],
      "msg": "Password must contain at least one digit",
      "type": "value_error"
    }
  ]
}
```
