"""Suppress SQL and bound values for privacy-sensitive request scopes."""

from contextlib import contextmanager
from contextvars import ContextVar
import logging

_private_sql = ContextVar("private_sql", default=False)


class _PrivateSQLFilter(logging.Filter):
    def filter(self, record):
        return not (_private_sql.get() and record.name.startswith("sqlalchemy."))


_sql_filter = _PrivateSQLFilter()


@contextmanager
def private_sql():
    # Logger filters are not inherited. Engine emits on this child (including
    # auth queries); root handlers cover named engines and application handlers.
    logging.getLogger("sqlalchemy.engine.Engine").addFilter(_sql_filter)
    for name in list(logging.Logger.manager.loggerDict):
        if name.startswith("sqlalchemy."):
            logging.getLogger(name).addFilter(_sql_filter)
    for handler in logging.getLogger().handlers:
        handler.addFilter(_sql_filter)
    token = _private_sql.set(True)
    try:
        yield
    finally:
        _private_sql.reset(token)
