# LDR-0005: Two-Layer CASCADE for NOT NULL Foreign Keys

## Date
2026-03-04

## Status
Accepted

## Context
The system has audit/tracking tables (`VolunteerScanLog`) that reference parent entities via NOT NULL foreign keys:
- `session_volunteer_id` → `SessionVolunteer`
- `attendance_check_id` → `AttendanceCheck`  
- `window_id` → `AttendanceWindow`

When presidents delete volunteers or attendance windows, these child records must be deleted to maintain referential integrity. However, the initial implementation only configured CASCADE at one layer, leading to `NotNullViolationError` crashes.

**The Problem:**
```python
# Service code
await session.delete(volunteer)  # President removes a volunteer
await session.commit()

# Error:
# NotNullViolationError: null value in column "session_volunteer_id" 
# of relation "volunteer_scan_logs" violates not-null constraint
```

**Root Cause:**
SQLAlchemy's default behavior when deleting a parent is to SET NULL on child foreign keys. With NOT NULL constraints, this crashes.

**Constraints:**
- Scan logs are audit data with no independent lifecycle — they must be deleted when parent is deleted
- Must work at all layers: ORM code, raw SQL, admin tools
- Must be efficient for large cascades (hundreds of scan logs per session)
- Must preserve data integrity at all times

## Decision
We will implement **two-layer CASCADE** for all NOT NULL foreign keys that represent parent-child ownership relationships:

1. **Database-level CASCADE** — Configure `ON DELETE CASCADE` on FK constraints
2. **ORM-level CASCADE** — Configure `cascade="all, delete-orphan", passive_deletes=True` on parent relationships

## Why (Reasoning)

### Why Two Layers?

| Scenario | ORM Cascade | DB Cascade | Result |
|----------|-------------|------------|--------|
| Only ORM | ✅ | ❌ | Works in app code, but raw SQL or admin tools can create orphans |
| Only DB | ❌ | ✅ | **Crashes** when ORM tries to SET NULL before DELETE |
| Both | ✅ | ✅ | Correct behavior at all layers ✓ |

### Alternatives Considered

**Alternative 1: Use nullable FKs with SET NULL**
```python
session_volunteer_id: Optional[int] = Field(...)  # Nullable
```

**Rejected because:**
- Scan logs have no meaning without their parent — they're not independent entities
- Nullable FKs would allow orphaned audit data (violates business rules)
- Would complicate queries (need to filter out `WHERE session_volunteer_id IS NOT NULL`)
- Doesn't reflect the true relationship: scan logs *depend on* their parent

**Alternative 2: Soft Deletes (is_deleted flag)**
```python
class SessionVolunteer(SQLModel, table=True):
    is_deleted: bool = Field(default=False)
```

**Rejected because:**
- Adds complexity: all queries must filter `WHERE NOT is_deleted`
- Database grows unbounded (deleted records never cleaned up)
- Doesn't fully solve the problem (what if volunteer removes themselves from org?)
- Over-engineering for our use case — we don't need audit of deleted volunteers

**Alternative 3: Manual Deletion in Service Layer**
```python
# Manual approach
async def delete_volunteer(...):
    # Manually delete scan logs
    await session.exec(delete(VolunteerScanLog).where(...))
    # Then delete volunteer
    await session.delete(volunteer)
```

**Rejected because:**
- Error-prone: easy to forget to delete related records
- Violates DRY: every delete operation needs manual cleanup code
- Doesn't scale: as we add more relationships, complexity grows
- Less efficient: multiple queries instead of CASCADE
- Doesn't handle raw SQL or admin operations

### Why passive_deletes=True?

Without `passive_deletes`:
```python
# SQLAlchemy loads all children before delete
scan_logs = await session.exec(select(VolunteerScanLog).where(...))  # Extra query
for log in scan_logs:
    await session.delete(log)  # N delete queries
await session.delete(volunteer)  # Finally delete parent
# Total: 1 + N + 1 queries
```

With `passive_deletes`:
```python
# SQLAlchemy trusts the DB CASCADE
await session.delete(volunteer)  # One DELETE query
# PostgreSQL CASCADE handles children automatically
# Total: 1 query
```

**Benefits:**
- **Performance:** 1 query instead of N+2 queries
- **Efficiency:** No unnecessary data loading
- **Correctness:** Delegates to PostgreSQL, which is optimized for this
- **Simplicity:** Less code, fewer bugs

**Trade-off:**
- SQLAlchemy won't trigger ORM-level events for unloaded children
- For our use case (audit logs), this is acceptable — we don't need Python callbacks on scan log deletion

## How (Implementation)

### 1. Child Model — Define FK with CASCADE
```python
class VolunteerScanLog(SQLModel, table=True):
    session_volunteer_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("session_volunteers.id", ondelete="CASCADE"),
            nullable=False,
            index=True
        ),
        description="Volunteer who performed the verification"
    )
    
    # Relationship back to parent (no cascade needed on child side)
    session_volunteer: "SessionVolunteer" = Relationship(back_populates="scan_logs")
```

### 2. Parent Model — Define Relationship with CASCADE
```python
class SessionVolunteer(SQLModel, table=True):
    scan_logs: list["VolunteerScanLog"] = Relationship(
        back_populates="session_volunteer",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "passive_deletes": True
        }
    )
```

### 3. Manual Migration for FK CASCADE
**Critical:** Alembic autogenerate **cannot detect** FK cascade changes. Must write manually:

```python
def upgrade() -> None:
    # Drop existing FK constraint (without CASCADE)
    op.drop_constraint(
        'volunteer_scan_logs_session_volunteer_id_fkey',
        'volunteer_scan_logs',
        type_='foreignkey'
    )
    
    # Re-add FK constraint with CASCADE
    op.create_foreign_key(
        'volunteer_scan_logs_session_volunteer_id_fkey',
        'volunteer_scan_logs',
        'session_volunteers',
        ['session_volunteer_id'],
        ['id'],
        ondelete='CASCADE'
    )
```

### 4. Service Layer — Simple Delete
```python
@staticmethod
async def remove_volunteer(session: AsyncSession, session_id: int, student_id: int):
    volunteer = await session.get(SessionVolunteer, volunteer_id)
    if not volunteer:
        raise NotFoundError("Volunteer assignment not found")
    
    # Cascade handles scan_logs automatically
    await session.delete(volunteer)
    await session.commit()
    
    return RemoveVolunteerResponse(message="Volunteer removed")
```

### The Complete Cascade Flow

When `session.delete(volunteer)` is called:

1. **SQLAlchemy ORM Layer:**
   - Sees `scan_logs` relationship
   - Sees `passive_deletes=True`
   - Skips loading unloaded children (optimization)
   - Generates: `DELETE FROM session_volunteers WHERE id = ?`

2. **PostgreSQL Database Layer:**
   - Receives DELETE command
   - FK constraint `volunteer_scan_logs_session_volunteer_id_fkey` has `ON DELETE CASCADE`
   - Automatically deletes: `DELETE FROM volunteer_scan_logs WHERE session_volunteer_id = ?`
   - Returns success

3. **Result:**
   - One transaction
   - One DELETE query from app
   - Automatic child cleanup via DB CASCADE
   - Atomic operation (all or nothing)

## Consequences

### Positive Outcomes ✅
- **Presidents can delete volunteers** who have already performed scans
- **Presidents can delete attendance windows** after attendance is marked
- **Referential integrity maintained** at all layers
- **Performance optimized** — efficient cascade deletes
- **Code simplicity** — service layer doesn't need manual cleanup
- **Future-proof** — works with raw SQL, admin tools, database migrations

### Trade-offs ❌
- **Lost history:** Deleting a volunteer removes all their scan logs (audit trail lost)
  - **Mitigation:** This is acceptable because scan logs are tied to attendance_checks, which remain. The scan log just tracks *who verified*, not *what was verified*.
- **No Python callbacks:** ORM events won't fire for cascade-deleted scan logs
  - **Mitigation:** We don't need events on scan log deletion (they're pure audit data)
- **Manual migrations required:** Alembic can't autogenerate FK CASCADE changes
  - **Mitigation:** Document the pattern, add to developer guide

### What This Enables
- Clean delete operations that "just work"
- Service layer can focus on business logic, not cleanup
- Database enforces data lifecycle rules
- Can safely use admin tools or raw SQL without corrupting data

### What This Prevents
- `NotNullViolationError` crashes on delete
- Orphaned audit records
- Manual cleanup bugs (forgetting to delete children)
- Performance issues from N+1 delete queries

## Related
- **Topic:** `learning/topics/sqlalchemy-orm-patterns.md` — Full CASCADE patterns guide
- **Mistake:** `learning/mistakes/common-pitfalls.md` — CASCADE gotchas
- **Migration:** `alembic/versions/3ab0184132a1_fix_volunteer_scan_logs_cascade_.py`
- **Models:**
  - `app/models/volunteer_scan_log.py`
  - `app/models/session_volunteer.py`
  - `app/models/attendance_check.py`
