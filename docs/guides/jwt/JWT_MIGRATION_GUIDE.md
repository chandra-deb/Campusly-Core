# JWT Authentication Migration Guide

## 🎯 Overview

Successfully migrated from HTTP Basic Authentication to JWT (JSON Web Token) authentication.

**Date**: December 15, 2025  
**Migration Type**: HTTP Basic Auth → JWT Bearer Tokens

---

## 📋 What Changed

### 1. **Authentication Method**
- **Before**: HTTP Basic Auth (username:password in every request)
- **After**: JWT Bearer Tokens (stateless token-based auth)

### 2. **Request Headers**
- **Before**: `Authorization: Basic base64(email:password)`
- **After**: `Authorization: Bearer <jwt_access_token>`

### 3. **Password Storage**
- **Before**: Plaintext passwords ⚠️ (TODO placeholders)
- **After**: Bcrypt hashed passwords ✅

### 4. **Token Lifecycle**
- **Access Token**: 15 minutes expiry (for API calls)
- **Refresh Token**: 7 days expiry (to get new access tokens)

---

## 🔧 Implementation Details

### Files Modified

1. **[app/core/security.py](../../../app/core/security.py)**
   - ✅ Enabled bcrypt password hashing
   - ✅ Added JWT token creation functions
   - ✅ Added JWT token verification functions

2. **[app/api/dependencies/auth.py](../../../app/api/dependencies/auth.py)**
   - ✅ Replaced `HTTPBasic` with `HTTPBearer`
   - ✅ Updated `get_current_user()` to decode JWT tokens
   - ✅ Added token validation and user verification

3. **[app/services/auth_service.py](../../../app/services/auth_service.py)**
   - ✅ Added `authenticate_and_create_tokens()` function
   - ✅ Added `refresh_user_tokens()` function
   - ✅ Added last_login timestamp update

4. **[app/api/endpoints/auth.py](../../../app/api/endpoints/auth.py)**
   - ✅ Implemented `POST /auth/login` endpoint
   - ✅ Implemented `POST /auth/refresh` endpoint

### New Scripts

1. **[scripts/migrate_passwords.py](../../../scripts/migrate_passwords.py)**
   - Migrates existing plaintext passwords to bcrypt hashes
   - Safe with rollback on error
   - Validates each hash after creation

2. **[scripts/test_jwt_auth.py](../../../scripts/test_jwt_auth.py)**
   - Comprehensive JWT authentication test suite
   - Tests all authentication flows

---

## 🚀 Migration Steps

### Step 1: Migrate Existing Passwords ⚠️ **CRITICAL**

```bash
# This must be done BEFORE deploying JWT auth
python scripts/migrate_passwords.py
```

**What it does**:
- Fetches all users from database
- Identifies plaintext passwords
- Hashes them using bcrypt
- Updates database
- Verifies all passwords are hashed

**Safety**:
- Confirms before migrating
- Rolls back on any error
- Validates each hash

---

### Step 2: Test JWT Authentication

```bash
# Start the server (if not running)
uvicorn app.main:app --reload

# In another terminal, run tests
python scripts/test_jwt_auth.py
```

**Tests**:
1. ✅ User registration
2. ✅ Login with JWT tokens
3. ✅ Access protected endpoints
4. ✅ Token refresh
5. ✅ Invalid token rejection
6. ✅ Missing token handling
7. ✅ Invalid credentials handling

---

### Step 3: Update Client Code

All API clients must be updated to use JWT tokens.

#### **Before (HTTP Basic Auth)**:
```python
import httpx

response = httpx.get(
    "http://localhost:8000/auth/me",
    auth=("user@example.com", "password123")
)
```

#### **After (JWT Bearer Token)**:
```python
import httpx

# 1. Login to get tokens
login_response = httpx.post(
    "http://localhost:8000/auth/login",
    json={"email": "user@example.com", "password": "password123"}
)
tokens = login_response.json()
access_token = tokens["access_token"]
refresh_token = tokens["refresh_token"]

# 2. Use access token for API calls
response = httpx.get(
    "http://localhost:8000/auth/me",
    headers={"Authorization": f"Bearer {access_token}"}
)

# 3. Refresh when access token expires (after 15 min)
refresh_response = httpx.post(
    "http://localhost:8000/auth/refresh",
    json={"refresh_token": refresh_token}
)
new_tokens = refresh_response.json()
access_token = new_tokens["access_token"]
```

---

## 📚 API Endpoints

### **POST /auth/register**
Register a new student account.

**Request Body**:
```json
{
  "email": "student@university.edu",
  "password": "SecurePass123",
  "name": "John Doe",
  "student_id": "2021001234",
  "department": "Computer Science",
  "year": 3,
  "phone": "1234567890"
}
```

**Response**: `201 Created`
```json
{
  "message": "Registration successful! Please login."
}
```

---

### **POST /auth/login** ⭐ **NEW**
Login and receive JWT tokens.

**Request Body**:
```json
{
  "email": "student@university.edu",
  "password": "SecurePass123"
}
```

**Response**: `200 OK`
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "token_type": "bearer"
}
```

**Token Usage**:
```
Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...
```

---

### **POST /auth/refresh** ⭐ **NEW**
Refresh access token using refresh token.

**Request Body**:
```json
{
  "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
}
```

**Response**: `200 OK`
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "token_type": "bearer"
}
```

---

### **GET /auth/me**
Get current user profile (protected endpoint).

**Headers**:
```
Authorization: Bearer <access_token>
```

**Response**: `200 OK`
```json
{
  "user": {
    "id": "uuid",
    "email": "student@university.edu",
    "name": "John Doe",
    "user_type": "STUDENT",
    "is_active": true
  },
  "student_profile": {
    "id": 1,
    "student_id": "2021001234",
    "department": "Computer Science",
    "year": 3
  },
  "organization_roles": []
}
```

---

## 🔒 Security Improvements

### 1. **Password Hashing**
- **Algorithm**: bcrypt
- **Work Factor**: Auto (managed by passlib)
- **Salt**: Automatically generated per password

### 2. **JWT Security**
- **Algorithm**: HS256 (HMAC with SHA-256)
- **Secret Key**: Configurable via environment variable
- **Token Type**: Embedded in payload for validation
- **Expiration**: Enforced for both access and refresh tokens

### 3. **Token Validation**
- Signature verification
- Expiration checking
- Token type verification
- User existence verification
- Account status verification

---

## ⚙️ Configuration

Update [.env](../../../.env) file:

```env
# JWT Configuration
SECRET_KEY=your-very-secure-secret-key-change-this-in-production
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=15
REFRESH_TOKEN_EXPIRE_DAYS=7
```

⚠️ **IMPORTANT**: Change `SECRET_KEY` in production!

Generate a secure secret key:
```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

---

## 🧪 Testing Checklist

- [ ] Password migration completed successfully
- [ ] All existing users can login with JWT
- [ ] Access token works on protected endpoints
- [ ] Refresh token generates new access token
- [ ] Invalid token is rejected (401)
- [ ] Missing token is rejected (401/403)
- [ ] Expired token is rejected (401)
- [ ] Invalid credentials are rejected (401)
- [ ] Inactive users cannot authenticate
- [ ] Admin endpoints work with JWT
- [ ] Student endpoints work with JWT
- [ ] President endpoints work with JWT

---

## 🐛 Common Issues & Solutions

### Issue 1: "Invalid token" error after login
**Solution**: Make sure you're using the access_token from login response, not refresh_token.

### Issue 2: Token expires too quickly
**Solution**: Implement token refresh logic in your client. Refresh tokens before access token expires.

### Issue 3: Users can't login after migration
**Solution**: Check that password migration script ran successfully. Verify passwords are hashed in database.

### Issue 4: "User not found" error with valid token
**Solution**: Token contains user ID that doesn't exist. This shouldn't happen unless database was modified.

---

## 📊 Token Expiration Strategy

### Access Token (15 minutes)
- Used for all API requests
- Short-lived for security
- Should be stored in memory (not localStorage)

### Refresh Token (7 days)
- Used only to get new access tokens
- Long-lived for convenience
- Can be stored in httpOnly cookie or secure storage

### Recommended Client Flow:
1. Login → Get both tokens
2. Use access token for requests
3. When access token expires (15 min):
   - Call `/auth/refresh` with refresh token
   - Get new access token
   - Continue using new access token
4. When refresh token expires (7 days):
   - User must login again

---

## 🚀 Next Steps

1. ✅ **Password migration completed**
2. ✅ **JWT authentication implemented**
3. ⏳ **Update test scripts** (scripts/*.py)
4. ⏳ **Update Flutter app** (if applicable)
5. ⏳ **Test all endpoints thoroughly**
6. ⏳ **Deploy to staging environment**
7. ⏳ **Monitor for issues**
8. ⏳ **Deploy to production**

---

## 📝 Notes for Junior Developers

### What is JWT?
JWT (JSON Web Token) is a standard for securely transmitting information between parties as a JSON object. Unlike sessions, JWTs are **stateless** - the server doesn't store them.

### JWT Structure
A JWT has three parts separated by dots:
```
header.payload.signature
```

Example:
```
eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyLWlkIiwiZXhwIjoxNjcwMDAwMDAwfQ.signature
```

### Why JWT over Basic Auth?
1. **Stateless**: Server doesn't store sessions
2. **Scalable**: Works across multiple servers
3. **Secure**: Credentials not sent in every request
4. **Efficient**: Smaller overhead than sessions
5. **Standard**: Widely supported

### Access vs Refresh Tokens
- **Access Token**: Short-lived, used for API calls
- **Refresh Token**: Long-lived, used to get new access tokens

This pattern balances security (short access token) with convenience (don't login every 15 minutes).

---

## 🔗 Resources

- [JWT.io](https://jwt.io/) - JWT debugger and documentation
- [FastAPI Security](https://fastapi.tiangolo.com/tutorial/security/) - FastAPI security docs
- [Python-JOSE](https://python-jose.readthedocs.io/) - JWT library documentation
- [Passlib](https://passlib.readthedocs.io/) - Password hashing library

---

**Migration completed by**: GitHub Copilot  
**Date**: December 15, 2025  
**Status**: ✅ Ready for testing
