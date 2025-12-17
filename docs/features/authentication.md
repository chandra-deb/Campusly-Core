# Authentication

## Summary

CAMS uses HTTP Basic Authentication for API access. Users authenticate with email and password on every request. The system supports two user types: ADMIN and STUDENT.

---

## Problem

- Users need secure authentication to access the system
- Different user types need different permissions
- Mobile apps need a simple authentication method
- System needs to identify users for audit trails

---

## Solution

HTTP Basic Authentication with role-based access control:
- Simple credential-based auth (email:password)
- Base64-encoded credentials in Authorization header
- Role verification via FastAPI dependencies
- User type stored in database (ADMIN or STUDENT)

---

## User Types

| Type | Description | Capabilities |
|------|-------------|--------------|
| **ADMIN** | University administrator | Create organizations, assign presidents, view analytics |
| **STUDENT** | Student user | View activities, register, scan QR, earn stamps |

**Note**: Presidents are STUDENT users with an additional OrganizationRole record.

---

## Authentication Flow

### Basic Auth Flow

```
Client                              Server
   │                                   │
   │  GET /api/auth/me                 │
   │  Authorization: Basic <base64>    │
   │ ─────────────────────────────────>│
   │                                   │
   │           ┌───────────────────────┤
   │           │ 1. Decode base64      │
   │           │ 2. Extract email:pass │
   │           │ 3. Lookup user        │
   │           │ 4. Verify password    │
   │           └───────────────────────┤
   │                                   │
   │  200 OK                           │
   │  { user data }                    │
   │ <─────────────────────────────────│
   │                                   │
```

### Encoding Credentials

```python
# Python
import base64
credentials = base64.b64encode(b"email@example.com:password123").decode()
header = f"Basic {credentials}"
# Result: "Basic ZW1haWxAZXhhbXBsZS5jb206cGFzc3dvcmQxMjM="
```

```dart
// Dart/Flutter
import 'dart:convert';
final credentials = base64Encode(utf8.encode('email@example.com:password123'));
final header = 'Basic $credentials';
```

```javascript
// JavaScript
const credentials = btoa('email@example.com:password123');
const header = `Basic ${credentials}`;
```

---

## API Endpoints

### Register Student

```http
POST /api/auth/register
Content-Type: application/json

{
  "email": "student@university.edu",
  "password": "SecurePass123",
  "name": "John Doe",
  "student_id": "2023123456",
  "department": "Computer Science",
  "year": 2,
  "phone": "+86 123 4567 8900"
}
```

**Response**: `201 Created`
```json
{
  "message": "Registration successful! Please login."
}
```

### Register Admin

```http
POST /api/auth/register/admin
Content-Type: application/json

{
  "email": "admin@university.edu",
  "password": "AdminPass123",
  "name": "Admin User"
}
```

**Response**: `201 Created`
```json
{
  "message": "Admin registration successful! Please login."
}
```

### Get Current User

```http
GET /api/auth/me
Authorization: Basic <base64(email:password)>
```

**Response**: `200 OK`
```json
{
  "id": "uuid-string",
  "email": "student@university.edu",
  "name": "John Doe",
  "user_type": "STUDENT",
  "is_active": true,
  "created_at": "2024-01-15T10:30:00Z",
  "last_login": "2024-01-20T14:22:00Z",
  "student_profile": {
    "id": 1,
    "student_id": "2023123456",
    "department": "Computer Science",
    "year": 2
  },
  "organization_roles": [
    {
      "org_id": 1,
      "org_name": "Tech Club",
      "role": "PRESIDENT"
    }
  ]
}
```

---

## Technical Implementation

### Dependencies

```python
# app/api/dependencies/auth.py

async def get_current_user(
    credentials: Annotated[HTTPBasicCredentials, Depends(security)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> User:
    """
    Authenticate user from Basic Auth credentials.
    Returns User if valid, raises 401 if invalid.
    """
    user = await auth_service.authenticate_user(
        session, 
        credentials.username,  # email
        credentials.password
    )
    if not user:
        raise HTTPException(
            status_code=401,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"}
        )
    return user
```

### Role-Based Dependencies

```python
async def require_admin(
    user: Annotated[User, Depends(get_current_user)]
) -> User:
    """Require user to be an ADMIN."""
    if user.user_type != UserType.ADMIN:
        raise HTTPException(403, "Admin access required")
    return user

async def require_student(
    user: Annotated[User, Depends(get_current_user)]
) -> User:
    """Require user to be a STUDENT."""
    if user.user_type != UserType.STUDENT:
        raise HTTPException(403, "Student access required")
    return user

async def get_student_profile(
    user: Annotated[User, Depends(require_student)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> Student:
    """Get Student record for current user."""
    student = await session.exec(
        select(Student).where(Student.user_id == user.id)
    )
    return student.one()
```

### Usage in Endpoints

```python
@router.get("/me")
async def get_profile(
    user: Annotated[User, Depends(get_current_user)]
):
    """Any authenticated user can access."""
    return user

@router.post("/organizations")
async def create_org(
    admin: Annotated[User, Depends(require_admin)]
):
    """Only admins can access."""
    ...

@router.post("/activities/{id}/register")
async def register(
    student: Annotated[Student, Depends(get_student_profile)]
):
    """Only students can access."""
    ...
```

---

## Authorization Model

### President Identification

Presidents are students with an OrganizationRole record:

```python
# Check if student is president of an organization
async def is_president(session, user_id: str, org_id: int) -> bool:
    student = await session.exec(
        select(Student).where(Student.user_id == user_id)
    )
    student = student.first()
    if not student:
        return False
    
    role = await session.exec(
        select(OrganizationRole)
        .where(OrganizationRole.student_id == student.id)
        .where(OrganizationRole.org_id == org_id)
        .where(OrganizationRole.role == "PRESIDENT")
    )
    return role.first() is not None
```

### Permission Hierarchy

```
ADMIN
├── Can manage ALL organizations
├── Can create/modify any activity
└── Can view all data

PRESIDENT (for their organization only)
├── Can create activities
├── Can manage attendance
├── Can issue stamps
└── Is also a STUDENT

STUDENT
├── Can view published activities
├── Can register for activities
└── Can scan QR codes (if registered)
```

---

## Error Responses

### 401 Unauthorized

Missing or invalid credentials:

```json
{
  "detail": "Invalid credentials"
}
```

Response Headers:
```
WWW-Authenticate: Basic
```

### 403 Forbidden

User lacks required role:

```json
{
  "detail": "Admin access required"
}
```

### 409 Conflict

Registration conflicts:

```json
{
  "detail": "Email already registered"
}
```

```json
{
  "detail": "Student ID already exists"
}
```

---

## Security Considerations

### Current Implementation (MVP)

- Passwords stored as plain text (for development only)
- HTTP Basic Auth on every request
- No token expiration

### Future Improvements

1. **Password Hashing**
   - Use bcrypt or argon2
   - Never store plain passwords

2. **JWT Tokens**
   - Issue short-lived access tokens
   - Refresh tokens for session management
   - Reduce database lookups per request

3. **Rate Limiting**
   - Prevent brute force attacks
   - Implement account lockout

4. **HTTPS**
   - Always use HTTPS in production
   - Basic Auth credentials are base64 (not encrypted)

---

## Flutter Integration

### Storing Credentials

```dart
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

class AuthService {
  final _storage = FlutterSecureStorage();
  
  Future<void> saveCredentials(String email, String password) async {
    await _storage.write(key: 'email', value: email);
    await _storage.write(key: 'password', value: password);
  }
  
  Future<String?> getAuthHeader() async {
    final email = await _storage.read(key: 'email');
    final password = await _storage.read(key: 'password');
    if (email == null || password == null) return null;
    
    final credentials = base64Encode(utf8.encode('$email:$password'));
    return 'Basic $credentials';
  }
}
```

### Making Authenticated Requests

```dart
class ApiClient {
  final AuthService _auth;
  
  Future<Response> get(String path) async {
    final header = await _auth.getAuthHeader();
    return http.get(
      Uri.parse('$baseUrl$path'),
      headers: {'Authorization': header ?? ''},
    );
  }
}
```

---

## Related Documentation

- [API Design Principles](../architecture/api-design.md)
- [Organizations](./organizations.md)
- [Auth API Reference](../api/auth.md)
