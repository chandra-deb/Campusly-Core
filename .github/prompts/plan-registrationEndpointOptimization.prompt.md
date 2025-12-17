# Plan: Optimize HTTP Endpoint Throughput

Implementing 3 optimizations to reduce database load and improve registration endpoint performance from ~45-50 req/s to 200+ req/s.

## Step 1: Increase Database Connection Pool

**File:** `app/core/database.py` (lines 28-36)

Change connection pool settings from:
```python
pool_size=20,           # 20 persistent connections per worker
max_overflow=30,        # Up to 30 extra connections during traffic spikes
```

To:
```python
pool_size=50,           # 50 persistent connections per worker
max_overflow=50,        # Up to 50 extra connections during traffic spikes
```

**Impact:** Total capacity increases from 200 connections (4 workers × 50) to 400 connections (4 workers × 100). Handles 200 concurrent requests without connection pool exhaustion.

---

## Step 2: Cache Activity Data in Redis

**Create new file:** `app/services/cache_service.py`

```python
"""
Redis caching service for frequently accessed data.
Reduces database load for hot data.
"""
from typing import Optional
import json
from redis import Redis
from app.models.activity import Activity
from sqlmodel.ext.asyncio.session import AsyncSession

class CacheService:
    """Service for caching frequently accessed data in Redis."""
    
    ACTIVITY_CACHE_TTL = 300  # 5 minutes
    USER_CACHE_TTL = 600       # 10 minutes
    
    @staticmethod
    async def get_activity_cached(
        redis_client: Redis,
        session: AsyncSession,
        activity_id: int
    ) -> Optional[Activity]:
        """
        Get activity from cache or database.
        Cache miss -> fetch from DB and cache.
        
        Returns None if activity doesn't exist.
        """
        cache_key = f"activity:{activity_id}"
        
        # Try cache first
        cached = await redis_client.get(cache_key)
        if cached:
            activity_dict = json.loads(cached)
            return Activity(**activity_dict)
        
        # Cache miss - fetch from database
        activity = await session.get(Activity, activity_id)
        if activity:
            # Cache for 5 minutes
            activity_dict = activity.model_dump(mode='json')
            await redis_client.set(
                cache_key,
                json.dumps(activity_dict),
                ex=CacheService.ACTIVITY_CACHE_TTL
            )
        
        return activity
    
    @staticmethod
    async def invalidate_activity_cache(
        redis_client: Redis,
        activity_id: int
    ) -> None:
        """Invalidate activity cache when activity is updated."""
        cache_key = f"activity:{activity_id}"
        await redis_client.delete(cache_key)
```

**Update:** `app/api/endpoints/activities.py` (lines 327-329) - replace DB query with cache call:

Change from:
```python
activity = await session.get(Activity, activity_id)
if not activity:
    raise NotFoundError(f"Activity with id {activity_id} not found")
```

To:
```python
from app.services.cache_service import CacheService

activity = await CacheService.get_activity_cached(redis_client, session, activity_id)
if not activity:
    raise NotFoundError(f"Activity with id {activity_id} not found")
```

**Impact:** Eliminates 1 DB query per request for repeated registrations to the same activity. Cache hit = no DB query.

---

## Step 3: Cache User + Student Profile

**Update:** `app/services/cache_service.py` - add user caching:

```python
@staticmethod
async def get_user_cached(
    redis_client: Redis,
    session: AsyncSession,
    email: str
) -> Optional[dict]:
    """
    Get user + student profile from cache or database.
    
    Returns dict with 'user' and 'student' keys, or None if user doesn't exist.
    """
    cache_key = f"user:email:{email}"
    
    # Try cache first
    cached = await redis_client.get(cache_key)
    if cached:
        return json.loads(cached)
    
    # Cache miss - fetch from database
    from sqlmodel import select
    from app.models.user import User
    from app.models.student import Student
    from app.models.enums import UserType
    
    result = await session.exec(select(User).where(User.email == email))
    user = result.first()
    
    if not user:
        return None
    
    # Fetch student profile if user is a student
    student = None
    if user.user_type == UserType.STUDENT:
        result = await session.exec(
            select(Student).where(Student.user_id == user.id)
        )
        student = result.first()
    
    # Cache user + student data
    cache_data = {
        'user': user.model_dump(mode='json'),
        'student': student.model_dump(mode='json') if student else None
    }
    
    await redis_client.set(
        cache_key,
        json.dumps(cache_data),
        ex=CacheService.USER_CACHE_TTL
    )
    
    return cache_data

@staticmethod
async def invalidate_user_cache(
    redis_client: Redis,
    email: str
) -> None:
    """Invalidate user cache when user data changes."""
    cache_key = f"user:email:{email}"
    await redis_client.delete(cache_key)
```

**Update:** `app/services/auth_service.py` (lines 144-146) - use cache:

Change from:
```python
# Find user by email
result = await session.exec(
    select(User).where(User.email == login_data.email)
)
user: User|None = result.first()
```

To:
```python
from app.services.cache_service import CacheService

# Try cache first, fallback to database
user_data = await CacheService.get_user_cached(redis_client, session, login_data.email)
if not user_data:
    raise AuthenticationError("Incorrect email or password")

user = User(**user_data['user'])
```

**Update:** `app/api/dependencies/auth.py` (lines 24-32) - pass Redis client to auth:

Change function signature from:
```python
async def get_current_user(
    credentials: Annotated[HTTPBasicCredentials, Depends(security)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> User:
```

To:
```python
from app.api.dependencies.core import get_redis
import redis

async def get_current_user(
    credentials: Annotated[HTTPBasicCredentials, Depends(security)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
) -> User:
    login_data = LoginRequest(
        email=credentials.username,
        password=credentials.password
    )
    user = await authenticate_user(login_data=login_data, session=session, redis_client=redis_client)
    return user
```

**Impact:** Eliminates 2 DB queries per request (user lookup + student profile). Cache hit = no DB queries for authentication.

---

## Expected Results

**Before optimizations:**
- 3 DB queries per request (user, student, activity)
- Connection pool exhaustion at 200 concurrent requests
- Throughput: ~45-50 req/s

**After optimizations:**
- 0-3 DB queries per request (depending on cache hits)
- 400 connection capacity (handles 200 concurrent easily)
- Expected throughput: **150-300 req/s** with warm cache

---

## Implementation Order

1. ✅ **Step 1** - Increase connection pool (immediate improvement, no code changes needed)
2. ✅ **Step 2** - Cache activity data (biggest win, reduces 1 query on all requests to same activity)
3. ✅ **Step 3** - Cache user profiles (reduces 2 queries, but shorter cache TTL for security)

---

## Notes

- **Connection Pool Math**: With pool_size=50 and max_overflow=50, each worker can handle 100 connections. With 4 workers, total capacity is 400 connections, which comfortably handles 200 concurrent requests.

- **Cache Invalidation**: Must invalidate caches when data changes:
  - Activity cache: Invalidate on activity update/status change
  - User cache: Invalidate on user/student profile update

- **Cache Warming**: First requests will still hit DB (cold cache), but subsequent requests to same resources will be fast.

- **Security Consideration**: User cache has shorter TTL (10 min vs 5 min for activities) to ensure auth changes propagate reasonably fast.
