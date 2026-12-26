"""Request and response contracts (exported to OpenAPI and generated TypeScript types)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


# Docstrings here would appear in the exported OpenAPI document, so the notes are comments.
class Open(BaseModel):  # a stored record, passed on with all its fields
    model_config = ConfigDict(extra="allow")


class _RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Health(BaseModel):
    status: Literal["ok"]
    version: str


class SessionOut(BaseModel):
    access_token: str
    expires_in: int


class CaseCreate(_RequestBody):
    name: str = Field(min_length=1, max_length=120)


class CaseSummary(Open):
    case_id: str
    name: str
    created_at: str
    latest_run_id: str | None = None
    latest_status: str | None = None
    latest_gate: str | None = None
    latest_disposition: str | None = None


class CaseList(BaseModel):
    cases: list[CaseSummary]


class UploadFile(_RequestBody):
    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(max_length=100)
    size: int = Field(gt=0)


class UploadRequest(_RequestBody):
    files: list[UploadFile] = Field(min_length=1, max_length=20)


class UploadTicket(BaseModel):
    upload_id: str
    filename: str
    url: str
    fields: dict[str, str]
    max_bytes: int
    expires_at: str


class UploadTickets(BaseModel):
    uploads: list[UploadTicket]


class CompleteRequest(_RequestBody):
    upload_ids: list[str] = Field(min_length=1, max_length=20)


class DocumentOut(Open):
    doc_key: str
    doc_id: str | None = None
    filename: str
    status: str
    size: int | None = None
    sha256: str | None = None
    page_count: int | None = None
    row_count: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    duplicate_of: str | None = None
    conflict: bool = False
    warnings: list[dict[str, Any]] = []


class Receipt(BaseModel):
    receipts: list[DocumentOut]


class InventoryItem(BaseModel):
    doc_id: str
    title: str
    expected_pages: int | None = None


class Completeness(BaseModel):
    listed: int
    supplied: int
    missing: list[InventoryItem]
    unlisted: list[str]
    conflicts: list[str]
    failed: int
    parsing: int
    inventory_status: str


class DocumentsOut(BaseModel):
    case_name: str
    documents: list[DocumentOut]
    inventory: list[InventoryItem]
    completeness: Completeness


class RunOut(Open):
    run_id: str
    status: str
    created_at: str
    stage: str | None = None
    gate: str | None = None
    disposition: str = "PENDING"
    model_mode: str
    model_id: str
    version: int


class RunList(BaseModel):
    runs: list[RunOut]


class RunDetail(BaseModel):
    case_name: str
    arr_gap_limit_pct: str | None = None  # only when the run used the current policy
    run: RunOut
    findings: list[Open]
    evidence: list[Open]
    reviews: list[Open]
    interrupted: bool = False


class EvidenceOut(BaseModel):
    evidence: Open
    url: str
    url_expires_in: int
    content_type: str
    filename: str


class DecisionRequest(_RequestBody):
    action: Literal["CONFIRM", "DISPUTE", "REQUEST_EVIDENCE", "ESCALATE"]
    reason: str = Field(default="", max_length=2000)
    expected_version: int = Field(ge=1)


class DispositionRequest(_RequestBody):
    disposition: Literal["REQUEST_EVIDENCE", "ESCALATE", "DECLINE", "CLEAR_FOR_NEXT_STAGE"]
    reason: str = Field(default="", max_length=2000)
    expected_version: int = Field(ge=1)


class ReviewList(BaseModel):
    reviews: list[Open]


class AuditPage(BaseModel):
    events: list[Open]
    next_cursor: str | None = None
