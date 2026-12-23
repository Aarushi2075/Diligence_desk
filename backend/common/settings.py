"""Runtime settings from `DD_*` environment variables, validated fail-closed."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_ID = "amazon.nova-lite-v1:0"
REGION = "ap-southeast-2"


class ConfigError(RuntimeError):
    """Runtime configuration is invalid; production must not start."""


@dataclass(frozen=True)
class Settings:
    """Each field is read from `DD_<FIELD>`, for example `worker_function` from DD_WORKER_FUNCTION."""

    env: str = "local"  # local | test | prod
    model_mode: str = "fake"  # fake | bedrock
    model_id: str = MODEL_ID
    storage: str = "local"  # local | aws
    local_dir: Path = REPO_ROOT / ".localdata"
    table_name: str = ""
    data_bucket: str = ""
    worker_function: str = ""
    session_key: str = field(default="", repr=False)  # reaches the API only, and is never printed
    allowed_origin: str = "http://127.0.0.1:5173"
    local_api_base: str = "http://127.0.0.1:8000"
    local_signing_key: str = field(default="", repr=False)
    kill_switch: bool = False
    config_dir: Path = REPO_ROOT / "config"
    version: str = "0.1.0"

    @property
    def is_local(self) -> bool:
        return self.env in ("local", "test")

    @property
    def auth_configured(self) -> bool:
        return len(self.session_key) >= 32

    def validate(self) -> Settings:
        if self.env not in ("local", "test", "prod"):
            raise ConfigError(f"DD_ENV must be local, test or prod (got {self.env!r})")
        if self.model_mode not in ("fake", "bedrock"):
            raise ConfigError("DD_MODEL_MODE must be fake or bedrock")
        if self.storage not in ("local", "aws"):
            raise ConfigError("DD_STORAGE must be local or aws")
        if self.storage == "aws" and not (self.table_name and self.data_bucket):
            raise ConfigError("DD_STORAGE=aws requires DD_TABLE_NAME and DD_DATA_BUCKET")
        if self.env == "prod":
            self._validate_prod()
        return self

    def _validate_prod(self) -> None:
        if self.model_mode != "bedrock":  # mock mode must never produce a real case report
            raise ConfigError("prod requires DD_MODEL_MODE=bedrock")
        if self.storage != "aws":
            raise ConfigError("prod requires DD_STORAGE=aws")
        if not (self.worker_function and self.allowed_origin):
            raise ConfigError("prod requires DD_WORKER_FUNCTION and DD_ALLOWED_ORIGIN")
        if self.model_id != MODEL_ID:  # no other model and no inference profile, which could leave the region
            raise ConfigError(f"DD_MODEL_ID must be {MODEL_ID}")

    def validate_auth(self) -> Settings:
        """Checked by the API only, because the worker never receives the session key."""
        if self.env == "prod" and not self.auth_configured:
            raise ConfigError("prod API requires DD_SESSION_KEY of at least 32 characters")
        return self


def _parse(raw: str, default: object) -> object:
    if isinstance(default, bool):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(default, Path):
        return Path(raw)
    return raw


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    source = os.environ if env is None else env
    values = {
        f.name: _parse(source[variable], f.default)
        for f in fields(Settings)
        if (variable := f"DD_{f.name.upper()}") in source
    }
    return Settings(**values).validate()
