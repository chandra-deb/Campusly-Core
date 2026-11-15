"""Writing tests reuse the global disposable PostgreSQL and auth fixtures.

Import registers tables even before I1 model-discovery integration. Race tests
must seed committed rows separately and use independent engine connections;
db_session uses an outer rollback transaction and is not a concurrency fixture.
"""
import app.models.writing  # noqa: F401
