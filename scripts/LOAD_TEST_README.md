# QR Attendance Load Testing Suite

## Overview
Complete load testing infrastructure to validate QR code attendance scanning under concurrent load (150 students).

## Quick Start

### 1. Start the Backend
```bash
# Using Docker
docker-compose up backend db redis

# OR run locally
python main.py
```

### 2. Run the Complete Test Suite
```bash
# Test with 150 students (default)
./scripts/run_attendance_load_test.sh

# Test with custom number of students
./scripts/run_attendance_load_test.sh 200

# Test with custom API URL
./scripts/run_attendance_load_test.sh 150 http://localhost:8000/api
```

## What It Does

The test suite automatically:
1. **Creates test data**: Organization, activity, session, 10-minute QR window, 200 test students
2. **Registers students**: All students pre-registered for the activity
3. **Monitors connections**: Tracks PostgreSQL connection usage in real-time
4. **Runs load test**: 150 students scan QR code concurrently (50 simultaneous requests)
5. **Analyzes results**: Success rate, response times, error distribution

## Test Scripts

### `setup_load_test_data.py`
Creates all necessary test data in the database.

```bash
python scripts/setup_load_test_data.py --students 200
```

**Creates:**
- Load test organization with president
- Published activity with registration open
- Activity session for today
- 10-minute attendance window (active now)
- N test students with pattern `loadtest_N@university.edu`
- All students registered for activity

**Outputs:**
- QR token for load testing
- Activity/session/window IDs
- Test credentials

### `load_test_qr_attendance.py`
Simulates concurrent QR code scanning.

```bash
python scripts/load_test_qr_attendance.py \
    --url http://localhost:8000/api \
    --qr-token "YOUR_QR_TOKEN" \
    --students 150 \
    --concurrent 50
```

**Features:**
- Sequential authentication (avoids auth DB locks)
- Concurrent QR scanning with configurable concurrency
- Detailed response time metrics (min/max/avg/p95/p99)
- Error analysis by status code
- Saves results to JSON

### `monitor_db_connections.py`
Real-time PostgreSQL connection monitoring.

```bash
python scripts/monitor_db_connections.py
```

**Monitors:**
- Active/idle connection counts
- SQLAlchemy pool status (checked out/in)
- Connection duration
- Pool overflow

### `run_attendance_load_test.sh`
Orchestrates the complete test workflow.

```bash
./scripts/run_attendance_load_test.sh [STUDENTS] [API_URL]
```

**Workflow:**
1. Check if API server is running
2. Setup test data
3. Start connection monitor in background
4. Run load test
5. Stop monitor and show summary
6. Display results

## Test Data

### Test Student Credentials
- **Email pattern**: `loadtest_0@university.edu`, `loadtest_1@university.edu`, etc.
- **Student IDs**: `LT-00000`, `LT-00001`, `LT-00002`, etc.
- **Default password**: `password123`
- **Department**: "Load Testing"

### Test Organization
- **Name**: "Load Test Organization"
- **President**: `loadtest_president@university.edu` / `password123`

### Test Activity
- **Title**: "Load Test QR Attendance"
- **Type**: General
- **Status**: Published
- **Max participants**: 500

### Attendance Window
- **Duration**: 10 minutes from creation time
- **Status**: Active (`is_active=true`)
- **QR Token**: Randomly generated (saved in setup output)

## Results Analysis

### Success Criteria
- ✅ **Success Rate**: >95%
- ✅ **Avg Response Time**: <200ms (excellent), <500ms (acceptable)
- ✅ **P95 Response Time**: <500ms
- ✅ **Connection Pool**: <60 connections used (pool size is 80)

### Expected Errors
- **409 Conflict**: Duplicate scans (anti-cheat working correctly)
  - Each student can only scan once per window
  - After first scan, all subsequent attempts return 409
- **403 Forbidden**: Student not registered (data setup issue)
- **404 Not Found**: Invalid QR token (token mismatch)
- **400 Bad Request**: Window closed/expired (timing issue)

### Output Files
- **Results**: `scripts/load_test_results.json`
  - Full results with all scan attempts
  - Response time distribution
  - Error breakdown
- **Monitor Logs**: `/tmp/load_test_monitor_<PID>.log`
  - Connection usage snapshots
  - Pool status over time

## Load Test Scenarios

### Burst Test (Default)
Simulates event start rush - all students scan at once.
- **Students**: 150
- **Concurrency**: 50 simultaneous requests
- **Duration**: ~30 seconds (as fast as possible)
- **Tests**: Race conditions, DB locking, peak throughput

### Custom Scenarios

#### High Concurrency
```bash
python scripts/load_test_qr_attendance.py \
    --students 200 \
    --concurrent 100 \
    --qr-token "TOKEN"
```

#### Stress Test (Find Breaking Point)
```bash
# Test with increasing load
./scripts/run_attendance_load_test.sh 200
./scripts/run_attendance_load_test.sh 500
./scripts/run_attendance_load_test.sh 1000
```

## Troubleshooting

### "API server is not responding"
Start the backend:
```bash
docker-compose up backend
# OR
python main.py
```

### "Failed to authenticate student"
Check database connection and ensure setup completed successfully.

### "No tokens available"
Authentication failed. Check:
- Backend is running
- Database is accessible
- Test students exist in database

### High Failure Rate
Possible causes:
- QR window expired (10-minute duration)
- Students not registered
- Database connection issues
- Wrong QR token

### All Requests Return 409 Conflict
This is **expected behavior**! Each student can only scan once per window. After the first successful scan, all duplicate attempts are rejected with 409 Conflict (anti-cheat mechanism).

To test multiple scans:
- Create multiple windows (different window_number)
- OR cleanup and re-run test

## Database Cleanup

The setup script automatically cleans up old test data before creating new data.

Manual cleanup:
```sql
-- Delete all load test users
DELETE FROM users WHERE email LIKE 'loadtest%';

-- Delete load test organization (cascades to activities, sessions, windows)
DELETE FROM organizations WHERE name LIKE 'Load Test%';
```

## Performance Benchmarks

### Expected Results (150 students, 50 concurrent)
- **Success Rate**: 100% (first scan per student)
- **Avg Response Time**: 150-250ms
- **P95 Response Time**: 300-400ms
- **P99 Response Time**: 400-600ms
- **Throughput**: ~100-200 scans/second
- **DB Connections Used**: 40-60 (out of 80 available)

### Your System Capacity
- **Connection Pool**: 80 persistent connections (20 per worker × 4 workers)
- **Theoretical Throughput**: ~320 scans/second
- **Realistic Load**: 150 students = **1.5% of capacity**

## Next Steps

1. **Run baseline test**: Verify system works under load
2. **Monitor connections**: Check pool usage stays healthy
3. **Optimize if needed**: 
   - Add Redis caching for QR token validation
   - Tune connection pool settings
   - Add PgBouncer for extreme scale (1000+ concurrent)

## Integration with CI/CD

Add to GitHub Actions:
```yaml
- name: Load Test QR Attendance
  run: |
    docker-compose up -d backend db redis
    sleep 10
    ./scripts/run_attendance_load_test.sh 100
    # Check success rate from results
```

## License
Part of CAMS (Campus Activity Management System)
