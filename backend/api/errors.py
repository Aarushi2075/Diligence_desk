"""One error envelope for every failure: `{"error": {"code", "message", "request_id"}}`."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from api.auth import Unauthenticated
from common.logs import get_logger
from diligence.store import Conflict, LimitExceeded, NotFound

log = get_logger("api")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _as_api_error(exc: Exception) -> ApiError:
    match exc:
        case ApiError():
            return exc
        case Unauthenticated():
            return ApiError(401, "UNAUTHENTICATED", "Sign in again.")
        case NotFound():
            return ApiError(404, "NOT_FOUND", "Not found.")
        case Conflict():
            return ApiError(409, exc.code, exc.message)
        case LimitExceeded():
            return ApiError(429, exc.code, exc.message)
        case RequestValidationError():
            fields = sorted({".".join(str(part) for part in e["loc"][1:]) for e in exc.errors()})
            return ApiError(422, "INVALID_PAYLOAD", f"Invalid request: {', '.join(fields)[:200]}")
        case HTTPException(status_code=404):
            return ApiError(404, "NOT_FOUND", "Not found.")
        case HTTPException(status_code=405):
            return ApiError(405, "METHOD_NOT_ALLOWED", "Request not allowed.")
        case HTTPException():
            return ApiError(exc.status_code, "HTTP_ERROR", "Request not allowed.")
        case _:
            return ApiError(500, "INTERNAL", "An internal error occurred.")


async def error_response(request: Request, exc: Exception) -> JSONResponse:
    error = _as_api_error(exc)
    log.info("request.error", error_code=error.code, status_code=error.status)
    body = {"code": error.code, "message": error.message, "request_id": request.state.request_id}
    return JSONResponse({"error": body}, status_code=error.status)


def install_error_handlers(app: FastAPI) -> None:
    """Anything not listed here reaches the middleware, which logs it and answers 500."""
    for exception in (
        ApiError,
        Unauthenticated,
        NotFound,
        Conflict,
        LimitExceeded,
        RequestValidationError,
        HTTPException,
    ):
        app.add_exception_handler(exception, error_response)
