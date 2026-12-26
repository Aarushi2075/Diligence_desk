"""Upload documents to a case and report what it holds, what is missing and what failed."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request

from adapters.blobs import BlobHead
from adapters.kv import Item
from api import schemas
from api.dependencies import STORAGE_POOL, CurrentRuntime, CurrentUser, OwnedCase, owned_case
from api.errors import ApiError
from common.logs import get_logger
from diligence.models import DocStatus, new_id, now_iso
from diligence.parsing import DocumentRejected, detect_kind, doc_id_from_filename, safe_filename
from diligence.store import Repo

log = get_logger("api")
router = APIRouter(prefix="/cases/{case_id}", dependencies=[Depends(owned_case)])

_CONTENT_TYPES = {".pdf": "application/pdf", ".csv": "text/csv"}
_ACCEPTED_CONTENT_TYPES = {
    ".pdf": {"application/pdf"},
    ".csv": {"text/csv", "application/vnd.ms-excel", "application/csv", "text/plain", ""},
}
_NOT_USABLE = (DocStatus.DUPLICATE, DocStatus.FAILED)
_STORAGE_FIELDS = ("object_key", "version_id", "upload_id")


# ---- uploads ------------------------------------------------------------------------------------
@router.post("/uploads", response_model=schemas.UploadTickets)
def create_uploads(case_id: str, body: schemas.UploadRequest, user: CurrentUser, rt: CurrentRuntime) -> dict[str, Any]:
    limits = rt.cfg.budget.limits
    docs = [d for d in rt.repo.list_docs(user.sub, case_id) if d["status"] not in _NOT_USABLE]
    if len(docs) + len(body.files) > limits["max_files_per_case"]:
        raise ApiError(429, "FILE_LIMIT", f"A case can hold at most {limits['max_files_per_case']} files.")
    if sum(d["size"] for d in docs) + sum(f.size for f in body.files) > limits["max_case_bytes"]:
        raise ApiError(429, "CASE_SIZE_LIMIT", "Total upload size for the case would exceed the limit.")
    tickets = []
    for file in body.files:
        filename, content_type = _check_file(file, limits["max_file_bytes"])
        upload_id = new_id("upl")
        key = rt.repo.prefix("raw", user.sub, case_id, upload_id)
        lifetime = limits["presign_upload_seconds"]
        post = rt.repo.blobs.presign_post(key, content_type, limits["max_file_bytes"], lifetime)
        expires_at = (datetime.now(UTC) + timedelta(seconds=lifetime)).isoformat()
        upload = {
            "upload_id": upload_id,
            "object_key": key,
            "filename": filename,
            "content_type": content_type,
            "declared_size": file.size,
            "status": "ISSUED",
            "created_at": now_iso(),
            "expires_at": expires_at,
        }
        rt.repo.put_upload(user.sub, case_id, upload)
        tickets.append(
            {
                "upload_id": upload_id,
                "filename": filename,
                "url": post.url,
                "fields": post.fields,
                "max_bytes": limits["max_file_bytes"],
                "expires_at": expires_at,
            }
        )
    rt.repo.append_event(user.sub, case_id, "UPLOADS_ISSUED", user.actor, {"count": len(tickets)})
    return {"uploads": tickets}


def _check_file(file: schemas.UploadFile, max_bytes: int) -> tuple[str, str]:
    """The safe filename and the content type to store it under."""
    try:
        name = safe_filename(file.filename)
    except DocumentRejected as exc:
        raise ApiError(422, exc.code, exc.message) from exc
    extension = "." + name.rsplit(".", 1)[-1].lower()
    if extension not in _CONTENT_TYPES:
        raise ApiError(422, "UNSUPPORTED_FORMAT", f"{name}: only .pdf and .csv files are accepted.")
    if file.content_type not in _ACCEPTED_CONTENT_TYPES[extension]:
        raise ApiError(422, "TYPE_MISMATCH", f"{name}: content type does not match the extension.")
    if file.size > max_bytes:
        raise ApiError(422, "FILE_TOO_LARGE", f"{name}: files must be at most {max_bytes} bytes.")
    return name, _CONTENT_TYPES[extension]


@router.post("/uploads/complete", response_model=schemas.Receipt)
def complete_uploads(
    case_id: str, body: schemas.CompleteRequest, user: CurrentUser, rt: CurrentRuntime, request: Request
) -> dict[str, Any]:
    repo, owner = rt.repo, user.sub
    max_bytes = rt.cfg.budget.limits["max_file_bytes"]

    def read(upload_id: str) -> tuple[Item, BlobHead | None, bytes | None]:
        """Oversized objects are measured but never downloaded."""
        upload = repo.get_upload(owner, case_id, upload_id)
        head = None if upload["status"] == "COMPLETED" else repo.blobs.head(upload["object_key"])
        if head is None or head.size > max_bytes:
            return upload, head, None
        return upload, head, repo.blobs.get(upload["object_key"], head.version_id)

    existing = repo.list_docs(owner, case_id)
    by_upload = {d["upload_id"]: d for d in existing}
    by_hash = {d["sha256"]: d for d in existing if d["sha256"] and d["status"] != DocStatus.DUPLICATE}
    received: list[Item] = []
    for upload, head, data in STORAGE_POOL.map(read, dict.fromkeys(body.upload_ids)):
        if upload["status"] == "COMPLETED":
            received.append(by_upload[upload["upload_id"]])
            continue
        if head is None:
            message = f"{upload['filename']}: no uploaded object found; retry upload."
            raise ApiError(422, "UPLOAD_NOT_FOUND", message)
        doc = _document(upload, head, data, by_hash)
        repo.put_doc(owner, case_id, doc)
        repo.complete_upload(upload)
        received.append(doc)
        log.info("upload.completed", doc_status=doc["status"], doc_id=doc["doc_id"], error_code=doc.get("error_code"))
    _mark_conflicts(repo, owner, case_id)
    statuses = [d["status"] for d in received]
    counts = {"count": len(received), "statuses": statuses}
    repo.append_event(owner, case_id, "UPLOADS_COMPLETED", user.actor, counts)
    if DocStatus.UPLOADED in statuses:
        job = {"job": "ingest", "owner": owner, "case_id": case_id, "request_id": request.state.request_id}
        try:
            rt.invoker.invoke(job)
        except Exception as exc:
            log.exception("ingest.enqueue_failed")
            message = "Parsing could not be started; retry completing the upload."
            raise ApiError(503, "ENQUEUE_FAILED", message) from exc
    current = {d["doc_key"]: d for d in repo.list_docs(owner, case_id)}
    return {"receipts": [current[d["doc_key"]] for d in received]}


def _document(upload: Item, head: BlobHead, data: bytes | None, by_hash: dict[str, Item]) -> Item:
    """The record for an uploaded file: UPLOADED (ready to parse), DUPLICATE or FAILED. Adds new files to `by_hash`."""
    upload_id = upload["upload_id"]
    doc = {
        "upload_id": upload_id,
        "filename": upload["filename"],
        "object_key": upload["object_key"],
        "version_id": head.version_id,
        "size": head.size,
        "created_at": now_iso(),
        "doc_id": doc_id_from_filename(upload["filename"]),
        "conflict": False,
        "warnings": [],
    }
    try:
        if data is None:
            raise DocumentRejected("FILE_TOO_LARGE", "File exceeds the size limit.")
        kind = detect_kind(data, upload["filename"])
    except DocumentRejected as exc:
        failure = {"error_code": exc.code, "error_message": exc.message}
        return {**doc, "status": DocStatus.FAILED, **failure, "doc_key": f"fail{upload_id[-12:]}", "sha256": None}
    sha = hashlib.sha256(data).hexdigest()
    doc.update(sha256=sha, kind=kind)
    if sha in by_hash:
        doc_key = f"{sha[:12]}{upload_id[-4:]}"
        return {**doc, "status": DocStatus.DUPLICATE, "duplicate_of": by_hash[sha]["doc_key"], "doc_key": doc_key}
    by_hash[sha] = {**doc, "status": DocStatus.UPLOADED, "doc_key": sha[:16]}
    return by_hash[sha]


def _mark_conflicts(repo: Repo, owner: str, case_id: str) -> None:
    """Flag documents that share a document number, and clear the flag from those that no longer do."""
    by_id = defaultdict(list)
    for doc in repo.list_docs(owner, case_id):
        if doc["doc_id"] and doc["status"] not in _NOT_USABLE:
            by_id[doc["doc_id"]].append(doc)
    for versions in by_id.values():
        conflict = len(versions) > 1
        for doc in versions:
            if doc["conflict"] != conflict:
                current = repo.get_doc(owner, case_id, doc["doc_key"])  # the parser may have changed it since
                repo.put_doc(owner, case_id, {**current, "conflict": conflict})


# ---- contents -----------------------------------------------------------------------------------
@router.get("/documents", response_model=schemas.DocumentsOut)
def documents(case_id: str, case: OwnedCase, user: CurrentUser, rt: CurrentRuntime) -> dict[str, Any]:
    docs = sorted(rt.repo.list_docs(user.sub, case_id), key=lambda d: (d["doc_id"] or "zz", d["filename"]))
    inventory = rt.repo.get_inventory(user.sub, case_id) or {"items": [], "status": "PENDING"}
    return {
        "case_name": case["name"],
        "documents": [{k: v for k, v in d.items() if k not in _STORAGE_FIELDS} for d in docs],
        "inventory": inventory["items"],
        "completeness": _completeness(docs, inventory),
    }


def _completeness(docs: list[Item], inventory: Item) -> dict[str, Any]:
    """Compare the parsed documents with the inventory, which does not list itself."""
    parsed = [d for d in docs if d["status"] == DocStatus.PARSED]
    supplied = {d["doc_id"] for d in parsed}
    listed = {i["doc_id"] for i in inventory["items"]}
    expected = listed | {inventory.get("source_doc_id")}
    return {
        "listed": len(listed),
        "supplied": len(listed & supplied),
        "missing": [i for i in inventory["items"] if i["doc_id"] not in supplied],
        "unlisted": sorted({d["doc_id"] or d["filename"] for d in parsed if d["doc_id"] not in expected}),
        "conflicts": sorted({d["doc_id"] for d in docs if d["conflict"]}),
        "failed": sum(d["status"] == DocStatus.FAILED for d in docs),
        "parsing": sum(d["status"] == DocStatus.UPLOADED for d in docs),
        "inventory_status": inventory["status"],
    }
