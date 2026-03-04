# Curiosity List
Things I want to understand better.

## To Explore

### Database & Performance

**CASCADE Internals (Added 2026-03-03)**
- How does PostgreSQL handle CASCADE deletes internally?
- What's the performance impact of CASCADE on large tables with millions of rows?
- Are there cases where CASCADE is dangerous or should be avoided?
- Does CASCADE lock tables? For how long?

**Database Constraint Verification (Added 2026-03-03)**
- Is there a tool to verify all database constraints match SQLModel/SQLAlchemy models?
- How can I programmatically compare actual DB schema vs. model definitions?
- Can Alembic be extended to detect FK constraint option changes?

**Migration Strategies (Added 2026-03-03)**
- How do you safely migrate large production tables with millions of rows?
- What's the proper way to handle data migrations vs schema migrations?
- Should we always test migrations on staging before production?
- How do companies do zero-downtime migrations?

**Referential Integrity Strategies (Added 2026-03-03)**
- When should you use CASCADE vs RESTRICT vs SET NULL vs SET DEFAULT?
- Are there alternatives to CASCADE for maintaining audit trails?
- How do other databases (MySQL, SQLite) handle cascade differently than PostgreSQL?
- What are the trade-offs between soft delete vs hard delete with CASCADE?

**SQLAlchemy ORM Cascade Patterns (Added 2026-03-04)**
- Could we use `@event.listens_for` to track deletions even with `passive_deletes=True`?
- Can we write custom Alembic compare functions to auto-detect FK cascade changes?
- What's the exact difference between `cascade="all"` vs `cascade="all, delete-orphan"` vs `cascade="delete"`?
- How would we implement soft deletes (is_deleted flag) instead of CASCADE? Trade-offs?
- Can we test migrations in CI/CD to catch cascade issues before production?
- What happens if you set `passive_deletes=True` but forget `ondelete="CASCADE"` at DB level?
- Are there SQLAlchemy profiling tools to see when passive_deletes actually saves queries?

### Still Want to Deep Dive
- APScheduler job persistence and crash recovery
- Database connection pooling in async SQLAlchemy
- When to use Redis vs PostgreSQL for caching
- How JWT refresh token rotation works in practice
