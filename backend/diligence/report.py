"""The full record of a run, from validated, persisted records only: no model prose.

It cites evidence by document, page or row, source hash and version, never by signed URL. Runs that used the fake model
are marked as mock. Each snapshot is written under a new key, so earlier ones are kept. The report that people
read is made from the same results in the browser (frontend/src/report), where the plain wording lives.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Any

from diligence.models import RESOLVED_REVIEW, Disposition, DocStatus, now_iso
from diligence.store import Repo

REPORT_VERSION = "report-1.0"
LIMITATIONS_NOTE = (
    "Automated findings are decision support for a human reviewer. They are not legal, financial or investment advice. "
    "Risk indicators are prompts for review, not conclusions of wrongdoing."
)

_RUN_FIELDS = (
    "run_id",
    "status",
    "created_at",
    "started_at",
    "finished_at",
    "model_mode",
    "model_id",
    "region",
    "policy_version",
    "policy_hash",
    "coverage_hash",
    "prompt_version",
    "parser_version",
    "redactor_version",
    "app_version",
    "usage",
    "cost",
    "abort_reason",
    "manifest_hash",
)
_DOCUMENT_FIELDS = ("doc_id", "filename", "status", "page_count", "sha256", "version_id", "error_code")
_EVIDENCE_FIELDS = (
    "eid",
    "doc_id",
    "doc_ref",
    "title",
    "kind",
    "page",
    "row",
    "quote",
    "sha256",
    "version_id",
    "role",
    "limited",
)
_REVIEW_FIELDS = ("review_id", "finding_id", "title", "rule_ids", "priority", "status", "history", "automated")
_EVENT_FIELDS = ("at", "type", "actor", "data")


def _pick(record: dict[str, Any], fields: Iterable[str]) -> dict[str, Any]:
    return {f: record.get(f) for f in fields}


def report_data(repo: Repo, owner: str, case_id: str, run_id: str) -> dict[str, Any]:
    case = repo.get_case(owner, case_id)
    run = repo.get_run(owner, case_id, run_id)
    reviews = repo.list_reviews(owner, case_id, run_id)
    events, _ = repo.list_events(owner, case_id, limit=500, run_id=run_id)
    docs = repo.list_docs(owner, case_id)
    listed = (repo.get_inventory(owner, case_id) or {}).get("items", [])
    supplied = {d.get("doc_id") for d in docs if d["status"] == DocStatus.PARSED}
    return {
        "report_version": REPORT_VERSION,
        "generated_at": now_iso(),
        "mock": run["model_mode"] == "fake",
        "case": _pick(case, ("case_id", "name")),
        "run": _pick(run, _RUN_FIELDS),
        "gate": run.get("gate"),
        "gate_detail": run.get("gate_detail"),
        "disposition": run.get("disposition", Disposition.PENDING),
        "disposition_history": run.get("disposition_history", []),
        "summary": run.get("summary", {}),
        "inventory": {"listed": listed, "missing": [i["doc_id"] for i in listed if i["doc_id"] not in supplied]},
        "documents": [_pick(d, _DOCUMENT_FIELDS) for d in docs],
        "claims": run.get("claims", []),
        "findings": sorted(repo.list_findings(owner, case_id, run_id), key=lambda f: f["finding_id"]),
        "evidence": {e["eid"]: _pick(e, _EVIDENCE_FIELDS) for e in repo.list_evidence(owner, case_id, run_id)},
        "reviews": [_pick(r, _REVIEW_FIELDS) for r in reviews],
        "pending_decisions": [r["review_id"] for r in reviews if r["status"] not in RESOLVED_REVIEW],
        "audit": [_pick(e, _EVENT_FIELDS) for e in events],
        "limitations_note": LIMITATIONS_NOTE,
    }


def report_state_hash(report: dict[str, Any]) -> str:
    """Changes only when the content does: the generation time and the audit trail are left out."""
    state = {k: v for k, v in report.items() if k not in ("generated_at", "audit")}
    return hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()


def build_report_snapshot(repo: Repo, owner: str, case_id: str, run_id: str) -> dict[str, str]:
    report = report_data(repo, owner, case_id, run_id)
    body = json.dumps(report, sort_keys=True, default=str).encode()
    timestamp = report["generated_at"].replace(":", "").replace(".", "")
    snapshot = f"{timestamp}-{hashlib.sha256(body).hexdigest()[:8]}"
    key = repo.prefix("reports", owner, case_id, run_id, snapshot)
    repo.blobs.put(f"{key}.json", body, "application/json")
    repo.append_event(owner, case_id, "REPORT_SNAPSHOT", "system:report", {"snapshot": snapshot}, run_id)
    return {"snapshot": snapshot}
