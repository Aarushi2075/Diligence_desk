"""The FastAPI application: access control, request logging and the routers."""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from api.auth import LOCAL_HEADER, Unauthenticated, authenticate
from api.errors import error_response, install_error_handlers
from api.routes import cases, documents, reviews, runs, session
from common.logs import get_logger, log_context
from common.runtime import Runtime

log = get_logger("api")

# The only routes reachable without a session. Everything else, including unknown paths, is refused with 401.
PUBLIC_ROUTES = frozenset({("GET", "/health"), ("POST", "/session/cognito")})
# Never mounted in the cloud: signed-URL stand-ins for S3, and the API docs.
LOCAL_ROUTES = frozenset(
    {("POST", "/local/upload"), ("GET", "/local/blob"), ("GET", "/docs"), ("GET", "/openapi.json")}
)


def create_app(rt: Runtime) -> FastAPI:
    settings = rt.settings
    app = FastAPI(
        title="Diligence Desk API",
        version=settings.version,
        docs_url="/docs" if settings.is_local else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.is_local else None,
    )
    app.state.runtime = rt
    open_routes = PUBLIC_ROUTES | LOCAL_ROUTES if settings.is_local else PUBLIC_ROUTES

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        """Refuse by default: a route added later is private unless it is listed as public."""
        started = time.perf_counter()
        lambda_context = request.scope.get("aws.context")
        request_id = getattr(lambda_context, "aws_request_id", None) or uuid.uuid4().hex
        request.state.request_id = request_id
        with log_context(request_id=request_id):
            try:
                if (request.method, request.url.path) not in open_routes:
                    request.state.principal = authenticate(request, settings)
                response = await call_next(request)
            except Unauthenticated as exc:
                response = await error_response(request, exc)
            except Exception as exc:
                log.exception("request.unhandled")
                response = await error_response(request, exc)
            log.info(
                "request",
                method=request.method,
                path_template=getattr(request.scope.get("route"), "path", "unmatched"),
                status_code=response.status_code,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
        response.headers["x-request-id"] = request_id
        response.headers["cache-control"] = "no-store"
        response.headers["x-content-type-options"] = "nosniff"
        return response

    # Added after the guard so they wrap it: a refused request still carries CORS headers, which lets the browser see
    # the 401 instead of a network error.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.allowed_origin],
        allow_methods=["GET", "POST"],
        allow_headers=[
            "authorization",
            "content-type",
            "idempotency-key",
            *([LOCAL_HEADER] if settings.is_local else []),
        ],
        expose_headers=["x-request-id"],
        max_age=7200,  # the longest Chrome honours; every new URL otherwise costs an extra round trip
    )
    install_error_handlers(app)
    for module in (session, cases, documents, runs, reviews):
        app.include_router(module.router)
    if settings.storage == "local":
        from api.routes import local  # its form parser is a development dependency, not in the Lambda bundle

        app.include_router(local.router)
    return app
