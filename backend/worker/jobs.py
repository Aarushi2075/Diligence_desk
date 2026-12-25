"""Worker jobs: document ingest and analysis runs.

* ingest: parse uploaded originals locally (cached by owner, case, hash, parser and redactor
  versions) and record page counts, warnings and the inventory.
* run: conditionally claim a QUEUED run (duplicates and late events become no-ops), execute the
  graph, persist the outcome and release the case lease and concurrency slot.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from adapters.bedrock import chat_client
from adapters.blobs import BlobNotFound
from common.logs import get_logger, log_context
from diligence.budget import RunBudget
from diligence.corpus import extract_inventory
from diligence.models import DocStatus, RunStatus, now_iso
from diligence.parsing import PARSER_VERSION, DocumentRejected, ParsedDocument, normalise, parse_document
from diligence.redaction import REDACTOR_VERSION
from diligence.store import NotFound

if TYPE_CHECKING:
    from common.runtime import Runtime

log = get_logger(__name__)
_ID = re.compile(r"^[a-z]{2,8}_[0-9a-f]{20}$")
_OWNER = re.compile(r"^[A-Za-z0-9-]{1,64}$")


def cache_key(owner: str, case_id: str, sha: str) -> str:
    return hashlib.sha256(f"{owner}|{case_id}|{sha}|{PARSER_VERSION}|{REDACTOR_VERSION}".encode()).hexdigest()[:32]


def load_parsed(rt: Runtime, owner: str, case_id: str, doc: dict[str, Any]) -> ParsedDocument:
    key = rt.repo.prefix("derived", owner, case_id, f"{cache_key(owner, case_id, doc['sha256'])}.json")
    try:
        cached = ParsedDocument.from_dict(rt.repo.get_json(key))
        log.debug("parse.cache_hit", sha_prefix=doc["sha256"][:12])
        return cached
    except BlobNotFound:
        pass
    data = rt.repo.blobs.get(doc["object_key"], doc.get("version_id") if rt.settings.storage == "aws" else None)
    if hashlib.sha256(data).hexdigest() != doc["sha256"]:
        raise DocumentRejected("HASH_MISMATCH", "Stored object no longer matches the recorded hash.")
    parsed = parse_document(data, doc["filename"], max_pages=rt.cfg.budget.limits["max_pages_per_case"])
    rt.repo.put_json(key, parsed.to_dict())
    return parsed


def dispatch(rt: Runtime, event: dict[str, Any]) -> dict[str, Any]:
    job = event.get("job")
    owner, case_id = event.get("owner", ""), event.get("case_id", "")
    if not (isinstance(owner, str) and _OWNER.match(owner) and isinstance(case_id, str) and _ID.match(case_id)):
        log.error("worker.bad_event", job_name=str(job)[:20])
        return {"ok": False, "error": "BAD_EVENT"}
    with log_context(
        job=str(job), case_id=case_id, owner=owner, run_id=event.get("run_id"), request_id=event.get("request_id")
    ):
        if job == "ingest":
            return ingest(rt, owner, case_id)
        if job == "run" and isinstance(event.get("run_id"), str) and _ID.match(event["run_id"]):
            return run_job(rt, owner, case_id, event["run_id"])
        log.error("worker.unknown_job")
        return {"ok": False, "error": "UNKNOWN_JOB"}


def ingest(rt: Runtime, owner: str, case_id: str) -> dict[str, Any]:
    repo = rt.repo
    try:
        repo.get_case(owner, case_id)
    except NotFound:
        return {"ok": False, "error": "NOT_FOUND"}
    docs = repo.list_docs(owner, case_id)
    max_pages = rt.cfg.budget.limits["max_pages_per_case"]
    total_pages = sum(d.get("page_count") or 0 for d in docs if d["status"] == DocStatus.PARSED)
    parsed_n = failed_n = 0
    for d in sorted(docs, key=lambda x: x.get("created_at", "")):
        if d["status"] != DocStatus.UPLOADED:
            continue
        item = repo.kv.get(repo.case_pk(owner, case_id), f"DOC#{d['doc_key']}")
        assert item is not None
        try:
            p = load_parsed(rt, owner, case_id, d)
            if total_pages + p.page_count > max_pages:
                raise DocumentRejected("CASE_PAGE_LIMIT", f"Case page limit of {max_pages} would be exceeded.")
            total_pages += p.page_count
            item.update(
                status=DocStatus.PARSED,
                page_count=p.page_count,
                row_count=len(p.rows),
                warnings=p.warnings,
                parser_version=PARSER_VERSION,
                parsed_at=now_iso(),
                error_code=None,
                error_message=None,
            )
            parsed_n += 1
        except DocumentRejected as exc:
            item.update(status=DocStatus.FAILED, error_code=exc.code, error_message=exc.message)
            failed_n += 1
            log.warning("ingest.rejected", error_code=exc.code, doc_id=d.get("doc_id"))
        except Exception:
            item.update(
                status=DocStatus.FAILED, error_code="PARSE_ERROR", error_message="The document could not be parsed."
            )
            failed_n += 1
            log.exception("ingest.error", doc_id=d.get("doc_id"))
        repo.kv.put(item)
    _refresh_inventory(rt, owner, case_id)
    repo.append_event(owner, case_id, "DOCUMENTS_PARSED", "system:worker", {"parsed": parsed_n, "failed": failed_n})
    log.info("ingest.done", parsed=parsed_n, failed=failed_n)
    return {"ok": True, "parsed": parsed_n, "failed": failed_n}


def _refresh_inventory(rt: Runtime, owner: str, case_id: str) -> None:
    docs = [d for d in rt.repo.list_docs(owner, case_id) if d["status"] == DocStatus.PARSED]
    src = _inventory_source(rt, docs)
    if src is None:
        rt.repo.put_inventory(owner, case_id, {"items": [], "source_doc_key": None, "status": "NO_INVENTORY"})
        return
    items = extract_inventory(load_parsed(rt, owner, case_id, src), src.get("doc_id"))
    rt.repo.put_inventory(
        owner,
        case_id,
        {"items": items, "source_doc_key": src["doc_key"], "source_doc_id": src.get("doc_id"), "status": "OK"},
    )


def _inventory_source(rt: Runtime, docs: list[dict[str, Any]]) -> dict[str, Any] | None:
    spec = rt.cfg.coverage.special_documents["inventory"]

    def title(d: dict[str, Any]) -> str:
        return normalise(re.sub(r"^\s*\d{1,3}\s*[-_.)]*\s*", "", PurePosixPath(d["filename"]).stem))

    cands = [d for d in docs if any(k in title(d) for k in spec.title_keywords)] or [
        d for d in docs if d.get("doc_id") in spec.doc_ids
    ]
    return min(cands, key=lambda d: d.get("doc_id") or "zz") if cands else None


def run_job(rt: Runtime, owner: str, case_id: str, run_id: str) -> dict[str, Any]:
    from diligence.workflow import Review, ReviewState

    repo = rt.repo
    token = uuid.uuid4().hex
    try:
        run = repo.claim_run(owner, case_id, run_id, token, rt.cfg.budget.time["lease_seconds"])
    except NotFound:
        return {"ok": False, "error": "NOT_FOUND"}
    if run is None:
        log.info("run.claim.skipped")  # duplicate or late event: never re-run inference
        return {"ok": True, "skipped": True}
    repo.append_event(owner, case_id, "RUN_STARTED", "system:worker", {}, run_id)
    try:
        if rt.settings.kill_switch:
            raise RuntimeError("KILL_SWITCH")
        manifest = repo.get_json(run["manifest_key"])
        ready = [d for d in manifest["documents"] if d["status"] == DocStatus.PARSED]
        with ThreadPoolExecutor(max_workers=8) as pool:  # already parsed at upload, so this is storage reads
            loaded = pool.map(lambda d: load_parsed(rt, owner, case_id, d), ready)
            parsed = {d["doc_key"]: doc for d, doc in zip(ready, loaded, strict=True)}
        # Read again, not taken from the manifest: a case uploaded before a parser change gets the current reading.
        src = _inventory_source(rt, ready)
        inventory = extract_inventory(parsed[src["doc_key"]], src.get("doc_id")) if src else manifest["inventory"]
        metered = rt.settings.model_mode == "bedrock"
        budget = RunBudget(rt.cfg.budget, run["model_id"], repo.reserve_model_call if metered else None)
        review = Review(
            repo=repo,
            chat_client=chat_client(rt.model_factory(), run["model_id"], rt.cfg.budget.per_run.max_model_calls),
            cfg=rt.cfg,
            budget=budget,
            owner=owner,
            case_id=case_id,
            run=run,
            parsed=parsed,
            documents=manifest["documents"],
            inventory=inventory,
        )
        asyncio.run(review.workflow().run(ReviewState()))
        run = review.run
        final = run.get("pending_status") or RunStatus.INCOMPLETE
        run = repo.update_run(run, status=final, finished_at=now_iso(), stage="done")
    except Exception as exc:
        code = "KILL_SWITCH" if str(exc) == "KILL_SWITCH" else type(exc).__name__
        log.exception("run.failed", error_code=code)
        cur = repo.get_run(owner, case_id, run_id)
        if cur.get("worker_token") == token and cur["status"] == RunStatus.RUNNING:
            run = repo.update_run(
                cur, status=RunStatus.FAILED, finished_at=now_iso(), error_code=code, gate=cur.get("gate") or "FLAG"
            )
        else:
            run = cur
    finally:
        repo.release_run(owner, case_id, repo.get_run(owner, case_id, run_id))
    repo.update_summary(
        owner,
        case_id,
        latest_run_id=run_id,
        latest_status=run["status"],
        latest_gate=run.get("gate"),
        latest_disposition=run.get("disposition", "PENDING"),
    )
    repo.append_event(
        owner, case_id, "RUN_FINISHED", "system:worker", {"status": run["status"], "gate": run.get("gate")}, run_id
    )
    log.info("run.finished", status=run["status"], gate=run.get("gate"))
    return {"ok": True, "status": run["status"], "gate": run.get("gate")}
