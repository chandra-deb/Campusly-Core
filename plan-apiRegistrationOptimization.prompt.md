# API Registration Ingestion Optimization Plan

## Goal
Optimize the API's ability to accept and queue registration requests to Redis, measuring improvement after each step. Focus on throughput (requests/second) to the Redis stream, not end-to-end processing time.

## Current Performance
- **Baseline**: ~48 req/s with 200 concurrent requests
- **Bottlenecks identified**:
  1. Database connection per request for validation (default pool_size=5, max_overflow=10, total=15 connections)
  2. No Redis connection pooling (creates new connection per request)
  3. Sequential Redis operations (SET + XADD)
  4. Database query for every activity validation

---

## Step-by-Step Optimization Plan

### Step 1: Add Redis Connection Pooling
**What**: Replace per-request Redis connection creation with a global connection pool.

**Changes**:
- Modify `app/main.py` lifespan to create a global Redis connection pool
- Update `app/api/dependencies/core.py` to reuse connections from the pool
- Configure `max_connections=100` per worker

**Expected Impact**: 3-5x improvement (150-250 req/s)

**Reasoning**: Eliminates TCP handshake overhead (~5-10ms per request) by reusing connections.

**Testing**: Run `python scripts/register_all_students_api.py --activity-id X --concurrency 200` and measure requests/second.

---

### Step 2: Configure Database Connection Pool
**What**: Add connection pool configuration to SQLAlchemy engine.

**Changes**:
- Modify `app/core/database.py` in `create_async_engine()`
- Add `pool_size=25` and `max_overflow=25`
- Total: 50 connections per worker × 4 workers = 200 connections

**Expected Impact**: 2x additional improvement (300-500 req/s)

**Reasoning**: With 200 concurrent requests and only 15 DB connections, 185+ requests queue waiting. Increasing to 200 connections eliminates this queue.

**Testing**: Run same test script, measure improvement from Step 1.

---

### Step 3: Pipeline Redis Operations
**What**: Replace sequential `SET` and `XADD` calls with Redis pipeline.

**Changes**:
- Modify `app/api/endpoints/activities.py` registration endpoint
- Use `redis.pipeline()` to batch SET + XADD
- Single round-trip instead of two

**Expected Impact**: 1.2-1.5x improvement (400-750 req/s)

**Reasoning**: Network latency for 2 operations vs 1 operation. Each round-trip adds 1-2ms.

**Testing**: Run same test script, measure improvement from Step 2.

---

### Step 4: Cache Activity Validation in Redis
**What**: Store activity metadata in Redis with TTL to avoid database queries.

**Changes**:
- Create caching layer in `app/services/activity_service.py`
- Cache activity status, registration window, published state
- Set TTL=60 seconds
- Check cache before hitting database in registration endpoint
- Handle cache misses gracefully

**Cache Invalidation Strategy**:
- Option A: Accept 60s staleness (simpler)
- Option B: Implement write-through caching (invalidate on activity updates)

**Expected Impact**: 10-20x improvement (2000-4000 req/s)

**Reasoning**: Eliminates database query (10ms+) for 95%+ of requests. Only cache misses hit DB.

**Testing**: Run same test script, measure improvement from Step 3.

**Complexity Note**: Requires cache invalidation strategy decision.

---

### Step 5: Add In-Memory Validation Cache (Optional)
**What**: Implement `@lru_cache` with 1-second TTL for activity validation.

**Changes**:
- Add cached validation function with TTL
- Share results across concurrent requests hitting the same worker process
- Complements Redis cache (worker-local optimization)

**Expected Impact**: 2-3x additional improvement for same-worker concurrent requests

**Reasoning**: Multiple concurrent requests to the same worker for the same activity share validation result. Sub-millisecond cache lookups.

**Testing**: Run same test script with high concurrency on single activity.

---

## Testing Approach

### Before Each Step:
1. Stop uvicorn and workers
2. Clear Redis stream: `redis-cli XDEL cams:registration:events $(redis-cli XRANGE cams:registration:events - + | awk '{print $1}')`
3. Clear pending keys: `redis-cli KEYS "cams:pending_reg:*" | xargs redis-cli DEL`
4. Optionally truncate registrations table for clean slate

### Run Test:
```bash
python scripts/register_all_students_api.py --activity-id <ID> --concurrency 200
```

### Measure:
- Requests per second (from script output)
- Success/failure count
- Total time taken
- Any error patterns

### Record Results:
Document in a table:
| Step | Optimization | Requests/sec | Improvement | Notes |
|------|-------------|--------------|-------------|-------|
| Baseline | None | 48 | - | 2 failures, connection issues |
| Step 1 | Redis pool | TBD | TBD | |
| Step 2 | DB pool | TBD | TBD | |
| Step 3 | Pipeline | TBD | TBD | |
| Step 4 | Cache | TBD | TBD | |
| Step 5 | LRU cache | TBD | TBD | |

---

## Questions to Resolve

1. **Step 4 Cache Invalidation**: Should we implement write-through caching or accept 60s staleness?
   - Write-through: More complex, requires invalidation on activity updates
   - Staleness: Simpler, but registration window changes may take up to 60s to reflect

2. **Worker Scaling**: Should we include registration worker scaling in this plan?
   - Current focus: API ingestion (queueing to Redis)
   - Worker processing: Separate concern, but may need scaling after API improvements

3. **Target Throughput**: What's the realistic target?
   - Expected: 1000-2000 req/s after Steps 1-4
   - Theoretical max: 5000+ req/s with aggressive caching

4. **Production Considerations**:
   - Connection pool sizes for production database
   - Redis memory limits for caching
   - Monitoring/alerting for cache hit rates

---

## Success Criteria

- **Step 1**: Achieve 150-250 req/s (3-5x baseline)
- **Step 2**: Achieve 300-500 req/s (6-10x baseline)
- **Step 3**: Achieve 400-750 req/s (8-15x baseline)
- **Step 4**: Achieve 2000+ req/s (40x+ baseline)
- **Overall**: 99%+ success rate, minimal connection errors

---

## Rollback Plan

Each step is independent and can be reverted by:
1. Reverting the specific code changes
2. Restarting uvicorn
3. Re-testing to confirm baseline behavior

Keep git commits separated by step for easy rollback.
