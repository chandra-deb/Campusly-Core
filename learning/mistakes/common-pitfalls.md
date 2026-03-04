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
---

## 🔴 Foreign Key CASCADE Not Applied Despite Being in Models

**Date:** 2026-03-03

**The Mistake:**
```python
# Model definition (CORRECT):
session_volunteer_id: int = Field(
    sa_column=Column(
        Integer,
        ForeignKey("session_volunteers.id", ondelete="CASCADE"),
        nullable=False
    )
)

# But in database: FK constraint doesn't have CASCADE behavior!
```

**The Symptom:**
```
NotNullViolationError: null value in column "session_volunteer_id" 
of relation "volunteer_scan_logs" violates not-null constraint
```

When trying to delete a volunteer or attendance window, the database tried to SET NULL on the foreign key instead of cascading the delete.

**Why It Happened:**
- The model correctly defined `ondelete="CASCADE"`
- The initial migration specified `ondelete='CASCADE'`
- But somehow the actual database constraints didn't have it applied
- **Models define desired state, database has actual state — they can drift!**

**Root Cause:**
Could be from:
- Migration bugs in earlier versions
- Manual database changes
- Migration rollbacks that didn't fully revert
- Database recreation without running all migrations properly

**The Fix:**
Created manual migration to drop and re-add FK constraints:
```python
# Drop existing constraint
op.drop_constraint('volunteer_scan_logs_session_volunteer_id_fkey', 
                   'volunteer_scan_logs', type_='foreignkey')

# Re-add with CASCADE
op.create_foreign_key('volunteer_scan_logs_session_volunteer_id_fkey',
                      'volunteer_scan_logs', 'session_volunteers',
                      ['session_volunteer_id'], ['id'], 
                      ondelete='CASCADE')
```

**Important Discovery:**
Alembic's `--autogenerate` **CANNOT detect changes to FK constraint options** like `ondelete`. It can detect:
- ✅ New/removed tables, columns, indexes
- ✅ New/removed foreign keys
- ❌ Changes to existing FK behavior (ondelete, onupdate)

**Lesson:**
- Always test delete operations in development to verify cascade behavior
- When writing initial migrations, double-check FK constraints were applied
- Use `\d+ table_name` in psql to inspect actual constraint definitions
- Don't assume model definitions match database reality
- Some schema changes require manual migrations — autogenerate has limits
- For FK constraint changes, you MUST write manual migrations

---

## 🔴 Missing ORM-Level CASCADE on Relationships (Two-Layer Cascade)

**Date:** 2026-03-04

**The Mistake:**
```python
# ❌ INCOMPLETE — Only has DB-level CASCADE
class SessionVolunteer(SQLModel, table=True):
    # DB-level CASCADE is configured...
    # (in VolunteerScanLog.session_volunteer_id FK definition)
    
    # But ORM relationship has NO cascade config!
    scan_logs: list["VolunteerScanLog"] = Relationship(
        back_populates="session_volunteer"
    )
```

**The Symptom:**
Same `NotNullViolationError` as above, even AFTER fixing the DB-level CASCADE:
```
NotNullViolationError: null value in column "session_volunteer_id" 
of relation "volunteer_scan_logs" violates not-null constraint
```

**Why It Happened:**
CASCADE deletes require **two independent layers**:

1. **Database CASCADE** (`ondelete="CASCADE"` in FK constraint)
2. **ORM CASCADE** (`cascade="all, delete-orphan"` in Relationship)

Without ORM cascade, SQLAlchemy's default behavior when deleting a parent is:
1. Load any related children (or try to SET NULL if not loaded)
2. SET NULL on child foreign keys
3. Delete the parent

This crashes when the FK is NOT NULL!

**The Fix:**
Add cascade configuration to the parent's Relationship:
```python
class SessionVolunteer(SQLModel, table=True):
    scan_logs: list["VolunteerScanLog"] = Relationship(
        back_populates="session_volunteer",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",  # Delete children when parent deleted
            "passive_deletes": True            # Trust DB CASCADE, don't load children
        }
    )
```

**Why Both Layers Are Needed:**

| Layer | Purpose | Applied When |
|-------|---------|--------------|
| **DB CASCADE** | PostgreSQL deletes children when parent is deleted | Always (safety net) |
| **ORM CASCADE** | SQLAlchemy knows to delete/trust DB instead of SET NULL | When using `session.delete()` |

Without ORM cascade → SQLAlchemy tries to SET NULL → crash
Without DB cascade → Works in code, but manual SQL can orphan records

**The Complete Pattern:**
```python
# CHILD model - define FK with CASCADE
class VolunteerScanLog(SQLModel, table=True):
    session_volunteer_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("session_volunteers.id", ondelete="CASCADE"),
            nullable=False
        )
    )
    session_volunteer: "SessionVolunteer" = Relationship(back_populates="scan_logs")

# PARENT model - define relationship with CASCADE
class SessionVolunteer(SQLModel, table=True):
    scan_logs: list["VolunteerScanLog"] = Relationship(
        back_populates="session_volunteer",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "passive_deletes": True
        }
    )
```

**Benefits of `passive_deletes=True`:**
- More efficient (1 DELETE query instead of many)
- SQLAlchemy doesn't load children just to delete them
- Trusts PostgreSQL to handle the cascade
- Critical for performance with large cascades

**Lesson:**
- NOT NULL foreign keys **require** ORM cascade configuration
- Always configure cascade on BOTH the FK (DB) and Relationship (ORM)
- Use `passive_deletes=True` for efficiency when you have DB CASCADE
- The rule: If FK is NOT NULL → parent relationship needs `cascade="all, delete-orphan"`
- Test deletes end-to-end to verify both layers work together