"""AWS Lambda entry point for the asynchronous worker."""

from __future__ import annotations

import os
from functools import cache
from typing import Any

from common.logs import configure_logging, get_logger
from common.runtime import Runtime, build_runtime
from common.settings import load_settings
from worker.jobs import dispatch

configure_logging()
log = get_logger("worker.handler")


@cache
def _runtime() -> Runtime:
    return build_runtime(load_settings())


# In Lambda, load the agent and PDF libraries and connect during initialisation, not inside the first job.
if "AWS_LAMBDA_FUNCTION_NAME" in os.environ:
    import pdfplumber  # noqa: F401

    import diligence.workflow  # noqa: F401

    _runtime()


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    log.info(
        "worker.invoked",
        job_name=str(event.get("job"))[:20],
        remaining_ms=context.get_remaining_time_in_millis(),
    )
    return dispatch(_runtime(), event)
