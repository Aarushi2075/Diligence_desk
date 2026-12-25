"""An agent's limits, through the real framework and Bedrock connector, on a fake clock with no network."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from agent_framework import Agent, tool
from botocore.exceptions import ClientError, ReadTimeoutError

from adapters.bedrock import bedrock_runtime, chat_client
from adapters.sqlite_kv import SqliteKV
from diligence import budget
from diligence.agents.middleware import ModelCallPolicy, RunLog, ToolCallPolicy, repair_lists
from diligence.budget import RunBudget, RunStopped
from diligence.config_loader import load_config
from diligence.store import Repo
from tests.conftest import ROOT

CFG = load_config(ROOT / "config").budget
MODEL = "amazon.nova-lite-v1:0"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    time = monotonic

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class Runtime:
    """A bedrock-runtime client that raises the scripted errors in order, then always calls the `note` tool."""

    def __init__(self, clock: Clock, *errors: str | Exception) -> None:
        self.clock, self.errors = clock, list(errors)
        self.starts: list[float] = []
        self.requests: list[dict] = []

    def converse(self, **request):
        self.starts.append(self.clock.now)
        self.requests.append(request)
        if self.errors:
            error = self.errors.pop(0)
            raise ClientError({"Error": {"Code": error}}, "Converse") if isinstance(error, str) else error
        call = {"toolUse": {"toolUseId": f"t{len(self.starts)}", "name": "note", "input": {}}}
        return {
            "output": {"message": {"role": "assistant", "content": [call]}},
            "stopReason": "tool_use",
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


class Notes:
    """A task that is finished after a given number of tool calls."""

    def __init__(self, wanted: int, call_seconds: float = 0, clock: Clock | None = None) -> None:
        self.wanted, self.made = wanted, 0
        self.call_seconds, self.clock = call_seconds, clock

    @property
    def finished(self) -> bool:
        return self.made >= self.wanted

    def required_tool(self) -> str | None:
        return None

    def note(self) -> str:
        self.made += 1
        if self.clock:
            self.clock.now += self.call_seconds
        return "ok"


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(budget, "time", c)
    monkeypatch.setattr(budget, "asyncio", SimpleNamespace(sleep=c.sleep))
    return c


@pytest.fixture
def allowance():
    return Repo(SqliteKV(":memory:"), None).reserve_model_call


def run_agent(runtime: Runtime, limits: RunBudget, task: Notes) -> RunLog:
    log = RunLog(publish=lambda: None)
    agent = Agent(
        chat_client(runtime, MODEL, CFG.per_run.max_model_calls),
        "Take notes.",
        tools=[tool(task.note, name="note", description="Take a note.", approval_mode="never_require")],
        default_options={"temperature": 0, "max_tokens": 100},
        middleware=[ModelCallPolicy(limits, log, task, "test"), ToolCallPolicy(limits, log, task)],
    )
    asyncio.run(agent.run("Go."))
    return log


def test_the_loop_ends_as_soon_as_the_task_is_finished(clock):
    runtime, limits = Runtime(clock), RunBudget(CFG, MODEL)
    log = run_agent(runtime, limits, Notes(3))
    assert (limits.usage.model_calls, limits.usage.tool_calls) == (3, 3)
    assert (limits.usage.input_tokens, limits.usage.output_tokens) == (30, 15)
    assert [entry["kind"] for entry in log.entries] == ["model"] * 3
    first = runtime.requests[0]
    assert first["modelId"] == MODEL and first["inferenceConfig"] == {"maxTokens": 100, "temperature": 0}
    assert first["toolConfig"]["toolChoice"] == {"any": {}}


def test_lists_written_as_text_or_without_brackets_are_repaired():
    schema = {"properties": {"items": {"type": "array"}, "words": {"type": "string"}}}
    for given in ('[{"a": 1}]', '{"a": 1}', {"a": 1}, ['{"a": 1}']):
        assert repair_lists({"items": given, "words": "[x"}, schema) == {"items": [{"a": 1}], "words": "[x"}
    assert repair_lists({"items": "DOC01"}, schema) == {"items": ["DOC01"]}
    assert repair_lists({"items": None}, schema) == {"items": []}
    assert repair_lists(None, schema) == {}


def test_concurrent_runs_together_stay_within_the_quota_in_any_minute(clock, allowance):
    runtime = Runtime(clock)
    for _ in range(CFG.concurrency["max_concurrent_runs"]):
        run_agent(runtime, RunBudget(CFG, MODEL, allowance), Notes(CFG.per_run.max_model_calls))
    busiest = max(sum(t <= u <= t + 60 for u in runtime.starts) for t in runtime.starts)
    assert busiest <= 10


def test_a_typical_run_does_not_wait_and_a_full_one_waits_about_a_minute(clock, allowance):
    runtime, limits = Runtime(clock), RunBudget(CFG, MODEL, allowance)
    run_agent(runtime, limits, Notes(CFG.model_pacing.requests_per_minute))
    assert clock.sleeps == []
    run_agent(runtime, limits, Notes(CFG.per_run.max_model_calls - CFG.model_pacing.requests_per_minute))
    assert 60 <= sum(clock.sleeps) <= 62


def test_calls_resume_together_one_minute_after_the_first_call(clock, allowance):
    runtime = Runtime(clock)
    run_agent(runtime, RunBudget(CFG, MODEL, allowance), Notes(12, call_seconds=3, clock=clock))
    first = runtime.starts[0]
    assert [t - first for t in runtime.starts[:9]] == [3 * i for i in range(9)]  # no gap added between calls
    assert [t - first for t in runtime.starts[9:]] == [61, 64, 67]
    assert clock.sleeps == [61 - 27]


def test_a_model_without_a_quota_is_not_paced(clock):
    run_agent(Runtime(clock), RunBudget(CFG, MODEL), Notes(CFG.per_run.max_model_calls))
    assert clock.sleeps == []


def test_throttling_waits_long_enough_for_the_quota_and_every_attempt_counts(clock):
    limits = RunBudget(CFG, MODEL)
    run_agent(Runtime(clock, "ThrottlingException", "ThrottlingException"), limits, Notes(1))
    assert clock.sleeps == [20, 40]
    assert limits.usage.model_calls == 3


def test_a_reply_the_model_could_not_form_is_retried_with_some_variation(clock):
    runtime = Runtime(clock, "ModelErrorException")
    run_agent(runtime, RunBudget(CFG, MODEL), Notes(1))
    assert [r["inferenceConfig"]["temperature"] for r in runtime.requests] == [0, 0.5]


@pytest.mark.parametrize(
    ("error", "attempts", "code"),
    [
        ("ThrottlingException", CFG.model_pacing.max_attempts, "MODEL_ThrottlingException"),
        ("ServiceUnavailableException", CFG.model_pacing.max_attempts, "MODEL_ServiceUnavailableException"),
        ("AccessDeniedException", 1, "MODEL_AccessDeniedException"),
        ("ValidationException", 1, "MODEL_ValidationException"),
        (ReadTimeoutError(endpoint_url="x"), 1, "MODEL_ReadTimeoutError"),
    ],
)
def test_model_errors_stop_the_run_after_bounded_attempts(clock, error, attempts, code):
    runtime = Runtime(clock, *[error] * 10)
    with pytest.raises(RunStopped) as stopped:
        run_agent(runtime, RunBudget(CFG, MODEL), Notes(1))
    assert stopped.value.code == code and len(runtime.starts) == attempts


def test_a_wait_past_the_deadline_ends_the_run_without_sleeping(clock):
    limits = RunBudget(CFG, MODEL)
    clock.now += CFG.time["worker_soft_stop_seconds"] - 10
    with pytest.raises(RunStopped, match="SOFT_DEADLINE"):
        run_agent(Runtime(clock, "ThrottlingException"), limits, Notes(1))
    assert clock.sleeps == []


@pytest.mark.parametrize(
    ("field", "used", "code"),
    [
        ("model_calls", CFG.per_run.max_model_calls - 1, "BUDGET_MODEL_CALLS"),
        ("input_tokens", CFG.per_run.max_input_tokens - 9, "BUDGET_INPUT_TOKENS"),
        ("output_tokens", CFG.per_run.max_output_tokens - 5, "BUDGET_OUTPUT_TOKENS"),
        ("tool_calls", CFG.per_run.max_tool_calls - 1, "BUDGET_TOOL_CALLS"),
    ],
)
def test_no_limit_can_be_passed_by_an_agent_that_keeps_going(clock, field, used, code):
    limits = RunBudget(CFG, MODEL)
    setattr(limits.usage, field, used)
    with pytest.raises(RunStopped, match=code):
        run_agent(Runtime(clock), limits, Notes(100))
    assert limits.exhausted


def test_bedrock_is_called_in_sydney_without_hidden_retries():
    meta = bedrock_runtime().meta
    assert meta.region_name == "ap-southeast-2" and meta.config.retries["total_max_attempts"] == 1


@pytest.mark.parametrize(("model_id", "usd"), [(MODEL, "0.007560"), ("unpriced", None)])
def test_cost_uses_the_rates_of_the_model_that_ran(model_id, usd):
    limits = RunBudget(CFG, model_id)
    limits.record_call(80_000, 10_000)
    assert limits.cost()["usd"] == usd and limits.cost()["model_id"] == model_id
