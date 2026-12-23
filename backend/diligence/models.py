"""Domain enums and small helpers shared by the API and the worker."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from enum import StrEnum


class RunStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETE = "COMPLETE"
    INCOMPLETE = "INCOMPLETE"
    FAILED = "FAILED"


TERMINAL_RUN = {RunStatus.COMPLETE, RunStatus.INCOMPLETE, RunStatus.FAILED}


class Gate(StrEnum):
    PASS = "PASS"  # noqa: S105 - gate outcome, not a credential
    FLAG = "FLAG"
    FAIL = "FAIL"


class Disposition(StrEnum):
    PENDING = "PENDING"
    REQUEST_EVIDENCE = "REQUEST_EVIDENCE"
    ESCALATE = "ESCALATE"
    DECLINE = "DECLINE"
    CLEAR_FOR_NEXT_STAGE = "CLEAR_FOR_NEXT_STAGE"


class Verdict(StrEnum):
    SUPPORTED = "SUPPORTED"
    CONTRADICTED = "CONTRADICTED"
    PARTIALLY_SUPPORTED = "PARTIALLY_SUPPORTED"
    CONFLICTING = "CONFLICTING"
    UNVERIFIED = "UNVERIFIED"


class ReviewStatus(StrEnum):
    OPEN = "OPEN"
    CONFIRMED = "CONFIRMED"
    DISPUTED = "DISPUTED"
    EVIDENCE_REQUESTED = "EVIDENCE_REQUESTED"
    ESCALATED = "ESCALATED"


class ReviewAction(StrEnum):
    CONFIRM = "CONFIRM"
    DISPUTE = "DISPUTE"
    REQUEST_EVIDENCE = "REQUEST_EVIDENCE"
    ESCALATE = "ESCALATE"


ACTION_TO_STATUS = {
    ReviewAction.CONFIRM: ReviewStatus.CONFIRMED,
    ReviewAction.DISPUTE: ReviewStatus.DISPUTED,
    ReviewAction.REQUEST_EVIDENCE: ReviewStatus.EVIDENCE_REQUESTED,
    ReviewAction.ESCALATE: ReviewStatus.ESCALATED,
}
# Only a confirmed review is resolved. A dispute requires re-evaluation or a new run.
RESOLVED_REVIEW = {ReviewStatus.CONFIRMED}


class DocStatus(StrEnum):
    UPLOADED = "UPLOADED"
    PARSED = "PARSED"
    FAILED = "FAILED"
    DUPLICATE = "DUPLICATE"


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def now_epoch() -> int:
    return int(time.time())


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def utc_day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")
