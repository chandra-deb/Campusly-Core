# 🧪 CAMS Testing Implementation Plan

> **Created:** 2026-02-08  
> **Goal:** Full automated test coverage for the registration system, then expand to all domains  
> **Decisions Made:** SQLite in-memory DB • Transaction rollback isolation • fakeredis[lua] for Redis

---

## 📊 Progress Tracker

### Phase 1: Foundation Setup
| # | Task | Status | Notes |
|---|------|--------|-------|
| 1.1 | Install test dependencies | ✅ Complete | `fakeredis[lua]`, `pytest-cov`, `factory-boy`, `pytest-mock` |
| 1.2 | Create `tests/conftest.py` — DB fixtures | ✅ Complete | SQLite in-memory engine, session, table creation |
| 1.3 | Create `tests/conftest.py` — Redis fixtures | ✅ Complete | `fakeredis` with Lua support |
| 1.4 | Create `tests/conftest.py` — Auth fixtures | ✅ Complete | JWT token generators, mock user/student |
| 1.5 | Create `tests/conftest.py` — FastAPI test client | ✅ Complete | `httpx.AsyncClient` with dependency overrides |
| 1.6 | Create `tests/factories.py` | ✅ Complete | User, Student, Organization, Activity factories |
| 1.7 | Verify setup with a smoke test | ✅ Complete | 8 smoke tests pass (DB, Redis, client, auth, factories, Lua) |

### Phase 2: Registration — Happy Path Tests
| # | Task | Status | Notes |
|---|------|--------|-------|
| 2.1 | Test: register for published activity → REGISTERED | ✅ Complete | |
| 2.2 | Test: register when at capacity → WAITLIST | ✅ Complete | |
| 2.3 | Test: idempotent registration (register twice) | ✅ Complete | |
| 2.4 | Test: register with priority department | ✅ Complete | |
| 2.5 | Test: register via legacy service (DB fallback) | ✅ Complete | |

### Phase 3: Registration — Error/Validation Tests
| # | Task | Status | Notes |
|---|------|--------|-------|
| 3.1 | Test: register for DRAFT activity → error | ✅ Complete | |
| 3.2 | Test: register before registration_open → error | ✅ Complete | |
| 3.3 | Test: register after registration_close → error | ✅ Complete | |
| 3.4 | Test: register for COMPLETED activity → error | ✅ Complete | |
| 3.5 | Test: register for CANCELLED activity → error | ✅ Complete | |
| 3.6 | Test: activity full with no waitlist → error | ✅ Complete | |
| 3.7 | Test: re-registration after withdrawal → error | ✅ Complete | |
| 3.8 | Test: register without authentication → 401 | ✅ Complete | |

### Phase 4: Withdraw Tests
| # | Task | Status | Notes |
|---|------|--------|-------|✅ Complete | |
| 4.2 | Test: withdraw promotes next waitlisted (FIFO) | ✅ Complete | |
| 4.3 | Test: withdraw when not registered → error | ✅ Complete | |
| 4.4 | Test: withdraw already withdrawn → error | ✅ Complete | |
| 4.5 | Test: withdraw past deadline → error | ✅ Complete | |
| 4.6 | Test: withdraw from COMPLETED activity → error | ✅ Complete
| 4.6 | Test: withdraw from COMPLETED activity → error | ⬜ Not Started | |

### Phase 5: Waitlist Tests
| # | Task | Status | Notes |
|---|------|--------|-------|✅ Complete | |
| 5.2 | Test: leave when not on waitlist → error | ✅ Complete | |
| 5.3 | Test: FIFO order preserved in promotion | ✅ Complete | |
| 5.4 | Test: no one on waitlist → withdraw doesn't crash | ✅ Complete
| 5.4 | Test: no one on waitlist → withdraw doesn't crash | ⬜ Not Started | |

### Phase 6: President Cancel Tests
| # | Task | Status | Notes |
|---|------|--------|-------|✅ Complete | |
| 6.2 | Test: cancel promotes next waitlisted | ✅ Complete | |
| 6.3 | Test: non-president cannot cancel → 403 | ✅ Complete | |
| 6.4 | Test: cancel non-existent registration → 404 | ✅ Complete
| 6.4 | Test: cancel non-existent registration → 404 | ⬜ Not Started | |

### Phase 7: Registration Status Tests
| # | Task | Status | Notes |
|---|------|--------|-------|✅ Complete | |
| 7.2 | Test: registered → REGISTERED + can_withdraw | ✅ Complete | |
| 7.3 | Test: waitlisted → WAITLISTED + can_leave_waitlist | ✅ Complete | |
| 7.4 | Test: withdrawn → PREVIOUSLY_WITHDRAWN | ✅ Complete | |
| 7.5 | Test: registration closed → REGISTRATION_CLOSED state | ✅ Complete | |
| 7.6 | Test: registration not yet open → REGISTRATION_NOT_STARTED state | ✅ Complete
| 7.6 | Test: registration closed → REGISTRATION_CLOSED state | ⬜ Not Started | |

### Phase 8: Edge Cases & Concurrency
| # | Task | Status | Notes |
|---|------|--------|-------| cycle | ✅ Complete | |
| 8.2 | Test: worker saves registration to DB correctly | ✅ Complete | |
| 8.3 | Test: worker handles duplicate stream messages (idempotency) | ✅ Complete | |
| 8.4 | Test: full registration lifecycle via HTTP (integration) | ✅ CompleteStarted | |
| 8.4 | Test: withdraw via Redis fast-path (no DB record yet) | ⬜ Not Started | |

### Phase 9: Coverage & Polish
| # | Task | Status | Notes |
|---|------|--------|-------|
| 9.1 | Run coverage report, identify gaps | ⬜ Not Started | Target: 80%+ for registration service |
| 9.2 | Add missing edge case tests from coverage | ⬜ Not Started 

---

## 🎉 Implementation Summary

**Test Results:** ✅ **45 passed, 0 failed** in 23.53s

### Files Created
- `tests/conftest.py` — DB, Redis, auth, client fixtures
- `tests/factories.py` — Factory functions for test data
- `tests/test_smoke.py` — 8 smoke tests
- `tests/test_registration/conftest.py` — Registration-specific fixtures
- `tests/test_registration/test_register_happy.py` — 5 happy path tests
- `tests/test_registration/test_register_errors.py` — 8 error validation tests
- `tests/test_registration/test_withdraw.py` — 6 withdrawal tests
- `tests/test_registration/test_waitlist.py` — 4 waitlist tests
- `tests/test_registration/test_president_cancel.py` — 4 president cancel tests
- `tests/test_registration/test_registration_status.py` — 6 status tests
- `tests/test_registration/test_edge_cases.py` — 4 edge case tests

### Key Achievements
✅ Full test isolation with transaction rollback  
✅ FakeRedis with Lua script support verified  
✅ Dual-path registration tested (Redis atomic + DB fallback)  
✅ FIFO waitlist promotion verified  
✅ RBAC tested (president vs student permissions)  
✅ Fast test execution (< 25s for 45 tests)  
✅ Zero production dependencies (no real DB/Redis/server needed)| |
| 9.3 | Document test conventions in this file | ⬜ Not Started | |

---

## 🏗️ Phase 1: Foundation Setup — Detailed Implementation Guide

### 1.1 Install Dependencies

Add to `pyproject.toml` under `[project.optional-dependencies]` or just `dependencies`:

```
fakeredis[lua]>=2.21.0
pytest-cov>=4.1.0
factory-boy>=3.3.0
pytest-mock>=3.12.0
```

Run:
```bash
pip install "fakeredis[lua]" pytest-cov factory-boy pytest-mock
```

> **📚 Why each package:**
> - `fakeredis[lua]` — In-memory Redis that supports Lua scripts. Critical because your registration uses a Lua script for atomicity. Without `[lua]`, your Lua-based `register_atomic()` tests would fail.
> - `pytest-cov` — Generates coverage reports showing which lines your tests exercise.
> - `factory-boy` — Creates test data cleanly. Instead of writing 20 lines to make a User+Student, you write `StudentFactory()`.
> - `pytest-mock` — Provides a `mocker` fixture for easy mocking/patching.

---

### 1.2–1.5 Create `tests/conftest.py`

This is the most important file. Here's what each fixture does:

#### A. Test Database Engine (session-scoped)

```
Engine: sqlite+aiosqlite:///:memory:
- Created ONCE per test session (not per test — too slow)
- Creates ALL tables from SQLModel.metadata
- Shares the same in-memory DB across all tests
```

**Key decisions:**
- Uses `StaticPool` so all async connections share the same in-memory SQLite
- `connect_args={"check_same_thread": False}` required for SQLite + async
- Imports `app.models` to register all models before `create_all()`

#### B. Test Session (function-scoped)

```
For each test function:
1. BEGIN a transaction (savepoint)
2. Create an AsyncSession bound to that transaction
3. Yield the session to the test
4. ROLLBACK after the test completes
```

**Why rollback instead of drop/recreate:**
- 10x faster — no schema recreation per test
- Each test sees a clean database
- Transactions are cheap, DDL is expensive

#### C. Redis Fixture (function-scoped)

```
For each test function:
1. Create a new FakeRedis(lua_modules_path=...) instance
2. Yield it to the test
3. Flush after the test
```

**Critical:** Must use `fakeredis.aioredis.FakeRedis` (the async version) since your services use `await redis_client.evalsha(...)`.

#### D. Auth Helpers (function-scoped)

```
Helper fixtures that create:
- An admin User (user_type=ADMIN) in the test DB
- A student User + Student profile in the test DB
- JWT tokens for each (using your real create_access_token function)
```

This ensures your tests use the same token format as production. No mocking the auth layer — we test through it.

#### E. FastAPI Test Client (function-scoped)

```
1. Override app dependencies:
   - get_session → test session
   - get_redis → fake redis
2. Create AsyncClient with ASGITransport(app=app)
3. Yield client
4. Clear dependency overrides after test
```

**Key insight:** `app.dependency_overrides` is a dict. You set it before the test, and any endpoint that calls `Depends(get_session)` will get your test session instead of the production one.

---

### 1.6 Create `tests/factories.py`

Factories create test data with sensible defaults. You only override what matters for each test.

#### Models to create factories for:

| Factory | Required Fields | Defaults |
|---------|----------------|----------|
| `UserFactory` | `id`, `email`, `password_hash`, `name`, `user_type` | UUID, `test_N@test.com`, hashed "password123", "Test User N", STUDENT |
| `StudentFactory` | `user_id`, `student_id`, `department`, `year` | Links to UserFactory, `STU-N`, CST, 2 |
| `OrganizationFactory` | `name` | "Test Org N" |
| `ActivityFactory` | `org_id`, `created_by`, `title`, `start_date`, `end_date`, `status` | Links to org, "Test Activity N", tomorrow/day after, PUBLISHED |
| `RegistrationFactory` | `student_id`, `activity_id` | Links to student + activity, status=REGISTERED |
| `WaitlistFactory` | `student_id`, `activity_id` | Links to student + activity, status=WAITING |

**⚠️ SQLite Enum Compatibility Note:**
SQLite doesn't have native ENUM types. SQLModel `str, Enum` fields store as strings in SQLite, which works fine. BUT — the `JSON` column type for `priority_departments` on Activity needs `from sqlalchemy import JSON` (not the PostgreSQL-specific import). Your model currently imports from `sqlalchemy.dialects.postgresql` — **this will need a small adapter for tests** (or we handle it in the engine config).

---

### 1.7 Smoke Test

A single test to verify the entire setup works:

```
test_smoke.py:
  async def test_health_check(client):
      response = await client.get("/api/...")
      assert response.status_code == 200
```

If this passes, the engine → session → client → dependency override chain is working.

---

## 🏗️ Phase 2–8: Test Implementation — Detailed Specifications

### File Structure

```
tests/
├── conftest.py                              # All shared fixtures
├── factories.py                             # Factory-boy model factories
├── test_smoke.py                            # Basic setup verification
├── test_registration/
│   ├── __init__.py
│   ├── conftest.py                          # Registration-specific helpers
│   │                                        #   (e.g., create_published_activity_with_config)
│   ├── test_register_happy.py               # Phase 2 tests (2.1–2.5)
│   ├── test_register_errors.py              # Phase 3 tests (3.1–3.7)
│   ├── test_withdraw.py                     # Phase 4 tests (4.1–4.6)
│   ├── test_waitlist.py                     # Phase 5 tests (5.1–5.4)
│   ├── test_president_cancel.py             # Phase 6 tests (6.1–6.4)
│   ├── test_registration_status.py          # Phase 7 tests (7.1–7.6)
│   └── test_edge_cases.py                   # Phase 8 tests (8.1–8.4)
```

---

### Test Naming Convention

```python
# Pattern: test_<action>_<scenario>_<expected_result>

# Examples:
async def test_register_published_activity_returns_registered():
async def test_register_draft_activity_raises_validation_error():
async def test_withdraw_promotes_earliest_waitlisted_student():
async def test_cancel_by_non_president_returns_403():
```

---

### Registration-Specific Test Fixtures (`test_registration/conftest.py`)

These are helper fixtures specific to registration tests:

| Fixture | What It Creates |
|---------|----------------|
| `published_activity` | An Activity with status=PUBLISHED, org, creator, registration window open |
| `full_activity` | Published activity at max_participants with has_waitlist=True |
| `closed_activity` | Published activity where registration_close is in the past |
| `student_with_token` | A Student + their JWT access token as a tuple |
| `president_with_token` | A User with president org role + their JWT token |
| `warmed_redis_cache` | Pre-populates Redis with activity config (mirrors cache warming logic) |

---

### What Each Test Needs to Verify

#### Phase 2: Happy Paths — Test Specifications

**Test 2.1: `test_register_published_activity_returns_registered`**
```
GIVEN: A published activity with open registration, max_participants=30
  AND: A student with a valid JWT token
 WHEN: POST /api/activities/{id}/register
 THEN: Response status = 200
  AND: response.status == "REGISTERED"
  AND: response.ticket_number is not None
  AND: Redis activity:{id}:participants hash contains student entry
  AND: Redis activity:{id}:count == 1
```

**Test 2.2: `test_register_at_capacity_returns_waitlisted`**
```
GIVEN: A published activity with max_participants=2, has_waitlist=True
  AND: 2 students already registered (in Redis)
  AND: A 3rd student with valid JWT
 WHEN: POST /api/activities/{id}/register  
 THEN: Response status = 200
  AND: response.status == "WAITLIST"
  AND: Redis count == 3
```

**Test 2.3: `test_register_twice_is_idempotent`**
```
GIVEN: Student already registered for an activity (receipt in Redis)
 WHEN: POST /api/activities/{id}/register (again)
 THEN: Response status = 200 (NOT 409)
  AND: Returns same receipt (idempotent)
  AND: Redis count still == 1 (not incremented)
```

**Test 2.4: `test_register_with_member_invite_token`**
```
GIVEN: Activity has member_invite_token = "secret123"
  AND: Student sends header/body with invite_token = "secret123"
 WHEN: POST /api/activities/{id}/register
 THEN: response.used_member_invite == True
```

**Test 2.5: `test_register_with_priority_department`**
```
GIVEN: Activity has priority_departments = ["AI", "CST"]
  AND: Student's department == "AI"
 WHEN: POST /api/activities/{id}/register
 THEN: response.is_priority == True
```

#### Phase 3: Error Cases — Test Specifications

**Test 3.1: `test_register_draft_activity_returns_error`**
```
GIVEN: Activity with status=DRAFT
 WHEN: POST /api/activities/{id}/register
 THEN: Response status = 400
  AND: Error message indicates activity not published
```

**Test 3.2: `test_register_before_registration_open_returns_error`**
```
GIVEN: Activity with registration_open = tomorrow
 WHEN: POST /api/activities/{id}/register  
 THEN: Response status = 400
  AND: Error mentions registration not yet open
```

**Test 3.3: `test_register_after_registration_close_returns_error`**
```
GIVEN: Activity with registration_close = yesterday
 WHEN: POST /api/activities/{id}/register
 THEN: Response status = 400
  AND: Error mentions registration closed
```

**Tests 3.4–3.7** follow the same pattern with different activity states and student conditions.

#### Phase 4: Withdraw — Test Specifications

**Test 4.1: `test_withdraw_registered_returns_withdrawn`**
```
GIVEN: Student with REGISTERED status for activity
 WHEN: POST /api/activities/{id}/withdraw
 THEN: Response status = 200
  AND: Registration status in DB == WITHDRAWN
  AND: withdrawn_at is set
```

**Test 4.2: `test_withdraw_promotes_next_waitlisted`**
```
GIVEN: Activity at capacity, 2 students on waitlist (StudentA joined first, StudentB second)
  AND: RegisteredStudentX withdraws
 WHEN: POST /api/activities/{id}/withdraw
 THEN: StudentA gets promoted (FIFO — earliest joined_at)
  AND: StudentA now has ActivityRegistration with REGISTERED status
  AND: StudentA's waitlist entry status == PROMOTED
  AND: StudentB remains WAITING
```

**Test 4.5: `test_withdraw_past_deadline_returns_error`**
```
GIVEN: Activity starts in 30 minutes (deadline is 1h before start)
  AND: Student is REGISTERED
 WHEN: POST /api/activities/{id}/withdraw
 THEN: Response status = 400
  AND: Error mentions withdrawal deadline passed
```

#### Phase 5: Waitlist — Test Specifications

**Test 5.3: `test_fifo_order_preserved_in_promotion`**
```
GIVEN: 3 students on waitlist, joined at T+0, T+1, T+2
  AND: One registered student withdraws
 WHEN: Promotion runs
 THEN: The T+0 student is promoted (not T+1 or T+2)
```

#### Phase 6: President Cancel — Test Specifications

**Test 6.1: `test_president_cancels_registration`**
```
GIVEN: Student registered for activity in president's org
  AND: President authenticated with valid JWT
 WHEN: POST /api/activities/{id}/registrations/{student_id}/cancel
       Body: { "reason": "Violated code of conduct" }
 THEN: Registration status == CANCELLED
  AND: cancelled_by == president's user_id
  AND: cancellation_reason == "Violated code of conduct"
  AND: cancelled_at is set
```

**Test 6.3: `test_non_president_cannot_cancel`**
```
GIVEN: A regular student (not president) with valid JWT
 WHEN: POST /api/activities/{id}/registrations/{other_student_id}/cancel
 THEN: Response status = 403
```

#### Phase 8: Edge Cases — Test Specifications

**Test 8.1: `test_redis_count_stays_accurate_through_lifecycle`**
```
GIVEN: Activity with max_participants=2
 WHEN: 3 students register (2 REGISTERED, 1 WAITLIST)
  AND: Student 1 withdraws → Student 3 promoted
 THEN: Redis count == 2 (not 3)
  AND: DB has 2 REGISTERED, 1 WITHDRAWN
```

---

## ⚠️ Known Challenges & Solutions

### Challenge 1: PostgreSQL JSON Column vs SQLite

Your `Activity.priority_departments` uses `from sqlalchemy.dialects.postgresql import JSON`.  
SQLite doesn't support PostgreSQL's JSON type.

**Solution:** In `conftest.py`, conditionally handle this:
```python
# Option A: Use SQLAlchemy's generic JSON (works on SQLite)
# May need to swap the import in the model, OR
# Option B: Override the column type in the test engine metadata
```
We'll determine the exact approach during implementation. If the generic `sqlalchemy.JSON` works (it usually does since SQLModel serializes to string), we may not need changes.

### Challenge 2: `server_default=func.now()` on SQLite

PostgreSQL's `NOW()` doesn't exist in SQLite. But SQLAlchemy translates `func.now()` to SQLite's `CURRENT_TIMESTAMP`, so **this should work without changes**.

### Challenge 3: Lua Scripts in fakeredis

Your Lua script uses `redis.call('XADD', ...)` for streams. `fakeredis[lua]` supports streams and Lua — but verify during Phase 1 setup that XADD inside Lua works. If not, we'll mock the Lua script call and test the logic separately.

### Challenge 4: `require_student_jwt_only` Dependency

This dependency reads `student_id` directly from the JWT payload (no DB query). In tests, we need to ensure the JWT tokens we create include `student_id` in the payload — use `create_access_token({"sub": user_id, "student_id": student.id})`.

### Challenge 5: Global Redis Client in `app/main.py`

Your `get_redis()` dependency returns the global `r` from `app.main`. In tests, we override `get_redis` to return our `FakeRedis` instance. But some services import Redis directly or create their own sessions — we'll need to verify all Redis access goes through the dependency.

---

## 🧰 Commands Reference

```bash
# Run all tests
pytest

# Run with verbose output  
pytest -v

# Run only registration tests
pytest tests/test_registration/ -v

# Run a single test file
pytest tests/test_registration/test_register_happy.py -v

# Run a single test by name
pytest -k "test_register_published_activity" -v

# Stop on first failure
pytest -x

# Coverage report (terminal)
pytest --cov=app --cov-report=term-missing

# Coverage report (HTML — open htmlcov/index.html)
pytest --cov=app --cov-report=html

# Run with full tracebacks
pytest --tb=long

# Run tests matching a pattern
pytest -k "withdraw" -v
```

---

## 📏 Test Quality Standards

1. **Each test tests ONE thing** — one assertion per behavior (multiple asserts OK if verifying one behavior)
2. **Tests are independent** — no test depends on another test running first
3. **GIVEN/WHEN/THEN structure** — setup → action → assertion
4. **Descriptive names** — `test_withdraw_past_deadline_returns_error` not `test_withdraw_3`
5. **No production DB access** — everything runs in SQLite in-memory + fakeredis
6. **Tests must pass in isolation** — `pytest tests/test_registration/test_withdraw.py` works alone
7. **Fast** — entire suite should run in < 10 seconds

---

## 🎯 Coverage Targets

| Module | Target | Priority |
|--------|--------|----------|
| `app/services/registration_service.py` | 80%+ | 🔴 Critical |
| `app/api/endpoints/activities.py` (registration endpoints) | 75%+ | 🔴 Critical |
| `app/services/activity_service.py` (status logic) | 70%+ | 🟡 High |
| `app/api/dependencies/auth.py` | 60%+ | 🟡 High |
| Other services | 50%+ | 🟢 Later |

---

## ✅ Definition of Done

Phase 1 is DONE when:
- [ ] `pytest` runs without errors (even with 0 tests)
- [ ] A smoke test passes end-to-end (client → endpoint → DB → response)
- [ ] FakeRedis Lua script executes without errors

Full plan is DONE when:
- [ ] All 40+ test cases in Phases 2–8 pass
- [ ] Registration service coverage ≥ 80%
- [ ] `pytest` runs in < 10 seconds
- [ ] No tests require a running server, PostgreSQL, or real Redis
