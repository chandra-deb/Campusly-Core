# 🎓 Async SQLAlchemy Lazy Loading: A Complete Tutorial

## 📋 Table of Contents
1. [The Problem We Encountered](#the-problem)
2. [Understanding the Root Cause](#root-cause)
3. [What is Lazy Loading?](#lazy-loading)
4. [Async/Await and the "Greenlet" Problem](#greenlet-problem)
5. [Loading Strategies in SQLAlchemy](#loading-strategies)
6. [When to Use Each Strategy](#when-to-use)
7. [How We Fixed It](#our-fix)
8. [Best Practices](#best-practices)
9. [Common Pitfalls](#pitfalls)

---

## 🚨 The Problem We Encountered {#the-problem}

### The Error
```
sqlalchemy.exc.MissingGreenlet: greenlet_spawn has not been called; 
can't call await_only() here. Was IO attempted in an unexpected place?
```

### The Problematic Code
```python
async def get_activity_with_details(self, activity_id: int) -> Activity | None:
    activity = await self.db.get(Activity, activity_id)
    if not activity:
        return None
    
    # ❌ THIS CAUSES THE ERROR
    activity.sessions = list(
        await self.db.execute(
            select(ActivitySession)
            .where(ActivitySession.activity_id == activity_id)
            .order_by(ActivitySession.session_number.desc())
        )
    )
    
    return activity
```

### What Happened?
We tried to **manually assign** a list to `activity.sessions` (a relationship property), which triggered SQLAlchemy's lazy loading mechanism in an async context, causing a crash.

---

## 🧠 Understanding the Root Cause {#root-cause}

### The Sequence of Events

1. **We fetched an Activity object** from the database
2. The `Activity` model has a relationship: `sessions: list[ActivitySession]`
3. **We tried to manually assign** a new list to `activity.sessions`
4. SQLAlchemy detected this and tried to **lazy-load** the existing sessions to compare
5. **In async mode**, lazy loading requires `await`, but we didn't use it
6. **Boom!** 💥 `MissingGreenlet` error

### Why Does This Happen?

SQLAlchemy needs to:
- Track what's in the relationship before we change it
- Mark old items for potential deletion
- Handle cascades and relationship synchronization

But in **async SQLAlchemy**, all database operations MUST use `await`. Lazy loading doesn't support `await` when triggered implicitly, so it fails.

---

## 🔄 What is Lazy Loading? {#lazy-loading}

### Definition
**Lazy loading** means SQLAlchemy **delays** loading related data until you actually access it.

### Example with Sync SQLAlchemy
```python
# Sync code (works fine)
activity = session.get(Activity, 1)  # Fetches only Activity

# When you access the relationship:
print(activity.sessions)  # NOW it queries ActivitySession table
# SQLAlchemy automatically runs: SELECT * FROM activity_sessions WHERE activity_id = 1
```

### The Problem in Async
```python
# Async code (BROKEN)
activity = await session.get(Activity, 1)  # Fetches only Activity

# When you access the relationship:
print(activity.sessions)  # ❌ ERROR! Can't run async query here
# SQLAlchemy needs to await but can't because you didn't await
```

---

## 🌐 Async/Await and the "Greenlet" Problem {#greenlet-problem}

### What is a Greenlet?
A **greenlet** is a lightweight thread used by async libraries to manage concurrent operations.

### The SQLAlchemy Async Architecture

```
┌─────────────────────────────────────┐
│  Your Async Code (FastAPI)         │
│  await session.get(Activity, 1)    │
└──────────────┬──────────────────────┘
               │
               ▼
┌─────────────────────────────────────┐
│  SQLAlchemy Async Session           │
│  (AsyncSession)                     │
└──────────────┬──────────────────────┘
               │
               ▼
┌─────────────────────────────────────┐
│  Greenlet Context                   │
│  (Manages async DB operations)      │
└──────────────┬──────────────────────┘
               │
               ▼
┌─────────────────────────────────────┐
│  Database Driver (aiosqlite)        │
└─────────────────────────────────────┘
```

### The Problem
When you **implicitly** access a relationship (lazy load), SQLAlchemy tries to spawn a greenlet to run an async query, but:
- You're not in an `await` context
- The greenlet isn't set up for implicit operations
- **Result:** `MissingGreenlet` error

---

## 📊 Loading Strategies in SQLAlchemy {#loading-strategies}

SQLAlchemy offers several strategies to load related data:

### 1. **Lazy Loading** (Default)
```python
# Model definition
class Activity(SQLModel, table=True):
    sessions: list[ActivitySession] = Relationship()  # Default: lazy="select"
```

**How it works:**
- Related data is loaded **only when accessed**
- Runs a separate query per access

**Pros:**
- Minimal initial query
- Good for large objects when you rarely need relationships

**Cons:**
- **N+1 query problem** (1 query for parent + N queries for children)
- **Doesn't work in async** without explicit `await`

**Use when:**
- Sync SQLAlchemy only
- You rarely access the relationship
- Memory is more important than query count

---

### 2. **Select Loading** (Eager with `selectinload`)
```python
from sqlalchemy.orm import selectinload

activity = await session.execute(
    select(Activity)
    .options(selectinload(Activity.sessions))
    .where(Activity.id == activity_id)
)
```

**How it works:**
- Runs **2 queries**:
  1. `SELECT * FROM activities WHERE id = ?`
  2. `SELECT * FROM activity_sessions WHERE activity_id IN (?)`
- Efficient for loading multiple parents with children

**Pros:**
- ✅ **Works perfectly in async**
- Avoids N+1 queries
- Efficient with multiple records

**Cons:**
- Slightly more complex query syntax
- May load more data than needed

**Use when:**
- **Async SQLAlchemy** (PREFERRED)
- Loading one or multiple records with relationships
- You need the related data most of the time

---

### 3. **Joined Loading** (Eager with `joinedload`)
```python
from sqlalchemy.orm import joinedload

activity = await session.execute(
    select(Activity)
    .options(joinedload(Activity.sessions))
    .where(Activity.id == activity_id)
)
```

**How it works:**
- Runs **1 query** with a SQL JOIN:
  ```sql
  SELECT * FROM activities 
  LEFT JOIN activity_sessions ON activities.id = activity_sessions.activity_id
  WHERE activities.id = ?
  ```

**Pros:**
- ✅ **Works in async**
- Single query
- Fast for one-to-one or small one-to-many

**Cons:**
- Can create huge result sets with many children
- Duplicates parent data for each child row
- Less efficient for large one-to-many

**Use when:**
- One-to-one relationships
- Small one-to-many (< 20 children)
- Single database query is critical

---

### 4. **Subquery Loading** (Eager with `subqueryload`)
```python
from sqlalchemy.orm import subqueryload

activity = await session.execute(
    select(Activity)
    .options(subqueryload(Activity.sessions))
    .where(Activity.id == activity_id)
)
```

**How it works:**
- Similar to `selectinload` but uses a subquery

**Use when:**
- Similar to `selectinload`
- Legacy code compatibility

---

### 5. **No Loading** (`noload` or `raiseload`)
```python
from sqlalchemy.orm import noload

activity = await session.execute(
    select(Activity)
    .options(noload(Activity.sessions))
    .where(Activity.id == activity_id)
)
```

**How it works:**
- Relationship is **never loaded**
- Accessing it returns `None` or raises an error

**Use when:**
- You're sure you don't need the relationship
- Preventing accidental lazy loads

---

## 🎯 When to Use Each Strategy {#when-to-use}

### Decision Matrix

| Scenario | Strategy | Why |
|----------|----------|-----|
| **Async SQLAlchemy** (Always) | `selectinload` or `joinedload` | Lazy loading doesn't work |
| **One-to-Many** (Activity → Sessions) | `selectinload` | Efficient for multiple children |
| **One-to-One** (User → Profile) | `joinedload` | Single JOIN is fast |
| **Many-to-Many** | `selectinload` | Handles junction tables well |
| **Optional Relationship** | Lazy (sync only) | Load only when needed |
| **Large Collections** (100+ children) | `selectinload` with `limit` | Prevents memory issues |
| **Read-only/Never accessed** | `noload` | Saves resources |

### Rule of Thumb for Async FastAPI Projects

```python
# ✅ ALWAYS DO THIS in async
activity = await session.scalar(
    select(Activity)
    .options(
        selectinload(Activity.sessions),
        selectinload(Activity.stamp_rules)
    )
    .where(Activity.id == activity_id)
)

# ❌ NEVER DO THIS in async
activity = await session.get(Activity, activity_id)
print(activity.sessions)  # Will crash or be None
```

---

## 🔧 How We Fixed It {#our-fix}

### Before (Broken)
```python
async def get_activity_with_details(self, activity_id: int) -> Activity | None:
    activity = await self.db.get(Activity, activity_id)
    if not activity:
        return None
    
    # ❌ Manual assignment triggers lazy loading
    activity.sessions = list(
        await self.db.execute(
            select(ActivitySession).where(...)
        )
    )
    
    return activity
```

### After (Fixed)
```python
from sqlalchemy.orm import selectinload

async def get_activity_with_details(self, activity_id: int) -> Activity | None:
    # ✅ Use selectinload to eagerly load relationships
    result = await self.db.execute(
        select(Activity)
        .options(
            selectinload(Activity.sessions),
            selectinload(Activity.stamp_rules)
        )
        .where(Activity.id == activity_id)
    )
    
    activity = result.scalar_one_or_none()
    
    if activity and activity.sessions:
        # ✅ Sort in Python (already loaded, no DB query)
        activity.sessions.sort(key=lambda s: s.session_number, reverse=True)
    
    return activity
```

### Why This Works

1. **`selectinload`** tells SQLAlchemy: "Load sessions NOW, don't wait"
2. SQLAlchemy runs **2 queries** efficiently:
   - Query 1: Get the Activity
   - Query 2: Get all related ActivitySessions
3. The `activity.sessions` list is **already populated**
4. **No lazy loading** is triggered later
5. We can safely sort/manipulate the list in Python

---

## ✅ Best Practices {#best-practices}

### 1. **Always Use Eager Loading in Async**
```python
# ✅ Good
select(Model).options(selectinload(Model.relationship))

# ❌ Bad (will fail or return None)
model = await session.get(Model, id)
model.relationship  # Lazy load fails
```

### 2. **Load Multiple Relationships at Once**
```python
select(Activity).options(
    selectinload(Activity.sessions),
    selectinload(Activity.stamp_rules),
    selectinload(Activity.registrations)
)
```

### 3. **Nested Relationships**
```python
# Load Activity → Sessions → Windows (2 levels deep)
select(Activity).options(
    selectinload(Activity.sessions).selectinload(ActivitySession.windows)
)
```

### 4. **Avoid Assigning to Relationship Properties**
```python
# ❌ Don't do this
activity.sessions = [session1, session2]

# ✅ Do this instead
activity.sessions.clear()
activity.sessions.extend([session1, session2])

# ✅ Or use eager loading and don't reassign
```

### 5. **Use `scalar_one_or_none()` for Single Results**
```python
activity = await session.scalar(
    select(Activity).where(Activity.id == id)
)
```

### 6. **Check if Relationship is Loaded**
```python
from sqlalchemy.orm import attributes

if attributes.instance_state(activity).loaded:
    print("Sessions are loaded")
```

---

## ⚠️ Common Pitfalls {#pitfalls}

### 1. **Forgetting to Use `options()`**
```python
# ❌ This loads Activity but NOT sessions
activity = await session.get(Activity, id)
print(activity.sessions)  # None or error
```

### 2. **Using `session.get()` Instead of `select()`**
```python
# ❌ Can't use selectinload with session.get()
activity = await session.get(Activity, id)

# ✅ Use select() with options()
activity = await session.scalar(
    select(Activity)
    .options(selectinload(Activity.sessions))
    .where(Activity.id == id)
)
```

### 3. **Mixing Sync and Async Patterns**
```python
# ❌ Sync pattern in async context
activity = await session.get(Activity, id)
for session in activity.sessions:  # Lazy load fails
    print(session)

# ✅ Async pattern
activity = await session.scalar(
    select(Activity).options(selectinload(Activity.sessions))
)
for session in activity.sessions:  # Already loaded
    print(session)
```

### 4. **Not Handling `None` Results**
```python
# ❌ Crashes if not found
activity = await session.scalar(select(Activity).where(...))
activity.sessions.sort()  # AttributeError if None

# ✅ Check first
if activity and activity.sessions:
    activity.sessions.sort()
```

### 5. **Overloading with Too Many Relationships**
```python
# ❌ Loading everything (performance hit)
select(Activity).options(
    selectinload(Activity.sessions),
    selectinload(Activity.registrations),  # 1000+ records?
    selectinload(Activity.attendance_checks),  # 5000+ records?
)

# ✅ Load only what you need
select(Activity).options(
    selectinload(Activity.sessions).options(
        limit=10  # Limit children if needed
    )
)
```

---

## 📚 Summary: The Golden Rules

### For Async SQLAlchemy:

1. ✅ **ALWAYS use eager loading** (`selectinload` or `joinedload`)
2. ✅ **Use `select()` with `options()`**, not `session.get()`
3. ✅ **Load relationships explicitly** before accessing them
4. ❌ **NEVER rely on lazy loading** in async code
5. ❌ **DON'T assign directly** to relationship properties
6. ✅ **Choose `selectinload`** for one-to-many (most common)
7. ✅ **Choose `joinedload`** for one-to-one or small collections

### Quick Reference

```python
# ✅ The Right Way (Async FastAPI)
from sqlalchemy import select
from sqlalchemy.orm import selectinload

async def get_activity_with_sessions(activity_id: int):
    activity = await session.scalar(
        select(Activity)
        .options(selectinload(Activity.sessions))
        .where(Activity.id == activity_id)
    )
    
    if not activity:
        return None
    
    # Sessions are already loaded - safe to use
    return activity
```

---

## 🎓 Learning Resources

- [SQLAlchemy Async ORM Documentation](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html)
- [Relationship Loading Techniques](https://docs.sqlalchemy.org/en/20/orm/loading_relationships.html)
- [FastAPI with Async SQLAlchemy](https://fastapi.tiangolo.com/tutorial/sql-databases/#async-sql-databases)

---

**Remember:** In async SQLAlchemy, **explicit is better than implicit**. Always load relationships explicitly with eager loading strategies! 🚀
