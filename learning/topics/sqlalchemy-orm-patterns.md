# Topic: SQLAlchemy ORM Patterns

## Summary
Advanced SQLAlchemy/SQLModel patterns for relationships, cascades, lazy loading, and performance optimization. Covers the multi-layer architecture of ORM operations and how they interact with database constraints.

## Key Learnings

### CASCADE Deletes: The Two-Layer Architecture

SQLAlchemy applications have **two independent cascade mechanisms** that must both be configured:

#### Layer 1: Database-Level CASCADE
Defined in the FK constraint:
```python
session_volunteer_id: int = Field(
    sa_column=Column(
        Integer,
        ForeignKey("session_volunteers.id", ondelete="CASCADE"),
        nullable=False
    )
)
```

This tells **PostgreSQL**: "When a parent row is deleted, automatically delete child rows."

#### Layer 2: ORM-Level CASCADE
Defined in the Relationship:
```python
scan_logs: list["VolunteerScanLog"] = Relationship(
    back_populates="session_volunteer",
    sa_relationship_kwargs={
        "cascade": "all, delete-orphan",
        "passive_deletes": True
    }
)
```

This tells **SQLAlchemy**: "When I delete a parent object, propagate the delete to children (or trust the DB to do it)."

### The `passive_deletes=True` Pattern

**What it does:**
- Tells SQLAlchemy not to load unloaded children just to delete them
- SQLAlchemy trusts the DB CASCADE to handle child deletion
- More efficient — avoids unnecessary SELECT queries before DELETE

**When to use:**
- When you have `ON DELETE CASCADE` at the database level
- When child objects don't need Python-level deletion hooks
- When performance matters (large cascades)

**Example:**
```python
# With passive_deletes=True
await session.delete(volunteer)  # One DELETE query
await session.commit()
# PostgreSQL CASCADE handles the rest

# Without passive_deletes (default behavior)
await session.delete(volunteer)
# SQLAlchemy: SELECT all scan_logs for this volunteer
# SQLAlchemy: DELETE each scan_log individually
# SQLAlchemy: DELETE the volunteer
# Many more queries!
```

### The NOT NULL FK Cascade Gotcha ⚠️

**The Problem:**
SQLAlchemy's default behavior when deleting a parent is to **SET NULL** on child foreign keys. If the FK is NOT NULL, this crashes.

**Example that crashes:**
```python
# Model
class VolunteerScanLog(SQLModel, table=True):
    session_volunteer_id: int = Field(  # NOT NULL
        foreign_key="session_volunteers.id"
    )

class SessionVolunteer(SQLModel, table=True):
    # Missing cascade config!
    scan_logs: list["VolunteerScanLog"] = Relationship(back_populates="session_volunteer")

# Service
await session.delete(volunteer)  # ❌ Tries to SET NULL → crash!
```

**Error:**
```
NotNullViolationError: null value in column "session_volunteer_id" violates not-null constraint
```

**The Fix:**
Add `cascade="all, delete-orphan"` to the parent relationship:
```python
class SessionVolunteer(SQLModel, table=True):
    scan_logs: list["VolunteerScanLog"] = Relationship(
        back_populates="session_volunteer",
        sa_relationship_kwargs={"cascade": "all, delete-orphan", "passive_deletes": True}
    )
```

### Cascade Options Explained

| Cascade Option | What It Does |
|----------------|--------------|
| `"all"` | Propagate all operations (save, update, delete, merge, expunge, refresh) |
| `"delete"` | Propagate delete only |
| `"delete-orphan"` | Delete child when removed from parent's collection |
| `"all, delete-orphan"` | Most common: full cascade + orphan cleanup |
| `"save-update"` | Propagate add/update only (default behavior) |

**Most common pattern for NOT NULL FKs:**
```python
sa_relationship_kwargs={
    "cascade": "all, delete-orphan",
    "passive_deletes": True
}
```

### Relationship Back-Populates Patterns

#### One-to-Many with CASCADE
```python
# Parent
class SessionVolunteer(SQLModel, table=True):
    scan_logs: list["VolunteerScanLog"] = Relationship(
        back_populates="session_volunteer",
        sa_relationship_kwargs={"cascade": "all, delete-orphan", "passive_deletes": True}
    )

# Child
class VolunteerScanLog(SQLModel, table=True):
    session_volunteer_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("session_volunteers.id", ondelete="CASCADE"),
            nullable=False
        )
    )
    session_volunteer: "SessionVolunteer" = Relationship(back_populates="scan_logs")
```

#### One-to-One with CASCADE
```python
# Parent
class AttendanceCheck(SQLModel, table=True):
    volunteer_scan_log: Optional["VolunteerScanLog"] = Relationship(
        back_populates="attendance_check",
        sa_relationship_kwargs={"cascade": "all, delete-orphan", "passive_deletes": True}
    )

# Child (has unique FK)
class VolunteerScanLog(SQLModel, table=True):
    attendance_check_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("attendance_checks.id", ondelete="CASCADE"),
            unique=True,  # Makes it one-to-one
            nullable=False
        )
    )
    attendance_check: "AttendanceCheck" = Relationship(back_populates="volunteer_scan_log")
```

## Code Patterns

### Pattern: Full Cascade Configuration Checklist

When you have a parent-child relationship with NOT NULL FK:

**1. Define FK with CASCADE (child model):**
```python
parent_id: int = Field(
    sa_column=Column(
        Integer,
        ForeignKey("parents.id", ondelete="CASCADE"),
        nullable=False
    )
)
```

**2. Define relationship on child:**
```python
parent: "Parent" = Relationship(back_populates="children")
```

**3. Define relationship on parent with cascade:**
```python
children: list["Child"] = Relationship(
    back_populates="parent",
    sa_relationship_kwargs={
        "cascade": "all, delete-orphan",
        "passive_deletes": True
    }
)
```

**4. Manually write migration for FK CASCADE:**
```python
def upgrade() -> None:
    op.drop_constraint('children_parent_id_fkey', 'children', type_='foreignkey')
    op.create_foreign_key(
        'children_parent_id_fkey',
        'children', 'parents',
        ['parent_id'], ['id'],
        ondelete='CASCADE'
    )
```

### Pattern: Eager Loading with Cascade

When you need to load related data before delete (for logging, events, etc.):

```python
from sqlalchemy.orm import selectinload

# Load volunteer with all scan logs
stmt = (
    select(SessionVolunteer)
    .options(selectinload(SessionVolunteer.scan_logs))
    .where(SessionVolunteer.id == volunteer_id)
)
volunteer = (await session.exec(stmt)).first()

# Now scan_logs are loaded in memory
# Even with passive_deletes, these will be available for event handlers
await session.delete(volunteer)
await session.commit()
```

## Common Mistakes

### ❌ Mistake 1: Only Setting DB CASCADE
```python
# Only has ondelete="CASCADE" in FK
session_volunteer_id: int = Field(
    sa_column=Column(Integer, ForeignKey("session_volunteers.id", ondelete="CASCADE"))
)

# Missing cascade on parent relationship!
scan_logs: list["VolunteerScanLog"] = Relationship(back_populates="session_volunteer")
```

**Result:** NotNullViolationError when deleting parent

### ❌ Mistake 2: Only Setting ORM CASCADE
```python
# Has cascade in relationship
scan_logs: list["VolunteerScanLog"] = Relationship(
    back_populates="session_volunteer",
    sa_relationship_kwargs={"cascade": "all, delete-orphan"}
)

# But FK has no CASCADE!
session_volunteer_id: int = Field(foreign_key="session_volunteers.id")
```

**Problem:** Works in app code but manual SQL or admin tools can create orphaned records

### ❌ Mistake 3: Trusting Alembic Autogenerate for CASCADE
```python
# Added ondelete="CASCADE" to model
ForeignKey("table.id", ondelete="CASCADE")

# Ran alembic revision --autogenerate
# Autogenerate produces EMPTY migration!
```

**Fix:** Manually write the migration to drop/recreate FK with CASCADE

### ❌ Mistake 4: Using CASCADE on Nullable FKs Without delete-orphan
```python
# Optional relationship
parent_id: Optional[int] = Field(foreign_key="parents.id", nullable=True)

# Only has "delete" cascade
children: list["Child"] = Relationship(
    back_populates="parent",
    sa_relationship_kwargs={"cascade": "delete"}
)
```

**Problem:** If you remove child from `parent.children` list, it won't be deleted (orphan). Need `delete-orphan`.

## Critical Insights

### Insight: CASCADE is About Data Lifecycle

**The Realization:**
CASCADE configuration isn't just about preventing errors — it's about **defining data ownership and lifecycle**.

When `VolunteerScanLog` has NOT NULL FK to `SessionVolunteer`, you're declaring: "Scan logs cannot exist without their volunteer." CASCADE enforces this rule at both the code and database level.

**Why It Matters:**
- Prevents orphaned data
- Makes data relationships explicit
- Ensures referential integrity at all layers
- Documents business rules in code

**Rule of Thumb:**
- NOT NULL FK → Child depends on parent → Use CASCADE
- Nullable FK → Child can exist independently → Use SET NULL or restrict

### Insight: passive_deletes is About Trust

**The Realization:**
`passive_deletes=True` is SQLAlchemy saying: "I trust the database to handle this correctly. I won't micromanage."

Without it, SQLAlchemy is paranoid — loading every child just to explicitly delete it, even though the DB CASCADE would handle it.

With it, SQLAlchemy is efficient — delegates to PostgreSQL, one DELETE query, done.

**Trade-off:**
- More efficient ✅
- Less Python-level control ❌
- Can't trigger SQLAlchemy ORM events on unloaded children ❌

### Insight: Alembic's Cascade Blindness is By Design

**The Problem:**
Alembic autogenerate doesn't detect FK cascade changes because it's a **structural diff tool**, not a **constraint options diff tool**.

It compares: tables, columns, column types, nullability, indexes.
It ignores: FK cascade rules, check constraints (sometimes), triggers, etc.

**Why It Matters:**
You must **always review** autogenerated migrations and add manual steps for:
- CASCADE changes
- Enum value changes
- Complex index modifications
- Data migrations

**Best Practice:**
```bash
# Never blindly trust autogenerate
alembic revision --autogenerate -m "description"
# Always manually review and edit the migration file
# Add manual steps for constraint changes
alembic upgrade head
```

## Resources

- [SQLAlchemy Cascade Docs](https://docs.sqlalchemy.org/en/14/orm/cascades.html)
- [SQLModel Relationships Guide](https://sqlmodel.tiangolo.com/tutorial/relationship-attributes/)
- [Alembic Autogenerate Limitations](https://alembic.sqlalchemy.org/en/latest/autogenerate.html#what-does-autogenerate-detect-and-what-does-it-not-detect)

## Date Last Updated
2026-03-04
