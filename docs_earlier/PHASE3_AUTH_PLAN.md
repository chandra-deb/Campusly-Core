# Phase 3: Authentication System - Implementation Plan

## 🎯 Goal
Build a complete JWT-based authentication system with role-based access control (RBAC) for the CAMS application.

---

## 📋 Plan Overview

### **What We'll Build:**

1. **Authentication Endpoints** (`/auth`)
   - `POST /auth/register` - Create new student account
   - `POST /auth/login` - Login with email/password
   - `POST /auth/refresh` - Refresh access token
   - `GET /auth/me` - Get current user info

2. **JWT Token System**
   - Access tokens (short-lived: 15 minutes)
   - Refresh tokens (long-lived: 7 days)
   - Token payload with user info

3. **Password Security**
   - Bcrypt hashing (already configured)
   - Secure password validation

4. **Role-Based Access Control (RBAC)**
   - Dependency injection for authentication
   - Role checking (ADMIN, STUDENT)
   - Organization role checking (PRESIDENT, VP, MEMBER)

5. **Schemas (Pydantic Models)**
   - Request schemas (LoginRequest, RegisterRequest)
   - Response schemas (TokenResponse, UserResponse)
   - Separation from database models

---

## 🗂️ File Structure

```
app/
├── schemas/                    # 🆕 Pydantic models (API layer)
│   ├── __init__.py
│   ├── auth.py                # Auth request/response schemas
│   └── user.py                # User-related schemas
│
├── api/                        # 🆕 API endpoints
│   ├── __init__.py
│   ├── deps.py                # 🆕 Authentication dependencies
│   └── routes/
│       ├── __init__.py
│       └── auth.py            # 🆕 Authentication endpoints
│
├── services/                   # 🆕 Business logic layer
│   ├── __init__.py
│   ├── auth_service.py        # 🆕 Authentication logic
│   └── user_service.py        # 🆕 User management logic
│
├── core/
│   ├── config.py              # ✅ Already exists
│   ├── database.py            # ✅ Already exists
│   └── security.py            # ✅ Already exists (JWT/password utils)
│
└── models/                     # ✅ Already complete
```

---

## 🔐 Authentication Flow

### **1. Registration Flow:**

```
1. Student submits: email, password, name, student_id, department, year
2. System validates:
   - Email not already registered
   - Student ID unique
   - Password meets requirements
3. System creates:
   - User record (with hashed password)
   - Student profile (linked to user)
4. Returns: Success message (no auto-login)
```

### **2. Login Flow:**

```
1. User submits: email, password
2. System validates:
   - User exists
   - Password matches (bcrypt verify)
   - Account is active
3. System generates:
   - Access token (JWT, 15 min expiry)
   - Refresh token (JWT, 7 days expiry)
4. Returns: Both tokens + user info
```

### **3. Token Refresh Flow:**

```
1. Client submits: Refresh token
2. System validates:
   - Token signature valid
   - Token not expired
   - User still exists & active
3. System generates:
   - New access token (15 min)
   - Same refresh token (or new one)
4. Returns: New access token
```

### **4. Protected Endpoint Flow:**

```
1. Client sends: Authorization: Bearer <access_token>
2. Dependency extracts & validates token
3. Returns: Current user object
4. Endpoint uses user info for authorization
```

---

## 📊 JWT Token Payload

### **Access Token:**
```json
{
  "sub": "user_id_here",           // Subject (user ID)
  "email": "student@university.edu",
  "user_type": "STUDENT",
  "exp": 1234567890,               // Expiration timestamp
  "iat": 1234567000,               // Issued at timestamp
  "type": "access"
}
```

### **Refresh Token:**
```json
{
  "sub": "user_id_here",
  "type": "refresh",
  "exp": 1234567890,
  "iat": 1234567000
}
```

---

## 🛡️ Security Best Practices

### **What We're Implementing:**

1. ✅ **Password Hashing** - Bcrypt with salt
2. ✅ **JWT Signing** - HS256 algorithm with secret key
3. ✅ **Token Expiration** - Short access, longer refresh
4. ✅ **Type Safety** - Pydantic validation for all inputs
5. ✅ **SQL Injection Prevention** - SQLModel parameterized queries
6. ✅ **Role Verification** - RBAC with dependencies

### **What We're NOT Doing (for now):**

- ❌ Password reset via email (Phase 4+)
- ❌ 2FA/MFA (future enhancement)
- ❌ OAuth (Google/Microsoft login)
- ❌ Rate limiting (future enhancement)
- ❌ IP tracking/blacklisting
- ❌ Token blacklisting (logout)

---

## 📝 Implementation Steps

### **Step 1: Create Schemas** (5 min)
- `schemas/auth.py` - Login, Register, Token responses
- `schemas/user.py` - User info response

### **Step 2: Create Auth Service** (10 min)
- `services/auth_service.py` - Business logic
  - `register_user()` - Create user + student profile
  - `authenticate_user()` - Verify credentials
  - `create_tokens()` - Generate JWT tokens
  - `verify_token()` - Validate & decode tokens

### **Step 3: Create Dependencies** (5 min)
- `api/deps.py` - Dependency injection
  - `get_current_user()` - Extract user from token
  - `require_admin()` - Admin-only endpoints
  - `require_student()` - Student-only endpoints

### **Step 4: Create Auth Endpoints** (10 min)
- `api/routes/auth.py` - REST endpoints
  - `POST /auth/register`
  - `POST /auth/login`
  - `POST /auth/refresh`
  - `GET /auth/me`

### **Step 5: Wire Up to FastAPI** (5 min)
- Update `app/main.py` to include auth router

### **Step 6: Test Authentication** (10 min)
- Manual testing with curl/httpie/Postman
- Verify registration
- Verify login
- Verify protected endpoints

### **Step 7: Create Admin User** (5 min)
- Script to create initial admin account
- Or endpoint for first-time setup

---

## 🧪 Testing Plan

### **Test Cases:**

1. **Registration:**
   - ✅ Valid registration succeeds
   - ❌ Duplicate email fails
   - ❌ Duplicate student_id fails
   - ❌ Invalid email format fails
   - ❌ Weak password fails

2. **Login:**
   - ✅ Valid credentials succeed
   - ❌ Wrong password fails
   - ❌ Non-existent email fails
   - ❌ Inactive account fails

3. **Token Validation:**
   - ✅ Valid token accepted
   - ❌ Expired token rejected
   - ❌ Invalid signature rejected
   - ❌ Malformed token rejected

4. **Protected Endpoints:**
   - ✅ With valid token → access granted
   - ❌ Without token → 401 Unauthorized
   - ❌ With invalid token → 401 Unauthorized

5. **Role Authorization:**
   - ✅ Admin accessing admin endpoint → success
   - ❌ Student accessing admin endpoint → 403 Forbidden

---

## 📐 Database Impact

**No schema changes needed!** ✅

Our existing `User` and `Student` models already have everything:
- `users.email` (unique)
- `users.password_hash`
- `users.user_type` (ADMIN/STUDENT)
- `users.is_active`
- `students.student_id` (unique)

---

## 🎓 What You'll Learn

### **Backend Concepts:**
1. **JWT Authentication** - How tokens work, why they're secure
2. **Dependency Injection** - FastAPI's powerful DI system
3. **Separation of Concerns** - Schemas vs Models vs Services
4. **RBAC** - Role-based access control patterns
5. **Security Best Practices** - Password hashing, token expiry

### **FastAPI Features:**
1. `Depends()` - Dependency injection
2. `HTTPBearer` - Authorization header handling
3. `HTTPException` - Error responses
4. `status` - HTTP status codes
5. Request/Response models

---

## 🚀 Ready to Start?

**Estimated Time:** 45-60 minutes

**Order of Implementation:**
1. Schemas (foundation)
2. Auth Service (business logic)
3. Dependencies (middleware)
4. Endpoints (API layer)
5. Testing (verification)

---

**Let's begin! 🔐**
