"""Entry points: AWS Lambda (Mangum) and the local Uvicorn factory."""

from __future__ import annotations

import os
from functools import cache
from typing import Any

from fastapi import FastAPI
from mangum import Mangum

from api.app import create_app
from common.logs import configure_logging
from common.runtime import build_runtime
from common.settings import load_settings

configure_logging()


def local_app() -> FastAPI:
    """Uvicorn factory for `make dev`."""
    settings = load_settings()
    if settings.env != "local":
        raise RuntimeError("local_app is only for DD_ENV=local")
    configure_logging(local_file=settings.local_dir / "logs" / "app.jsonl")
    return create_app(build_runtime(settings.validate_auth()))


@cache
def _lambda_app() -> Mangum:
    return Mangum(create_app(build_runtime(load_settings().validate_auth())), lifespan="off")


# In Lambda, build the app while the function initialises, so the first request does not wait for it.
if "AWS_LAMBDA_FUNCTION_NAME" in os.environ:
    _lambda_app()


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return _lambda_app()(event, context)
