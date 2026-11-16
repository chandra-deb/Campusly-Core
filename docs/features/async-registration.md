# Asynchronous Registration System

> **Historical design; reviewed 16 November 2026.** The current registration
> endpoint returns HTTP 201 with a Redis admission receipt, rather than the
> 202/polling contract described here. Priority applications remain pending until
> allocation. The performance figures below were not revalidated, and stream
> length (`XLEN`) is not the number of unfinished jobs. Use the
> [current source and evidence review](../reviews/registration-consistency-and-research.md)
> for outreach claims and implementation planning.

## Summary

High-throughput registration system using Redis Streams to handle 500+ concurrent registration requests per second without database bottlenecks or deadlocks.

## Problem

The synchronous registration endpoint (`POST /activities/{id}/register`) uses pessimistic locking (`SELECT FOR UPDATE`) to ensure accurate capacity checks. This works well for normal traffic, but fails under high concurrency:

- **Scenario**: 500 students try to register for the same activity when registration opens
- **Issue**: All 500 requests try to lock the same database row simultaneously
- **Result**: Database deadlocks, timeouts, `504 Gateway Timeout` errors

The database cannot handle 500 concurrent locks on a single row.

## Solution

**Two-phase asynchronous registration** using Redis Streams as a queue:

### Phase 1: Fast Validation (Synchronous)
Endpoint performs lightweight checks immediately to fail fast:
- Activity exists
- Activity is `PUBLISHED`
- Registration window is open

### Phase 2: Capacity Check (Asynchronous)
Valid requests are queued in Redis Stream for background processing:
- Worker processes requests sequentially
- Each worker holds the database lock for ~50-100ms
- Database can handle the steady stream of requests

## Architecture

```mermaid
sequenceDiagram
    participant Student
    participant API
    participant Redis
    participant Worker
    participant Database

    Student->>API: POST /activities/8/register
    API->>Database: Check activity exists & published
    API->>Redis: SET pending:8:123 (TTL 2min)
    API->>Redis: XADD registration:events
    API->>Student: 202 Accepted (request_id)
    
    Note over Student: Shows spinner

    Worker->>Redis: XREADGROUP (blocking)
    Redis->>Worker: {activity_id: 8, student_id: 123}
    Worker->>Database: SELECT FOR UPDATE (lock row)
    Worker->>Database: INSERT registration
    Worker->>Database: COMMIT (release lock)
    Worker->>Redis: DEL pending:8:123
    Worker->>Redis: XACK message

    Student->>API: GET /activities/8/for-student
    API->>Redis: EXISTS pending:8:123
    Redis->>API: false
    API->>Database: Check registration
    API->>Student: status=REGISTERED
    
    Note over Student: Shows success!
```

## Technical Details

### Configuration
**File**: `app/core/config.py`

```python
REDIS_URL: str = "redis://localhost:6379"
REDIS_REGISTRATION_STREAM: str = "cams:registration:events"
REDIS_PENDING_KEY_PREFIX: str = "cams:pending_reg"
REDIS_PENDING_KEY_TTL: int = 120  # 2 minutes
```

### Failure Handling & Timeouts

#### Pending Key Timeout (Self-Healing)
The `REDIS_PENDING_KEY_TTL` (default: 120 seconds) acts as a safety mechanism for the "Processing..." state.

**Scenario**: Worker crashes or hangs while processing a request.
1. **Immediate**: The pending key `cams:pending_reg:{activity_id}:{student_id}` exists.
2. **User Experience**: Frontend shows "Processing..." spinner.
3. **After 120s**: Redis automatically deletes the pending key.
4. **Result**:
   - `GET /activities/{id}/for-student` returns `NOT_REGISTERED` (since key is gone and DB record wasn't created).
   - Frontend reverts to "Register" button.
   - User can try again.

This prevents users from being stuck in a permanent "Processing..." state if the background worker fails.

### Redis Keys

| Key Pattern | Purpose | TTL |
|------------|---------|-----|
| `cams:registration:events` | Stream of registration requests | Permanent |
| `cams:pending_reg:{activity_id}:{student_id}` | Indicates request is being processed | 120s |

### API Changes

#### Registration Endpoint
**Before**: `201 Created` with `RegistrationResultResponse`
**After**: `202 Accepted` with `RegistrationQueuedResponse`

```json
{
  "success": true,
  "message": "Registration request received. Processing your spot...",
  "request_id": "1234567890123-0",
  "status": "PENDING"
}
```

#### Status Endpoint
**Enhancement**: Checks Redis for pending key

Returns `registration_status: "PENDING"` if:
- DB says `NOT_REGISTERED` (or similar)
- Redis has `pending:8:123` key

### Worker Implementation
**File**: `app/workers/registration_worker.py`

**Key Features**:
- Consumer group pattern (`registration_workers`) for horizontal scaling
- Processes 10 messages per batch
- Blocks for 5 seconds waiting for new messages
- Graceful shutdown (SIGINT/SIGTERM)
- Deletes pending key after processing (success or failure)

**Error Handling**:
- `ConflictError` (already registered) → Log and continue
- `ValidationError` (closed, withdrawn) → Log and continue  
- `NotFoundError` (activity deleted) → Log and continue
- Unexpected errors → Log and continue (pending key auto-expires)

## User Flow

### Student Perspective

1. **Click "Register"**
2. **Request sent** → POST `/api/activities/8/register`
3. **Immediate response** → 202 Accepted
4. **UI shows spinner** → "Processing your registration..."
5. **Frontend polls** → GET `/api/activities/8/for-student` every 2 seconds
6. **First poll** → `status: "PENDING"` (still processing)
7. **Second poll** → `status: "REGISTERED"` (done!)
8. **UI shows success** → "You're registered!"

### Timing

| Step | Time |
|------|------|
| Student clicks Register | 0ms |
| API responds 202 | ~20ms |
| Worker picks up message | ~50-500ms |
| Worker processes registration | ~50-100ms |
| Pending key deleted | ~100-600ms |
| Next poll detects completion | ~2000ms |
| **Total perceived time** | **2-3 seconds** |

## Deployment

### Start the Worker

```bash
# Single worker
python -m app.workers.registration_worker

# Multiple workers (for scaling)
python -m app.workers.registration_worker &
python -m app.workers.registration_worker &
python -m app.workers.registration_worker &
```

### Production Setup

Use a process manager like **Supervisor** or **systemd**:

```ini
# /etc/supervisor/conf.d/cams-worker.conf
[program:cams-registration-worker]
command=/path/to/venv/bin/python -m app.workers.registration_worker
directory=/path/to/CAMS
user=cams
numprocs=3
process_name=%(program_name)s_%(process_num)02d
autostart=true
autorestart=true
stdout_logfile=/var/log/cams/worker.log
stderr_logfile=/var/log/cams/worker.err.log
```

## Performance

### Before (Synchronous)

- **Max throughput**: ~50 req/s per activity
- **Failure mode**: Database deadlocks at ~100+ concurrent requests
- **User experience**: Timeouts and errors

### After (Asynchronous)

- **Max throughput**: ~500+ req/s per activity
- **Failure mode**: Queue grows (but no errors)
- **User experience**: Smooth 2-3 second delay

### Scaling

- **1 worker**: Processes ~20 registrations/second
- **5 workers**: Processes ~100 registrations/second
- **10 workers**: Processes ~200 registrations/second

Add more workers to handle higher load.

## Frontend Integration (Phase 10)

### Registration Flow

```javascript
// User clicks Register button
async function registerForActivity(activityId) {
  // Disable button, show spinner
  button.disabled = true;
  button.innerHTML = '<span class="spinner"></span> Processing...';
  
  // Send registration request
  const response = await fetch(`/api/activities/${activityId}/register`, {
    method: 'POST',
    headers: { 'Authorization': `Bearer ${token}` }
  });
  
  if (response.status === 202) {
    // Start polling for status
    const pollInterval = setInterval(async () => {
      const status = await fetch(`/api/activities/${activityId}/for-student`);
      const data = await status.json();
      
      if (data.registration_status === 'PENDING') {
        // Still processing, keep spinner
        return;
      }
      
      // Processing complete
      clearInterval(pollInterval);
      
      if (data.registration_status === 'REGISTERED') {
        showSuccess('You are registered!');
      } else if (data.registration_status === 'WAITLISTED') {
        showInfo(`You are on the waitlist (position ${data.waitlist_position})`);
      } else {
        showError('Registration failed. Please try again.');
      }
    }, 2000); // Poll every 2 seconds
    
    // Timeout after 30 seconds
    setTimeout(() => {
      clearInterval(pollInterval);
      showError('Registration is taking longer than expected. Please refresh.');
    }, 30000);
  }
}
```

## Monitoring

### Worker Health Checks

```bash
# Check if workers are running
ps aux | grep registration_worker

# Check Redis stream length (pending messages)
redis-cli XLEN cams:registration:events

# Check consumer group info
redis-cli XINFO GROUPS cams:registration:events
```

### Metrics to Monitor

- Stream length (should be near 0 during normal operation)
- Pending messages per consumer
- Worker logs for errors
- Average processing time per message

## Future Enhancements

1. **Status Webhook**: Instead of polling, send webhook to frontend when processing completes
2. **Priority Queue**: VIP students or early registrants get priority
3. **Rate Limiting**: Per-student rate limits to prevent spam
4. **Analytics**: Track registration time, success rate, queue length over time
5. **Dead Letter Queue**: Move failed messages to DLQ after N retries

## Related Files

- `app/core/config.py` - Redis configuration
- `app/api/dependencies/core.py` - Redis dependency
- `app/schemas/registration.py` - `RegistrationQueuedResponse`
- `app/api/endpoints/activities.py` - Updated endpoints
- `app/workers/registration_worker.py` - Background worker
- `app/models/enums.py` - Added `PENDING` status
