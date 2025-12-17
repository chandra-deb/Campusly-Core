# Topic: Authentication

## Summary

Authentication system learnings for CAMS, covering HTTP Basic Auth, JWT tokens, password hashing, and performance characteristics.

## Key Learnings

### JWT vs Basic Auth Performance

**Login Performance:**
- **Basic Auth:** ~1-5ms (plaintext password comparison, no database write)
- **JWT:** ~150-400ms (bcrypt verification + database write + token creation)

**Subsequent Request Performance:**
- **Basic Auth:** ~5-10ms per request (email lookup + password comparison)
- **JWT:** ~2-10ms per request (primary key lookup, no password verification)

**The Trade-off:**
JWT trades slower initial authentication for faster subsequent requests. This is ideal for APIs where users login once and make many API calls.

### Bcrypt Password Verification

- **Purpose:** Intentionally CPU-intensive to prevent brute force attacks
- **Cost:** ~100-300ms per password verification (depending on work factor)
- **Why it's slow:** Security feature, not a bug
- **Impact:** Makes login slower, but essential for security

### Database Lookup Performance

- **Primary key lookup (by ID):** ~1-5ms (fastest)
- **Indexed email lookup:** ~5-10ms (slower than PK)
- **Why JWT is faster:** Uses user_id from token payload, enabling primary key lookups

## Code Patterns

### JWT Authentication Flow

```python
# 1. Login (slow - bcrypt verification)
async def authenticate_and_create_tokens(login_data, session):
    user = await authenticate_user(login_data, session)  # Bcrypt here!
    access_token, refresh_token = create_tokens_for_user(user.id)
    return access_token, refresh_token

# 2. Subsequent requests (fast - token verification)
async def get_current_user(credentials, session):
    payload = verify_token(credentials.credentials)  # Stateless, fast
    user = await session.get(User, payload["sub"])  # PK lookup, fast
    return user
```

### Basic Auth Flow (Old)

```python
# Every request (moderate speed)
async def get_current_user(credentials, session):
    email, password = decode_basic_auth(credentials)
    user = await session.exec(select(User).where(User.email == email))
    if verify_password_plaintext(password, user.password):  # Fast but insecure
        return user
```

## Common Mistakes

### Sequential Authentication Bottleneck

**Problem:** Processing logins one-by-one multiplies the bcrypt cost.

```python
# ❌ BAD: Sequential processing
for email in emails:
    await authenticate(email, password)  # 200ms × 1000 = 200 seconds!

# ✅ BETTER: Controlled concurrency
async with asyncio.Semaphore(10):  # Limit to 10 concurrent
    tasks = [authenticate(email, password) for email in emails]
    await asyncio.gather(*tasks)  # 200ms × 100 = 20 seconds (10x faster)
```

**Lesson:** Even with bcrypt overhead, controlled concurrency can significantly improve bulk authentication performance.

### Database Write Contention

**Problem:** Updating `last_login` on every login can cause database locks.

**Solution:** Make updates non-blocking with error handling:

```python
try:
    user.last_login = datetime.utcnow()
    session.add(user)
    await session.commit()
except Exception as e:
    # Don't fail authentication if timestamp update fails
    logger.warning(f"Failed to update last_login: {e}")
    await session.rollback()
```

## Critical Insights

### Insight: The Login vs Request Performance Trade-off
**Date:** 2025-12-16

**The Problem:**
After migrating to JWT, login feels slower than Basic Auth, but we weren't sure if subsequent operations would be faster.

**The Realization:**
JWT is designed for a specific pattern:
- **Login once** (slower, but acceptable for a one-time operation)
- **Make many API calls** (faster than Basic Auth)

The one-time login cost (~200ms) is offset by faster subsequent requests (~5ms vs ~10ms). Over 100 API calls, you save 500ms, which more than compensates for the initial 200ms login cost.

**Why It Matters:**
This is the fundamental trade-off of JWT vs Basic Auth:
- **Basic Auth:** Fast login, but every request re-authenticates (password verification on every call)
- **JWT:** Slower login (bcrypt), but subsequent requests are faster (stateless token verification)

For APIs where users make many requests after login, JWT is the better choice. For scenarios where you only make one request, Basic Auth might be faster overall.

**Example:**
```
Scenario: User logs in, then makes 50 API calls

Basic Auth:
- Login: 5ms
- 50 requests × 10ms = 500ms
- Total: 505ms

JWT:
- Login: 200ms (bcrypt)
- 50 requests × 5ms = 250ms
- Total: 450ms ✅ Faster overall!
```

### Insight: Sequential Processing Amplifies Bottlenecks
**Date:** 2025-12-16

**The Problem:**
When processing logins sequentially, the bcrypt cost multiplies across all users. With 1000 users and 200ms per login, that's 200 seconds!

**The Realization:**
Sequential processing is often chosen to avoid database write contention, but it amplifies CPU-bound bottlenecks like bcrypt verification. The solution isn't to remove bcrypt (that would be insecure), but to use controlled concurrency.

**Why It Matters:**
When optimizing performance, identify whether the bottleneck is:
- **CPU-bound** (like bcrypt) → Can benefit from concurrency
- **Database-bound** (like write contention) → Needs sequential processing or connection pooling

For authentication, bcrypt is CPU-bound, so controlled concurrency can help without causing database issues.

## Resources

- [JWT Migration Guide](../../docs/JWT_MIGRATION_GUIDE.md)
- [JWT Implementation Summary](../../docs/JWT_IMPLEMENTATION_SUMMARY.md)
- [Authentication API Documentation](../../docs/api/auth_api_flutter.md)

## Date Last Updated
2025-12-16




