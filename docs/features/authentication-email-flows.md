# Authentication Email Flows

## Summary
This feature adds two email-driven identity flows:
- email verification for newly registered students
- password reset for existing users

Both flows use 6-digit codes sent by email and stored temporarily in Redis.

## Problem
The system previously allowed registration and login without proof that the user controlled the email address.

It also had no recovery path for forgotten passwords.

That created two problems:
- fake or mistyped emails could create unusable accounts
- users who forgot their password could not recover access

## Solution
The backend now supports two code-based flows.

### Email Verification
- student registers
- backend creates account with `email_verified = false`
- backend sends a 6-digit verification code by email
- student enters the code in the app
- backend verifies the code and marks the email as verified
- stale unverified accounts can be replaced cleanly during re-registration

### Password Reset
- user requests password reset
- backend sends a 6-digit reset code by email
- user enters email, code, and new password in the app
- backend verifies the code and updates the password hash

## User Flow

### Student Registration Verification
1. Student submits registration form
2. Backend creates `User` and `Student`
3. Backend stores a verification code in Redis with 24-hour TTL
4. Backend sends the code by email
5. Student opens the verification screen in the app
6. Student enters email and 6-digit code
7. Backend marks the account as verified
8. Student can log in

### Resend Verification
1. Student requests a new verification code
2. Backend generates a new code
3. Backend overwrites the previous Redis value
4. Backend sends the new code by email
5. Only the latest code remains valid

### Password Reset
1. User opens forgot-password flow
2. User enters email address
3. Backend sends a generic success response
4. If the account is eligible, backend stores a reset code in Redis with 1-hour TTL
5. User receives the code by email
6. User enters email, code, and new password in the app
7. Backend validates code and password hash fragment
8. Backend updates password and deletes the Redis key

## Technical Details

### Temporary Storage
Redis stores the short-lived codes.

Key patterns:
- `cams:verify_email:{user_id}`
- `cams:reset_pwd:{user_id}`

### Expiry Rules
- verification code TTL: 24 hours
- reset code TTL: 1 hour

### One-Time Use
Successful verification or password reset deletes the Redis key.

### Re-registration Behavior
If a user starts registration but never verifies the email:
- the stale unverified `User` and `Student` records can be removed during a later registration attempt
- the same email or student ID can then be used again cleanly

This avoids trapping users behind expired codes or abandoned onboarding attempts.

### Enumeration Protection
These endpoints always return generic success responses:
- `POST /auth/resend-verification`
- `POST /auth/forgot-password`

This prevents attackers from learning whether an email exists in the system.

### Password Reset Defense-in-Depth
Password reset values store:
- the 6-digit reset code
- a fragment of the current password hash

If the password changes before the code is used, the hash fragment no longer matches and the code becomes invalid.

### Admin Accounts
Admin registration bypasses email verification and creates verified admin users directly.
This keeps setup and administrative bootstrapping simple.

### Email Delivery
- auth flows call a shared `email_service`
- provider selection is controlled by `EMAIL_PROVIDER` (with optional Resend -> SMTP daily-quota fallback when SMTP credentials are configured)
- transactional emails use the shared Campusly branded HTML layout: gradient `#E63946 → #FF8C42`, app logo from `EMAIL_LOGO_URL` or `FRONTEND_BASE_URL/static/icon-192.png`, and the “Your campus life, one tap away” tagline
- supported providers are `sendcloud`, `resend` and `smtp`
- email delivery runs in background tasks so registration and recovery endpoints return quickly

## Future Considerations
- Add rate limiting for resend and forgot-password endpoints
- Add audit logs for verification and password reset events
- Add metrics for send failures and success rates
- Add lockout rules after repeated invalid code attempts
- Consider separate email templates per locale
