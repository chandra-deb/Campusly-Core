# Common Pitfalls

Mistakes I've made and how to avoid them.

---

## 🔴 Inconsistent Route Paths (`""` vs `"/"`)

**Date:** 2025-12-04

**The Mistake:**
```python
@router.get("/", response_model=list[ActivityResponse])  # matches /activities/
async def list_activities(...):

@router.post("", response_model=ActivityResponse)  # matches /activities
async def create_activity(...):
```

**The Symptom:**
- POST `/api/activities` worked perfectly
- GET `/api/activities` returned **405 Method Not Allowed**
- Very confusing because it looked like a permission issue!

**Why It Happened:**
`""` and `"/"` create different routes. The GET route was at `/activities/` but the client sent requests to `/activities`. FastAPI found the POST route (path matched) but rejected the GET method.

**The Fix:**
```python
@router.get("")   # Both use ""
@router.post("")  # Both use ""
```

**Lesson:** 
- When changing route paths, check ALL HTTP methods on that resource
- Use `""` consistently for collection routes (modern convention)
- The 405 error means "found the path but wrong method" — check for path inconsistency

---

## 🔴 Splitting Related Operations into Separate Transactions

**Date:** 2025-11-30

**The Mistake:**
```python
await session.commit()  # Commit withdrawal
await promote_from_waitlist(...)  # Separate commit for promotion
```

**Why It's Bad:**
If server crashes between commits, you have inconsistent state (withdrawn but no promotion).

**The Fix:**
Keep related operations in the same transaction:
```python
session.add(withdrawal)
await promote_from_waitlist(session, ...)  # Don't commit internally
await session.commit()  # Single atomic commit
```

**Lesson:** Always ask: "If the server crashes RIGHT HERE, is the database in a valid state?"

---

## 🟡 Duplicate Database Queries

**Date:** 2025-11-30

**The Mistake:**
Counted waitlist entries in step 8, then counted again in the else branch instead of reusing the variable.

**The Fix:**
Store the result and reuse it.

**Lesson:** Before writing a query, check if you already have the data.

---

## 🔴 Using `session.exec()` with `selectinload()` (Eager Loading)

**Date:** 2026-02-07

**The Mistake:**
```python
stmt = select(ActivityRegistration).options(
    selectinload(ActivityRegistration.activity)
)
result = await session.exec(stmt)
registrations = result.all()

# Later...
activity = reg.activity  # 💥 AttributeError: activity
```

**The Symptom:**
- `AttributeError: activity` thrown from `sqlalchemy/engine/_py_row.py`
- The traceback shows `_key_not_found` — meaning it's looking for a column, not a relationship
- Query itself runs fine with no error

**Why It Happened:**
`session.exec()` (SQLModel) returns `Row` objects — lightweight tuples with only column data. `session.execute().scalars()` (SQLAlchemy) returns proper ORM model instances with relationships attached.

When you use `selectinload()`, SQLAlchemy executes an extra query to fetch the related data. But `session.exec()` wraps results in `Row` objects that can't hold relationship data. The eager-loaded data is fetched and then **silently discarded**.

**The Fix:**
```python
result = await session.execute(stmt)  # Not session.exec()
registrations = result.scalars().all()  # .scalars() extracts model instances
```

**The Meta-Mistake:**
First fix only patched the first query that crashed. The method had 3 queries all using the same wrong pattern. After restarting, the second query hit the same error. **When fixing a pattern bug, audit the entire method/file for all instances.**

**Lesson:**
- Any query with `.options(selectinload(...))` → MUST use `session.execute().scalars()`
- `session.exec()` is fine for simple column-only queries
- When you fix a pattern bug, grep for ALL occurrences, don't just fix the crash site
