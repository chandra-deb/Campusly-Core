# JWT Authentication - Quick Start

## 🎯 Quick Commands

### 1. Migrate Existing Passwords
```bash
python scripts/migrate_passwords.py
```

### 2. Test JWT Authentication
```bash
# Terminal 1: Start server
uvicorn app.main:app --reload

# Terminal 2: Run tests
python scripts/test_jwt_auth.py
```

---

## 🔑 How to Use JWT Auth

### Login (Get Tokens)
```bash
curl -X POST http://localhost:8000/auth/login \
  -H "Content-Type: application/json" \
  -d '{
    "email": "user@university.edu",
    "password": "password123"
  }'
```

**Response**:
```json
{
  "access_token": "eyJhbGc...",
  "refresh_token": "eyJhbGc...",
  "token_type": "bearer"
}
```

---

### Use Access Token
```bash
curl -X GET http://localhost:8000/auth/me \
  -H "Authorization: Bearer <access_token>"
```

---

### Refresh Token (when access token expires)
```bash
curl -X POST http://localhost:8000/auth/refresh \
  -H "Content-Type: application/json" \
  -d '{
    "refresh_token": "<refresh_token>"
  }'
```

---

## 📝 Python Example

```python
import httpx

# 1. Login
login_response = httpx.post(
    "http://localhost:8000/auth/login",
    json={"email": "user@university.edu", "password": "password123"}
)
tokens = login_response.json()

# 2. Use access token
response = httpx.get(
    "http://localhost:8000/auth/me",
    headers={"Authorization": f"Bearer {tokens['access_token']}"}
)

# 3. Refresh when needed (after 15 min)
refresh_response = httpx.post(
    "http://localhost:8000/auth/refresh",
    json={"refresh_token": tokens["refresh_token"]}
)
new_tokens = refresh_response.json()
```

---

## ⏱️ Token Lifetimes

| Token | Lifetime | Use |
|-------|----------|-----|
| Access Token | 15 minutes | API requests |
| Refresh Token | 7 days | Get new access tokens |

---

## 🔒 Security Notes

1. **Never commit SECRET_KEY** - Use environment variables
2. **HTTPS in production** - JWT tokens must be transmitted over HTTPS
3. **Store tokens securely** - Memory or httpOnly cookies (not localStorage)
4. **Implement token refresh** - Don't wait for 401 errors

---

## ✅ Migration Checklist

- [ ] Run password migration script
- [ ] Test login endpoint
- [ ] Test protected endpoints
- [ ] Test token refresh
- [ ] Update client code
- [ ] Update test scripts
- [ ] Deploy to staging
- [ ] Deploy to production

---

## 🐛 Troubleshooting

**Problem**: "Invalid token" error  
**Solution**: Check Authorization header format: `Bearer <token>`

**Problem**: Token expires too fast  
**Solution**: Implement refresh logic in client

**Problem**: Users can't login  
**Solution**: Run password migration script

---

## 📚 Full Documentation

See [JWT_MIGRATION_GUIDE.md](JWT_MIGRATION_GUIDE.md) for complete documentation.
