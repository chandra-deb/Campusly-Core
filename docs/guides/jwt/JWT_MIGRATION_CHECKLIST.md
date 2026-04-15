# JWT Authentication Migration - Action Checklist

**Start Date**: December 15, 2025  
**Target Completion**: TBD

---

## Phase 1: Pre-Deployment Testing ⚠️ CRITICAL

### 🔐 Password Migration
- [ ] **Backup database** before running migration
- [ ] Run `python scripts/migrate_passwords.py`
- [ ] Verify all passwords are hashed (script will confirm)
- [ ] Test login with existing user credentials
- [ ] Confirm no plaintext passwords remain in database

### 🧪 Authentication Testing
- [ ] Start development server: `uvicorn app.main:app --reload`
- [ ] Run JWT test suite: `python scripts/test_jwt_auth.py`
- [ ] Verify all 8 tests pass:
  - [ ] User registration works
  - [ ] Login returns JWT tokens
  - [ ] Protected endpoints accept JWT
  - [ ] Token refresh works
  - [ ] New access token works
  - [ ] Invalid token rejected (401)
  - [ ] Missing token rejected (401/403)
  - [ ] Invalid credentials rejected (401)

### 🔍 Manual Testing
Test each endpoint category with JWT:

#### Admin Endpoints
- [ ] `POST /auth/login` with admin credentials
- [ ] `GET /auth/me` with admin token
- [ ] `GET /admin/organizations` with admin token
- [ ] `POST /admin/organizations` with admin token
- [ ] `POST /admin/organizations/{id}/president` with admin token

#### Student Endpoints
- [ ] `POST /auth/login` with student credentials
- [ ] `GET /auth/me` with student token
- [ ] `GET /me/registrations` with student token
- [ ] `POST /activities/{id}/register` with student token

#### President Endpoints
- [ ] `POST /activities` with president token
- [ ] `POST /activities/{id}/sessions` with president token
- [ ] `PATCH /activities/{id}/publish` with president token

#### Public Endpoints (No Auth Required)
- [ ] `POST /auth/register`
- [ ] `POST /auth/register/admin`

---

## Phase 2: Update Client Code

### 📱 Flutter App (if applicable)
- [ ] Update authentication service to use JWT
- [ ] Implement token storage (secure storage)
- [ ] Implement token refresh logic
- [ ] Update all API calls to use Bearer tokens
- [ ] Test complete user flow
- [ ] Handle token expiration gracefully

### 🧪 Test Scripts
Update scripts that use HTTP Basic Auth:

- [ ] `scripts/register_all_students_api.py`
  - Replace `httpx.BasicAuth()` with JWT tokens
  - Use `jwt_helper.JWTAuth` class
  
- [ ] `scripts/create_random_activity.py`
  - Replace `httpx.BasicAuth()` with JWT tokens
  - Use `jwt_helper.JWTAuth` class
  
- [ ] `scripts/generate_api_docs.py`
  - Update security scheme from "basicAuth" to "bearerAuth"
  - Update authentication descriptions

### 🔧 Other Clients
- [ ] Update any other scripts/tools that access the API
- [ ] Update Postman/Insomnia collections
- [ ] Update curl command examples in documentation

---

## Phase 3: Configuration & Security

### ⚙️ Environment Configuration
- [ ] Review `.env` file settings
- [ ] Generate new `SECRET_KEY` for production:
  ```bash
  python -c "import secrets; print(secrets.token_urlsafe(32))"
  ```
- [ ] Update `SECRET_KEY` in production environment
- [ ] **NEVER commit SECRET_KEY to git**
- [ ] Verify token expiration times are appropriate:
  - `ACCESS_TOKEN_EXPIRE_MINUTES=15`
  - `REFRESH_TOKEN_EXPIRE_DAYS=7`

### 🔒 Security Checklist
- [ ] All passwords are hashed with bcrypt
- [ ] JWT secret key is secure and unique
- [ ] HTTPS enabled in production (required for JWT)
- [ ] Token expiration times are reasonable
- [ ] Invalid tokens are rejected properly
- [ ] Inactive users cannot authenticate

---

## Phase 4: Documentation

### 📚 Update Documentation
- [ ] Update README.md with JWT authentication info
- [ ] Update API documentation (if separate)
- [ ] Update setup guide for new developers
- [ ] Document token refresh pattern
- [ ] Add troubleshooting section

### 📝 Code Comments
- [ ] Security functions are well-commented
- [ ] Auth service functions have docstrings
- [ ] Endpoint descriptions mention JWT requirement
- [ ] Complex logic has explanatory comments

---

## Phase 5: Staging Deployment

### 🚀 Deploy to Staging
- [ ] Deploy code to staging environment
- [ ] Run password migration on staging database
- [ ] Run full test suite on staging
- [ ] Test with staging clients
- [ ] Monitor staging logs for errors
- [ ] Performance testing with JWT

### 🐛 Staging Testing
- [ ] Load testing with concurrent users
- [ ] Token expiration behavior
- [ ] Token refresh under load
- [ ] Error handling and logging
- [ ] Mobile app testing (if applicable)

---

## Phase 6: Production Deployment

### 📋 Pre-Deployment
- [ ] **Backup production database**
- [ ] Schedule maintenance window (if needed)
- [ ] Notify users of potential downtime
- [ ] Prepare rollback plan
- [ ] Review all checklist items above

### 🚀 Production Migration
- [ ] Deploy new code to production
- [ ] Run password migration: `python scripts/migrate_passwords.py`
- [ ] Verify migration completed successfully
- [ ] Test authentication with sample accounts
- [ ] Monitor error logs closely
- [ ] Test critical user flows

### 📊 Post-Deployment Monitoring
- [ ] Monitor authentication endpoint metrics
- [ ] Check error rates (401, 403 errors)
- [ ] Monitor token refresh patterns
- [ ] Verify no authentication failures
- [ ] Collect user feedback
- [ ] Monitor performance metrics

---

## Phase 7: Post-Deployment

### ✅ Validation
- [ ] All users can login successfully
- [ ] No authentication-related errors in logs
- [ ] Token refresh working smoothly
- [ ] Mobile apps functioning correctly
- [ ] Test scripts working with JWT
- [ ] No security issues reported

### 🧹 Cleanup
- [ ] Remove old HTTP Basic Auth code (optional)
- [ ] Archive migration scripts for reference
- [ ] Update internal documentation
- [ ] Create incident report if issues occurred
- [ ] Document lessons learned

---

## Common Issues & Solutions

### Issue: Users can't login after migration
**Check**:
- [ ] Password migration ran successfully
- [ ] Database has hashed passwords
- [ ] SECRET_KEY is set in environment
- [ ] Login endpoint returns tokens

**Solution**: Re-run password migration script

---

### Issue: "Invalid token" errors
**Check**:
- [ ] Token format is `Bearer <token>`
- [ ] Access token is used (not refresh token)
- [ ] Token hasn't expired (15 min)
- [ ] SECRET_KEY matches between environments

**Solution**: Check Authorization header format, implement token refresh

---

### Issue: Token expires too quickly
**Check**:
- [ ] ACCESS_TOKEN_EXPIRE_MINUTES setting
- [ ] Token refresh implemented in client
- [ ] Refresh token valid (7 days)

**Solution**: Implement automatic token refresh in client

---

## Emergency Rollback Plan

If critical issues occur in production:

1. **Immediate Actions**:
   - [ ] Revert to previous code version
   - [ ] Restore database backup (if needed)
   - [ ] Verify authentication working
   - [ ] Notify users of resolution

2. **Investigation**:
   - [ ] Review error logs
   - [ ] Identify root cause
   - [ ] Fix issues in staging
   - [ ] Re-test thoroughly

3. **Re-deployment**:
   - [ ] Fix issues
   - [ ] Test in staging again
   - [ ] Plan new deployment
   - [ ] Execute with monitoring

---

## Success Criteria

Migration is successful when:

✅ All users can login with JWT tokens  
✅ All protected endpoints work with JWT  
✅ Token refresh works smoothly  
✅ No authentication errors in logs  
✅ Client applications functioning correctly  
✅ Performance is acceptable  
✅ Security best practices followed  

---

## Resources

- **Migration Guide**: [docs/JWT_MIGRATION_GUIDE.md](JWT_MIGRATION_GUIDE.md)
- **Quick Start**: [docs/JWT_QUICKSTART.md](JWT_QUICKSTART.md)
- **Implementation Summary**: [docs/JWT_IMPLEMENTATION_SUMMARY.md](JWT_IMPLEMENTATION_SUMMARY.md)
- **Test Script**: [scripts/test_jwt_auth.py](../../../scripts/test_jwt_auth.py)
- **Migration Script**: [scripts/migrate_passwords.py](../../../scripts/migrate_passwords.py)
- **JWT Helper**: [scripts/jwt_helper.py](../../../scripts/jwt_helper.py)

---

## Sign-off

| Phase | Completed By | Date | Notes |
|-------|--------------|------|-------|
| Pre-Deployment Testing | | | |
| Client Code Updates | | | |
| Configuration & Security | | | |
| Documentation | | | |
| Staging Deployment | | | |
| Production Deployment | | | |
| Post-Deployment | | | |

---

**Current Status**: 🟡 Ready for Testing  
**Next Action**: Run password migration script  

---

*This checklist should be reviewed and updated throughout the migration process.*
