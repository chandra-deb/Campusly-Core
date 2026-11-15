"""Writing-scoped privacy boundary, including dependency/auth failures."""
from contextvars import ContextVar
from datetime import datetime, timezone
import logging

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.routing import APIRoute
from starlette.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.exceptions import CAMSException

_writing_request = ContextVar("writing_request", default=False)


class _WritingSQLFilter(logging.Filter):
    def filter(self, record):
        return not (_writing_request.get() and record.name.startswith("sqlalchemy."))


_sql_filter = _WritingSQLFilter()


def install_writing_sql_log_filter():
    # Logger filters are not inherited. Engine emits on this child (including
    # auth queries); root handlers cover named engines and application handlers.
    logging.getLogger("sqlalchemy.engine.Engine").addFilter(_sql_filter)
    for name in list(logging.Logger.manager.loggerDict):
        if name.startswith("sqlalchemy."):
            logging.getLogger(name).addFilter(_sql_filter)
    for handler in logging.getLogger().handlers:
        handler.addFilter(_sql_filter)


def _error(status, code, message):
    return JSONResponse(status_code=status, content={"error": {
        413: "Request Too Large", 500: "Internal Server Error", 503: "Service Unavailable",
    }.get(status, "Writing Error"), "message": message, "details": {"code": code}})


class WritingRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request):
            install_writing_sql_log_filter()
            token = _writing_request.set(True)
            try:
                # Stream with a strict cap rather than first loading arbitrary
                # JSON into memory. Cache for FastAPI's normal body parser.
                size = 0
                chunks = []
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > 256 * 1024:
                        response = _error(413, "TEXT_TOO_LONG", "Request body is too large.")
                        break
                    chunks.append(chunk)
                else:
                    request._body = b"".join(chunks)
                    response = await original(request)
            except RequestValidationError as exc:
                response = JSONResponse(status_code=422, content={"detail": [
                    {"loc": list(e["loc"]), "type": e["type"],
                     "msg": "Invalid request value"} for e in exc.errors()]})
            except (SQLAlchemyError, ResponseValidationError):
                # Do not log exception text, traceback, SQL or bound parameters.
                logging.getLogger(__name__).error("Writing request failed: WRITING_INTERNAL_ERROR")
                response = _error(500, "WRITING_INTERNAL_ERROR", "Writing request could not be completed.")
            except HTTPException as exc:
                if exc.status_code == 503 and isinstance(exc.detail, dict) and exc.detail.get("code") == "WRITING_DISABLED":
                    response = _error(503, "WRITING_DISABLED", "Writing is currently disabled.")
                else:
                    response = JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers)
            except CAMSException as exc:
                from app.exceptions import (AuthenticationError, AuthorizationError,
                    ConflictError, NotFoundError, ValidationError)
                status, label = next(((s, label) for cls, s, label in (
                    (AuthenticationError, 401, "Authentication Error"),
                    (AuthorizationError, 403, "Authorization Error"),
                    (NotFoundError, 404, "Not Found"),
                    (ConflictError, 409, "Conflict Error"),
                    (ValidationError, 400, "Validation Error")) if isinstance(exc, cls)),
                    (500, "Internal Server Error"))
                response = JSONResponse(status_code=status, content=jsonable_encoder({"error": label,
                    "message": exc.message, "details": exc.details}, custom_encoder={
                        datetime: lambda value: value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")}))
            except Exception:
                logging.getLogger(__name__).error("Writing request failed: WRITING_INTERNAL_ERROR")
                response = _error(500, "WRITING_INTERNAL_ERROR", "Writing request could not be completed.")
            finally:
                _writing_request.reset(token)
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return handler
