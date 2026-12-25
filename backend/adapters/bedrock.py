"""Amazon Bedrock in Sydney, through the Microsoft Agent Framework connector."""

from __future__ import annotations

from typing import Any

import boto3
from agent_framework_bedrock import BedrockChatClient
from botocore.config import Config

from common.settings import REGION


def bedrock_runtime() -> Any:
    # One attempt per request: a hidden SDK retry would escape the run's budget and the per-minute quota.
    config = Config(retries={"total_max_attempts": 1, "mode": "standard"}, read_timeout=90, connect_timeout=10)
    return boto3.client("bedrock-runtime", region_name=REGION, config=config)


def chat_client(runtime: Any, model_id: str, max_model_calls: int) -> BedrockChatClient:
    """`runtime` is a bedrock-runtime client, or the offline stand-in for one."""
    return BedrockChatClient(
        client=runtime,
        model=model_id,
        function_invocation_configuration={
            # The run budget ends the loop first. These keep the framework's own lower limits from cutting in.
            "max_iterations": max_model_calls + 1,
            "max_consecutive_errors_per_request": max_model_calls,
            "allow_concurrent_invocation": False,
        },
    )
