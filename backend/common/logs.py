"""Structured, content-free application logging.

Every record is one JSON line on stdout and, in local mode, also in `.localdata/logs/app.jsonl`.

* Callers log events with keyword fields: `log.info("run.finished", status="COMPLETE")`.
* Fields whose names suggest content (text, quote, prompt, url, token, filename, ...) are withheld. Other strings are
  scrubbed of e-mails, phone numbers, URLs, bearer tokens and AWS key IDs, then truncated.
* Exception messages are scrubbed the same way; tracebacks list code locations only.
* `log_context` adds correlation IDs. The owner ID is logged only as a short salted hash.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import logging
import os
import re
import sys
import time
import traceback
from collections.abc import Iterator
from pathlib import Path
from typing import Any

SERVICE_VERSION = os.environ.get("DD_VERSION", "0.1.0")

_context: contextvars.ContextVar[dict[str, str] | None] = contextvars.ContextVar("dd_log_context", default=None)

# Matched case-insensitively as substrings, so "masked_quote" and "signed_url" are both withheld.
_WITHHELD = (
    "text",
    "quote",
    "prompt",
    "content",
    "body",
    "url",
    "token",
    "secret",
    "password",
    "authorization",
    "cookie",
    "name",
    "email",
    "phone",
    "address",
    "signature",
    "policy_b64",
    "mapping",
    "payload",
    "answer",
    "reasoning",
)
# Safe fields that would otherwise match one of the substrings above.
_ALLOWED = frozenset({"stage_name", "tool_name", "logger_name", "job_name", "input_tokens", "output_tokens"})
_MAX_LENGTH = 200
# These can log request or message content below WARNING.
_NOISY_LIBRARIES = ("agent_framework", "boto3", "botocore", "httpcore", "httpx", "pdfminer", "s3transfer", "urllib3")

_SCRUB: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "<email>"),
    (re.compile(r"https?://\S+"), "<url>"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"), "<jwt>"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer <token>"),
    (re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"), "<aws-key-id>"),
    (re.compile(r"(?<!\d)(\+?\d[\d\s().-]{7,}\d)(?!\d)"), "<number-seq>"),
]


def scrub(value: str) -> str:
    """Remove obvious PII and credential patterns from free text and truncate it."""
    for pattern, replacement in _SCRUB:
        value = pattern.sub(replacement, value)
    return value if len(value) <= _MAX_LENGTH else value[:_MAX_LENGTH] + "…"


def _is_withheld(key: str) -> bool:
    key = key.lower()
    return key not in _ALLOWED and any(s in key for s in _WITHHELD)


def _sanitize(value: Any, key: str = "", depth: int = 0) -> Any:
    if key and _is_withheld(key):
        return "<withheld>"
    if depth > 4:
        return "<depth-limit>"
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {str(k): _sanitize(v, str(k), depth + 1) for k, v in list(value.items())[:50]}
    if isinstance(value, list | tuple | set | frozenset):
        return [_sanitize(v, "", depth + 1) for v in list(value)[:50]]
    return scrub(type(value).__name__)


def _owner_ref(sub: str) -> str:
    """Short, non-reversible reference to an owner for log correlation."""
    salt = os.environ.get("DD_LOG_SALT", "dd-local")
    return hashlib.sha256(f"{salt}:{sub}".encode()).hexdigest()[:12]


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        doc: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger_name": record.name,
            "event": scrub(record.getMessage()),
            "service_version": SERVICE_VERSION,
            **(_context.get() or {}),
            **_sanitize(getattr(record, "dd_fields", {})),
        }
        if record.exc_info and record.exc_info[1] is not None:
            _, exc, tb = record.exc_info
            doc["error_type"] = type(exc).__name__
            doc["error_detail"] = scrub(str(exc))
            doc["stack"] = [f"{Path(f.filename).name}:{f.lineno} in {f.name}" for f in traceback.extract_tb(tb)][-15:]
        return json.dumps(doc, default=str, separators=(",", ":"))


class StructLogger:
    """Standard logger that takes the event's fields as keywords."""

    def __init__(self, name: str) -> None:
        self._logger = logging.getLogger(name)

    def _log(self, level: int, event: str, fields: dict[str, Any], exc_info: bool = False) -> None:
        self._logger.log(level, event, exc_info=exc_info, extra={"dd_fields": fields})

    def debug(self, event: str, **fields: Any) -> None:
        self._log(logging.DEBUG, event, fields)

    def info(self, event: str, **fields: Any) -> None:
        self._log(logging.INFO, event, fields)

    def warning(self, event: str, **fields: Any) -> None:
        self._log(logging.WARNING, event, fields)

    def error(self, event: str, **fields: Any) -> None:
        self._log(logging.ERROR, event, fields)

    def exception(self, event: str, **fields: Any) -> None:
        self._log(logging.ERROR, event, fields, exc_info=True)


def get_logger(name: str) -> StructLogger:
    return StructLogger(name)


_configured = False


def configure_logging(local_file: Path | None = None) -> None:
    """Install the JSON handler on the root logger. Idempotent; a later call may still add the local file."""
    global _configured
    root = logging.getLogger()
    root.setLevel(os.environ.get("DD_LOG_LEVEL", "INFO").upper())
    if not _configured:
        for handler in list(root.handlers):  # Lambda installs its own plain-text handler
            root.removeHandler(handler)
        stream = logging.StreamHandler(sys.stdout)
        stream.setFormatter(JsonFormatter())
        root.addHandler(stream)
        for library in _NOISY_LIBRARIES:
            logging.getLogger(library).setLevel(logging.WARNING)
        _configured = True
    if local_file:
        path = local_file.resolve()
        if any(isinstance(h, logging.FileHandler) and Path(h.baseFilename) == path for h in root.handlers):
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(path, encoding="utf-8")
        file_handler.setFormatter(JsonFormatter())
        root.addHandler(file_handler)


@contextlib.contextmanager
def log_context(**ids: str | None) -> Iterator[None]:
    """Add correlation IDs (request_id, run_id, case_id, job, owner) to every record logged inside the block."""
    context = dict(_context.get() or {})
    for key, value in ids.items():
        if value is None:
            continue
        if key == "owner":
            context["owner_ref"] = _owner_ref(value)
        else:
            context[key] = str(value)
    token = _context.set(context)
    try:
        yield
    finally:
        _context.reset(token)
