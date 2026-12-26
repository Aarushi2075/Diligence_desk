"""Both Lambda functions start with production settings, in a fresh process and without calling AWS."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from tests.conftest import ROOT

PRODUCTION = {
    "AWS_LAMBDA_FUNCTION_NAME": "test",
    "DD_ENV": "prod",
    "DD_MODEL_MODE": "bedrock",
    "DD_STORAGE": "aws",
    "DD_TABLE_NAME": "table",
    "DD_DATA_BUCKET": "bucket",
    "DD_WORKER_FUNCTION": "worker",
    "DD_ALLOWED_ORIGIN": "https://app.example",
}
SESSION_KEY = {"DD_SESSION_KEY": "k" * 48}


def _start(code: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    inherited = {k: v for k, v in os.environ.items() if not k.startswith(("DD_", "AWS_"))}
    path = os.pathsep.join([str(ROOT / "backend"), str(ROOT)])
    return subprocess.run(
        [sys.executable, "-c", code],
        env={**inherited, "PYTHONPATH": path, **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_the_api_starts_without_loading_the_agent_framework():
    r = _start("import sys, api.handler; print('agent_framework' in sys.modules)", PRODUCTION | SESSION_KEY)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "False"


def test_the_worker_starts_without_the_session_key_and_loads_the_workflow():
    r = _start("import sys, worker.handler; print('diligence.workflow' in sys.modules)", PRODUCTION)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "True"


@pytest.mark.parametrize("change", [{"DD_MODEL_ID": "au.anthropic.claude-haiku-5-5"}, {"DD_MODEL_MODE": "fake"}])
def test_the_worker_refuses_any_other_model(change):
    r = _start("import worker.handler", PRODUCTION | change)
    assert r.returncode != 0 and "ConfigError" in r.stderr
