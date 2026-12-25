"""Wire settings to adapters: SQLite, files, threads and the fake model locally; DynamoDB, S3, Lambda and Bedrock in
the cloud."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from adapters.blobs import BlobStore, LocalBlobStore, S3BlobStore
from adapters.dynamo_kv import DynamoKV
from adapters.invoker import Invoker, LambdaInvoker, LocalInvoker
from adapters.kv import KVTable
from adapters.sqlite_kv import SqliteKV
from common.logs import get_logger
from common.settings import Settings
from diligence.config_loader import LoadedConfig, load_config
from diligence.store import Repo

log = get_logger(__name__)


@dataclass
class Runtime:
    settings: Settings
    cfg: LoadedConfig
    repo: Repo
    model_factory: Callable[[], Any]  # returns a bedrock-runtime client or its offline stand-in
    invoker: Invoker = field(init=False)  # set by build_runtime: the local invoker needs the runtime itself


def _local_signing_key(settings: Settings) -> bytes:
    if settings.local_signing_key:
        return settings.local_signing_key.encode()
    path = settings.local_dir / ".signing_key"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text().strip().encode()


def _storage(settings: Settings) -> tuple[KVTable, BlobStore]:
    if settings.storage == "aws":
        return DynamoKV(settings.table_name), S3BlobStore(settings.data_bucket)
    return (
        SqliteKV(settings.local_dir / "dd.sqlite"),
        LocalBlobStore(settings.local_dir / "blobs", _local_signing_key(settings), settings.local_api_base),
    )


def _create_model(settings: Settings) -> Any:
    # Imported on first use: the API builds a runtime too and must not load the agent framework.
    if settings.model_mode == "fake":
        from adapters.fake_bedrock import FakeBedrock

        return FakeBedrock()
    from adapters.bedrock import bedrock_runtime

    return bedrock_runtime()


def build_runtime(
    settings: Settings, *, model_factory: Callable[[], Any] | None = None, synchronous: bool = False
) -> Runtime:
    """`model_factory` replaces the configured model in tests; `synchronous` runs local jobs in the caller's thread."""
    rt = Runtime(
        settings=settings,
        cfg=load_config(settings.config_dir),
        repo=Repo(*_storage(settings)),
        model_factory=model_factory or (lambda: _create_model(settings)),
    )
    if settings.storage == "aws":
        rt.invoker = LambdaInvoker(settings.worker_function)
    else:
        from worker.jobs import dispatch

        rt.invoker = LocalInvoker(lambda payload: dispatch(rt, payload), synchronous=synchronous)
    log.info("runtime.ready", env=settings.env, storage=settings.storage, model_mode=settings.model_mode)
    return rt
