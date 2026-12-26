"""Start an analysis run, follow it, and read its results, evidence and report."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from adapters.kv import Item
from api import schemas
from api.dependencies import STORAGE_POOL, CurrentRuntime, CurrentUser, OwnedCase, owned_case
from api.errors import ApiError
from common.logs import get_logger, log_context
from common.runtime import Runtime
from common.settings import REGION
from diligence.agents import PROMPT_VERSION
from diligence.models import TERMINAL_RUN, Disposition, DocStatus, RunStatus, new_id, now_iso
from diligence.parsing import PARSER_VERSION
from diligence.redaction import REDACTOR_VERSION
from diligence.report import build_report_snapshot, report_data, report_state_hash
from diligence.store import Conflict

log = get_logger("api")
router = APIRouter(prefix="/cases/{case_id}/runs", dependencies=[Depends(owned_case)])

_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_CONTENT_TYPES = {"pdf": "application/pdf", "csv": "text/csv"}
_MANIFEST_FIELDS = (
    "doc_key",
    "doc_id",
    "filename",
    "sha256",
    "version_id",
    "object_key",
    "status",
    "page_count",
    "size",
    "conflict",
    "error_code",
)
_INTERNAL_FIELDS = frozenset({"pk", "sk", "worker_token", "manifest_key", "idempotency_key", "slot", "report_snapshot"})


def public_run(run: Item) -> Item:
    return {k: v for k, v in run.items() if k not in _INTERNAL_FIELDS}


# ---- start --------------------------------------------------------------------------------------
@router.post("", response_model=schemas.RunOut, status_code=202)
def create_run(
    case_id: str,
    user: CurrentUser,
    rt: CurrentRuntime,
    request: Request,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    if not idempotency_key or not _IDEMPOTENCY_KEY.match(idempotency_key):
        raise ApiError(422, "IDEMPOTENCY_KEY_REQUIRED", "Send an Idempotency-Key header (8-64 safe characters).")
    earlier = rt.repo.find_idempotent_run(user.sub, case_id, idempotency_key)
    if earlier:
        return public_run(earlier)
    if rt.settings.kill_switch:
        raise ApiError(503, "KILL_SWITCH", "Analysis is temporarily disabled by the operator.")
    docs = rt.repo.list_docs(user.sub, case_id)
    if any(d["status"] == DocStatus.UPLOADED for d in docs):
        raise ApiError(409, "DOCUMENTS_NOT_READY", "Documents are still being parsed; try again shortly.")
    run = _new_run(rt, user.sub, case_id, docs, idempotency_key)
    budget = rt.cfg.budget
    is_paid = rt.settings.model_mode == "bedrock"
    created = rt.repo.create_run(
        user.sub,
        case_id,
        idem_key=idempotency_key,
        run=run,
        actor=user.actor,
        lease_seconds=budget.time["lease_seconds"],
        max_concurrent=budget.concurrency["max_concurrent_runs"],
        daily_limits=budget.paid_runs_per_utc_day if is_paid else None,
    )
    if created["run_id"] != run["run_id"]:  # a simultaneous request with the same key won
        return public_run(created)
    rt.repo.update_summary(
        user.sub,
        case_id,
        latest_run_id=run["run_id"],
        latest_status=RunStatus.QUEUED,
        latest_gate=None,
        latest_disposition=Disposition.PENDING,
    )
    return public_run(_enqueue(rt, user.sub, case_id, run["run_id"], request.state.request_id))


def _new_run(rt: Runtime, owner: str, case_id: str, docs: list[Item], idempotency_key: str) -> Item:
    """Freeze the input manifest and describe the run: everything needed to explain its result later."""
    run_id = new_id("run")
    inventory = rt.repo.get_inventory(owner, case_id) or {"items": []}
    manifest = {
        "run_id": run_id,
        "frozen_at": now_iso(),
        "documents": [
            {field: d.get(field) for field in _MANIFEST_FIELDS} for d in docs if d["status"] != DocStatus.DUPLICATE
        ],
        "inventory": inventory["items"],
        "parser_version": PARSER_VERSION,
        "redactor_version": REDACTOR_VERSION,
    }
    body = json.dumps(manifest, sort_keys=True).encode()
    manifest_key = rt.repo.prefix("manifests", owner, case_id, f"{run_id}.json")
    rt.repo.blobs.put(manifest_key, body, "application/json")
    settings, cfg = rt.settings, rt.cfg
    return {
        "run_id": run_id,
        "status": RunStatus.QUEUED,
        "created_at": now_iso(),
        "stage": "queued",
        "model_mode": settings.model_mode,
        "model_id": "fake-deterministic-v1" if settings.model_mode == "fake" else settings.model_id,
        "region": REGION,
        "policy_version": cfg.policy.version,
        "policy_hash": cfg.policy_hash,
        "coverage_hash": cfg.coverage_hash,
        "budget_hash": cfg.budget_hash,
        "prompt_version": PROMPT_VERSION,
        "parser_version": PARSER_VERSION,
        "redactor_version": REDACTOR_VERSION,
        "app_version": settings.version,
        "manifest_key": manifest_key,
        "manifest_hash": hashlib.sha256(body).hexdigest(),
        "disposition": Disposition.PENDING,
        "idempotency_key": idempotency_key,
        "stages": [],
        "gate": None,
    }


def _enqueue(rt: Runtime, owner: str, case_id: str, run_id: str, request_id: str) -> Item:
    """Start the worker. If that fails, the run is marked FAILED and the case is free for another."""
    job = {"job": "run", "owner": owner, "case_id": case_id, "run_id": run_id, "request_id": request_id}
    with log_context(run_id=run_id):
        try:
            rt.invoker.invoke(job)
        except Exception:
            log.exception("run.enqueue_failed")
        else:
            log.info("run.enqueued")
            return rt.repo.get_run(owner, case_id, run_id)
        run = rt.repo.get_run(owner, case_id, run_id)
        if run["status"] == RunStatus.QUEUED:  # the worker may have started despite the error
            run = rt.repo.update_run(run, status=RunStatus.FAILED, error_code="ENQUEUE_FAILED", finished_at=now_iso())
            rt.repo.release_run(owner, case_id, run)
            rt.repo.append_event(owner, case_id, "RUN_ENQUEUE_FAILED", "system:api", {}, run_id)
        return run


# ---- follow -------------------------------------------------------------------------------------
@router.get("", response_model=schemas.RunList)
def list_runs(case_id: str, user: CurrentUser, rt: CurrentRuntime) -> dict[str, Any]:
    runs = rt.repo.list_runs(user.sub, case_id)
    return {"runs": [public_run(rt.repo.interrupt_if_expired(user.sub, case_id, run)) for run in runs]}


@router.get("/{run_id}", response_model=schemas.RunDetail)
def get_run(case_id: str, run_id: str, case: OwnedCase, user: CurrentUser, rt: CurrentRuntime) -> dict[str, Any]:
    repo = rt.repo
    run = repo.interrupt_if_expired(user.sub, case_id, repo.get_run(user.sub, case_id, run_id))
    findings, evidence, reviews = [], [], []
    if run["status"] in TERMINAL_RUN:  # results are written when the run ends, so polling reads one item only
        findings, evidence, reviews = STORAGE_POOL.map(
            lambda read: read(user.sub, case_id, run_id), (repo.list_findings, repo.list_evidence, repo.list_reviews)
        )
    used_current_policy = run["policy_hash"] == rt.cfg.policy_hash
    return {
        "case_name": case["name"],
        "arr_gap_limit_pct": str(rt.cfg.policy.arr_gap_pct_of_claim) if used_current_policy else None,
        "run": public_run(run),
        "findings": sorted(findings, key=lambda f: f["finding_id"]),
        "evidence": evidence,
        "reviews": reviews,
        "interrupted": run.get("abort_reason") == "INTERRUPTED",
    }


# ---- results ------------------------------------------------------------------------------------
@router.get("/{run_id}/evidence/{eid}", response_model=schemas.EvidenceOut)
def evidence(case_id: str, run_id: str, eid: str, user: CurrentUser, rt: CurrentRuntime) -> dict[str, Any]:
    cited = rt.repo.get_evidence(user.sub, case_id, run_id, eid)
    doc = rt.repo.get_doc(user.sub, case_id, cited["doc_key"])
    if doc["sha256"] != cited["sha256"]:
        raise ApiError(409, "SOURCE_CHANGED", "The source document no longer matches the cited version.")
    lifetime = rt.cfg.budget.limits["presign_read_seconds"]
    content_type = _CONTENT_TYPES[doc["kind"]]
    url = rt.repo.blobs.presign_get(doc["object_key"], lifetime, doc["version_id"], content_type)
    log.info("evidence.opened", eid=eid, doc_id=cited["doc_id"], page=cited["page"], row=cited["row"])
    return {
        "evidence": cited,
        "url": url,
        "url_expires_in": lifetime,
        "content_type": content_type,
        "filename": doc["filename"],
    }


@router.get("/{run_id}/report", response_model=None)
def report(case_id: str, run_id: str, user: CurrentUser, rt: CurrentRuntime) -> JSONResponse:
    repo = rt.repo
    run = repo.get_run(user.sub, case_id, run_id)
    if run["status"] not in TERMINAL_RUN:
        raise ApiError(409, "RUN_NOT_FINISHED", "The report is available when the run finishes.")
    data = report_data(repo, user.sub, case_id, run_id)
    state_hash = report_state_hash(data)
    if run.get("report_hash") != state_hash:  # a decision changed the report since the last snapshot
        saved = build_report_snapshot(repo, user.sub, case_id, run_id)
        try:
            repo.update_run(run, report_hash=state_hash, report_snapshot=saved["snapshot"])
        except Conflict:
            log.info("report.snapshot_race")
    return JSONResponse(data, headers={"content-disposition": f'attachment; filename="{run_id}.json"'})
