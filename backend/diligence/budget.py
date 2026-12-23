"""Limits for one run: model calls, tokens, tool calls, time and the account's per-minute request quota."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

from agent_framework import MiddlewareFailure

from common.logs import get_logger
from diligence.config_loader import Budget, ModelRates

log = get_logger(__name__)

READ_ALLOWANCE_TOKENS = 8000  # the most one more round of reading adds to the conversation


class RunStopped(MiddlewareFailure):
    """Ends the run early. The framework never turns a MiddlewareFailure into a tool result, so no agent can
    carry on past it."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Usage:
    model_calls: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class RunBudget:
    def __init__(self, cfg: Budget, model_id: str, call_allowance: Callable[[int, int], int] | None = None) -> None:
        """`call_allowance(now_ms, per_minute)` returns the milliseconds to wait before the next request. It is
        shared by every concurrent run; None means the model has no request quota."""
        self.cfg = cfg
        self.model_id = model_id
        self.usage = Usage()
        self.exhausted = False
        self._call_allowance = call_allowance
        self._started = time.monotonic()
        self._last_call_tokens = 0

    def check_time(self, upcoming_wait: float = 0) -> None:
        if time.monotonic() - self._started + upcoming_wait >= self.cfg.time["worker_soft_stop_seconds"]:
            raise RunStopped("SOFT_DEADLINE")

    async def _wait(self, seconds: float) -> None:
        self.check_time(seconds)  # stop now rather than sleep past the deadline and lose the partial result
        await asyncio.sleep(seconds)

    async def wait_for_quota(self, on_wait: Callable[[], None]) -> None:
        if self._call_allowance is None:
            return
        per_minute = self.cfg.model_pacing.requests_per_minute
        while (wait_ms := self._call_allowance(int(time.time() * 1000), per_minute)) > 0:
            on_wait()
            await self._wait(wait_ms / 1000)

    async def back_off(self, failed_attempts: int, throttled: bool) -> None:
        pacing = self.cfg.model_pacing
        base = pacing.throttle_backoff_seconds if throttled else pacing.error_backoff_seconds
        await self._wait(base * 2 ** (failed_attempts - 1))

    def reserve_call(self, estimated_input: int, wanted_output: int) -> int:
        """Count one model call and return the output tokens it may use."""
        self.check_time()
        limits, used = self.cfg.per_run, self.usage
        if used.model_calls >= limits.max_model_calls:
            self._exhaust("MODEL_CALLS")
        if used.input_tokens + estimated_input > limits.max_input_tokens:
            self._exhaust("INPUT_TOKENS")
        if used.output_tokens >= limits.max_output_tokens:
            self._exhaust("OUTPUT_TOKENS")
        used.model_calls += 1
        return min(wanted_output, limits.max_output_tokens - used.output_tokens)

    def record_call(self, input_tokens: int, output_tokens: int) -> None:
        self.usage.input_tokens += input_tokens
        self.usage.output_tokens += output_tokens
        self._last_call_tokens = input_tokens + output_tokens

    def count_tool_call(self) -> None:
        if self.usage.tool_calls >= self.cfg.per_run.max_tool_calls:
            self._exhaust("TOOL_CALLS")
        self.usage.tool_calls += 1

    def can_afford(self, calls: int, output_tokens: int) -> bool:
        """True if this conversation can go on for `calls` more calls without running out."""
        limits, used = self.cfg.per_run, self.usage
        next_input = self._last_call_tokens + READ_ALLOWANCE_TOKENS
        return (
            used.model_calls + calls <= limits.max_model_calls
            and used.input_tokens + calls * next_input <= limits.max_input_tokens
            and used.output_tokens + output_tokens <= limits.max_output_tokens
        )

    def _exhaust(self, limit: str) -> None:
        self.exhausted = True
        log.warning("budget.exhausted", which=limit, **asdict(self.usage))
        raise RunStopped(f"BUDGET_{limit}")

    def cost(self) -> dict[str, Any]:
        pricing = self.cfg.pricing
        rates = pricing.models.get(self.model_id) or ModelRates()
        usd = None
        if rates.input_usd_per_million is not None and rates.output_usd_per_million is not None:
            usd = (
                self.usage.input_tokens * rates.input_usd_per_million
                + self.usage.output_tokens * rates.output_usd_per_million
            ) / Decimal(1_000_000)
        return {
            "model_id": self.model_id,
            "region": pricing.region,
            "rate_date": rates.rate_date,
            "input_tokens": self.usage.input_tokens,
            "output_tokens": self.usage.output_tokens,
            "usd": None if usd is None else str(usd.quantize(Decimal("0.000001"))),
            "status": "cost unavailable (rates not configured)" if usd is None else "estimate",
        }
