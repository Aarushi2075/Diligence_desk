"""Start worker jobs asynchronously: a background thread locally, a Lambda event in the cloud."""

from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Protocol

import boto3

from common.settings import REGION


class Invoker(Protocol):
    def invoke(self, payload: dict[str, Any]) -> None: ...


class LocalInvoker:
    """Runs jobs on a background thread, or in the caller's thread when `synchronous` (tests and seeding)."""

    def __init__(self, handler: Callable[[dict[str, Any]], Any], *, synchronous: bool) -> None:
        self._handler = handler
        self._synchronous = synchronous
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="dd-worker")

    def invoke(self, payload: dict[str, Any]) -> None:
        body = json.loads(json.dumps(payload))  # the same serialisation boundary as Lambda
        if self._synchronous:
            self._handler(body)
        else:
            self._pool.submit(self._handler, body)


class LambdaInvoker:
    def __init__(self, function_name: str) -> None:
        self._function = function_name
        self._client = boto3.client("lambda", region_name=REGION)

    def invoke(self, payload: dict[str, Any]) -> None:
        response = self._client.invoke(
            FunctionName=self._function, InvocationType="Event", Payload=json.dumps(payload).encode()
        )
        if response["StatusCode"] != 202:
            raise RuntimeError("asynchronous invoke not accepted")
