"""Middleware that keeps an agent inside the run's limits, whatever the model decides to do."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable, Sequence
from itertools import count
from typing import Any, Protocol

from agent_framework import (
    ChatContext,
    ChatMiddleware,
    FunctionInvocationContext,
    FunctionMiddleware,
    Message,
    MiddlewareTermination,
)
from botocore.exceptions import ClientError

from common.logs import get_logger
from diligence.budget import RunBudget, RunStopped
from diligence.models import now_iso

log = get_logger(__name__)

RETRYABLE = frozenset(
    {
        "ThrottlingException",
        "ServiceUnavailableException",
        "ModelNotReadyException",
        "InternalServerException",
        "ModelErrorException",  # the model failed to produce a usable reply
    }
)


RETRY_TEMPERATURE = 0.5
UNUSABLE = {"error": "This call could not be used."}


class AgentTask(Protocol):
    """The state behind an agent's tools, which decides what may happen next and when the work is done."""

    @property
    def finished(self) -> bool: ...

    def required_tool(self) -> str | None:
        """The tool the model must call this turn, or None to let it choose."""


class RunLog:
    """What the agents did, for the analyst's live view. Holds tool names and locations, never content."""

    def __init__(self, publish: Callable[[], None]) -> None:
        self.entries: list[dict[str, Any]] = []
        self.publish = publish

    def add(self, kind: str, **details: Any) -> None:
        self.entries.append({"at": now_iso(), "kind": kind, **details})


def estimate_tokens(messages: Sequence[Message], options: dict[str, Any]) -> int:
    """A deliberately high estimate (about 4 characters a token), used to reserve budget before a call."""
    size = len(str(options.get("instructions") or ""))
    size += sum(len(json.dumps(m.to_dict(), default=str)) for m in messages)
    size += sum(len(json.dumps(t.parameters())) + len(t.description) for t in options.get("tools") or [])
    return size // 4 + 50


class ModelCallPolicy(ChatMiddleware):
    """Applies quota, budget and retries to every model request."""

    def __init__(self, budget: RunBudget, run_log: RunLog, task: AgentTask, purpose: str) -> None:
        self._budget = budget
        self._log = run_log
        self._task = task
        self._purpose = purpose

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        options = dict(context.options or {})
        choice = {"mode": "required"}  # a turn without a tool call would do nothing
        if name := self._task.required_tool():
            choice["required_function_name"] = name
        estimated = estimate_tokens(context.messages, options)
        for attempt in count(1):
            await self._budget.wait_for_quota(self._log.publish)
            max_tokens = self._budget.reserve_call(estimated, options["max_tokens"])
            context.options = {**options, "tool_choice": choice, "max_tokens": max_tokens}
            started = time.perf_counter()
            try:
                await call_next()
                break
            except Exception as exc:
                code = exc.response["Error"]["Code"] if isinstance(exc, ClientError) else type(exc).__name__
                log.error("model.call.error", purpose=self._purpose, error_code=code)
                if code not in RETRYABLE or attempt >= self._budget.cfg.model_pacing.max_attempts:
                    raise RunStopped(f"MODEL_{code}") from exc
                if code == "ModelErrorException":
                    options["temperature"] = RETRY_TEMPERATURE  # at 0 the model would fail in the same way again
                await self._budget.back_off(attempt, throttled=code == "ThrottlingException")
        usage = context.result.usage_details or {}
        used = {
            "input_tokens": usage.get("input_token_count") or 0,
            "output_tokens": usage.get("output_token_count") or 0,
        }
        self._budget.record_call(**used)
        self._log.add("model", purpose=self._purpose, **used)
        duration = round((time.perf_counter() - started) * 1000)
        log.info("model.call", purpose=self._purpose, duration_ms=duration, **used)


def _decoded(value: Any) -> Any:
    """Small models often write a list or an object as JSON text."""
    try:
        return json.loads(value) if isinstance(value, str) and value.lstrip()[:1] in ("[", "{") else value
    except ValueError:
        return value


def repair_lists(arguments: Any, schema: dict[str, Any]) -> dict[str, Any]:
    """Arguments with real lists where the tool expects them. Each tool still checks every item."""
    repaired = dict(arguments or {})
    for name, value in repaired.items():
        if schema.get("properties", {}).get(name, {}).get("type") == "array":
            value = _decoded(value)
            items = value if isinstance(value, list) else [] if value is None else [value]
            repaired[name] = [_decoded(item) for item in items]
    return repaired


class ToolCallPolicy(FunctionMiddleware):
    """Counts tool calls, repairs their arguments and ends the agent's loop once its task is finished."""

    def __init__(self, budget: RunBudget, run_log: RunLog, task: AgentTask) -> None:
        self._budget = budget
        self._log = run_log
        self._task = task

    async def process(self, context: FunctionInvocationContext, call_next: Callable[[], Awaitable[None]]) -> None:
        self._budget.count_tool_call()
        context.arguments = repair_lists(context.arguments, context.function.parameters())
        try:
            await call_next()
        except Exception as exc:
            outcome = "INVALID_ARGUMENTS" if isinstance(exc, TypeError) else "ERROR"
            self._log.add("tool", tool_name=context.function.name, locator={}, outcome=outcome)
            log.warning("tool.error", tool_name=context.function.name, error_code=type(exc).__name__)
            if self._task.finished:
                raise MiddlewareTermination(result=UNUSABLE) from exc
            raise
        finally:
            self._log.publish()
        if self._task.finished:
            raise MiddlewareTermination(result=context.result)
