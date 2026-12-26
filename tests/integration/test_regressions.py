"""Regression cases (offline, fake model)."""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from adapters.fake_bedrock import FakeBedrock
from tests.fixtures.generate import build_spec, labelled_key, render
from tests.helpers import USER, client, make_runtime, room_files, run_case, upload_room

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("seed", [1, 2, 5])
def test_positive_control_passes_and_waits_for_human(tmp_path, seed):
    rt = make_runtime(tmp_path)
    c = client(rt)
    _spec, files = room_files(seed, "positive")
    case_id, detail = run_case(c, files)
    run = detail["run"]
    assert run["status"] == "COMPLETE"
    fired = sorted({r for f in detail["findings"] for r in f["rule_ids"]})
    assert run["gate"] == "PASS", f"positive control did not pass: {fired} {run['gate_detail']['reasons'][:5]}"
    assert run["disposition"] == "PENDING"
    clear = c.post(
        f"/cases/{case_id}/runs/{run['run_id']}/disposition",
        json={
            "disposition": "CLEAR_FOR_NEXT_STAGE",
            "reason": "Reviewed positive control evidence.",
            "expected_version": run["version"],
        },
        headers=USER,
    )
    assert clear.status_code == 200, clear.text


@pytest.mark.parametrize("seed", [2, 4, 7])
def test_adverse_rooms_vary_and_still_fail(tmp_path, seed):
    rt = make_runtime(tmp_path)
    c = client(rt)
    spec, files = room_files(seed, "adverse")
    key = labelled_key(spec)
    _, detail = run_case(c, files)
    assert detail["run"]["gate"] == "FAIL"
    fired = {r for f in detail["findings"] for r in f["rule_ids"]}
    assert set(key["expected_rules"]) <= fired, set(key["expected_rules"]) - fired
    s = detail["run"]["summary"]
    assert s["annualised_mrr"]["amount"] == key["observed_annualised_mrr"]


def test_policy_threshold_change_flips_gate_without_code(tmp_path):
    """Raising the ARR threshold above the observed gap removes MATERIAL_ARR_GAP from blocking."""
    cfg = tmp_path / "config"
    shutil.copytree(ROOT / "config", cfg)
    spec, files = room_files(1, "adverse")
    gap = float(labelled_key(spec)["arr_gap_pct"])
    rt = make_runtime(tmp_path / "a", DD_CONFIG_DIR=str(cfg))
    _, d1 = run_case(client(rt), files)
    assert "MATERIAL_ARR_GAP" in d1["run"]["gate_detail"]["blocking_rules"]
    p = cfg / "policy.yaml"
    p.write_text(p.read_text().replace("arr_gap_pct_of_claim: 20", f"arr_gap_pct_of_claim: {int(gap) + 5}"))
    rt2 = make_runtime(tmp_path / "b", DD_CONFIG_DIR=str(cfg))
    _, d2 = run_case(client(rt2), files)
    assert "MATERIAL_ARR_GAP" not in d2["run"]["gate_detail"]["blocking_rules"]
    assert d2["run"]["policy_hash"] != d1["run"]["policy_hash"]


def test_policy_blocking_list_change_flips_positive_to_fail(tmp_path):
    """Making MISSING_REQUIRED_DOCUMENT blocking turns a FLAG into FAIL purely via YAML."""
    cfg = tmp_path / "config"
    shutil.copytree(ROOT / "config", cfg)
    spec = build_spec(1, "positive")
    docs = render(spec)
    files = {fn: data for slot, (fn, data) in docs.items() if slot != "bank"}  # drop one listed document
    rt = make_runtime(tmp_path / "a", DD_CONFIG_DIR=str(cfg))
    _, d1 = run_case(client(rt), files)
    assert d1["run"]["gate"] == "FLAG"
    p = cfg / "policy.yaml"
    p.write_text(p.read_text().replace("blocking:\n", "blocking:\n  - MISSING_REQUIRED_DOCUMENT\n", 1))
    rt2 = make_runtime(tmp_path / "b", DD_CONFIG_DIR=str(cfg))
    _, d2 = run_case(client(rt2), files)
    assert d2["run"]["gate"] == "FAIL"


def test_empty_input_never_passes(tmp_path):
    rt = make_runtime(tmp_path)
    c = client(rt)
    case = c.post("/cases", json={"name": "Empty"}, headers=USER).json()
    r = c.post(f"/cases/{case['case_id']}/runs", headers={**USER, "idempotency-key": uuid.uuid4().hex})
    assert r.status_code == 202
    run = c.get(f"/cases/{case['case_id']}/runs/{r.json()['run_id']}", headers=USER).json()["run"]
    assert run["gate"] in ("FLAG", "FAIL")


class Unusable(FakeBedrock):
    """Calls the right tools with content that means nothing."""

    def answer(self, request):
        name, _ = super().answer(request)
        junk = {"record_claims": {"claims": [{"oops": True}]}, "record_evidence": {"lines": [{}, "x"]}}
        return name, junk.get(name, {"documents": "all"})


@pytest.mark.parametrize(
    ("model", "status"),
    [
        (Unusable(), "COMPLETE"),
        (FakeBedrock(fail_with="ThrottlingException"), "INCOMPLETE"),
        (FakeBedrock(fail_with="AccessDeniedException"), "INCOMPLETE"),
    ],
)
def test_bad_model_output_or_errors_never_pass(tmp_path, model, status, monkeypatch):
    async def no_wait(_seconds):
        return None

    monkeypatch.setattr("diligence.budget.asyncio.sleep", no_wait)
    _, files = room_files(1, "positive")
    _, detail = run_case(client(make_runtime(tmp_path, model_factory=lambda: model)), files)
    run = detail["run"]
    assert run["gate"] != "PASS" and run["status"] == status
    if status == "INCOMPLETE":
        assert run["abort_reason"] == f"MODEL_{model.fail_with}"
        assert {s["name"]: s["status"] for s in run["stages"]}["claims"] == "BLOCKED"


class NoEvidence(FakeBedrock):
    """Extracts the claims, then never manages to record anything usable."""

    def investigate(self, request, briefing):
        name, arguments = super().investigate(request, briefing)
        return name, arguments if name == "read_documents" else {"lines": ["DOC99:1"]}


def test_an_investigator_that_cannot_cite_anything_ends_with_a_visible_flag(tmp_path):
    _, files = room_files(1, "positive")
    _, detail = run_case(client(make_runtime(tmp_path, model_factory=NoEvidence)), files)
    run = detail["run"]
    assert run["status"] == "COMPLETE" and run["gate"] == "FLAG"
    assert "INVALID_CITATION" in {r["rule_id"] for r in run["gate_detail"]["rules"]}


class OneAtATime(FakeBedrock):
    """Reads one document per call and writes its lists as text, as small models do."""

    def investigate(self, request, briefing):
        name, arguments = super().investigate(request, briefing)
        if name == "read_documents":
            arguments = {"documents": arguments["documents"][:1]}
        return name, {key: json.dumps(value) for key, value in arguments.items()}


class Garbled(OneAtATime):
    """Never manages a usable record_evidence call."""

    def investigate(self, request, briefing):
        name, arguments = super().investigate(request, briefing)
        return name, arguments if name == "read_documents" else {"figures": []}


@pytest.mark.parametrize("variant", ["positive", "adverse"])
def test_an_agent_that_works_slowly_still_finishes_within_its_budget(tmp_path, variant):
    _, files = room_files(1, variant)
    _, detail = run_case(client(make_runtime(tmp_path, model_factory=OneAtATime)), files)
    run = detail["run"]
    assert run["status"] == "COMPLETE" and run["gate"] == {"positive": "PASS", "adverse": "FAIL"}[variant]
    assert run["invalid_citations"] == []


def test_unusable_calls_end_the_investigation_before_the_budget_runs_out(tmp_path):
    _, files = room_files(1, "positive")
    _, detail = run_case(client(make_runtime(tmp_path, model_factory=Garbled)), files)
    run = detail["run"]
    assert run["status"] == "COMPLETE" and run["gate"] == "FLAG"
    assert {"code": "CHECKS_NOT_RUN", "detail": "coverage"} in run["gate_detail"]["reasons"]


def test_what_was_found_before_the_agent_failed_is_still_assessed(tmp_path):
    class Fails(FakeBedrock):
        def investigate(self, request, briefing):
            raise ClientError({"Error": {"Code": "AccessDeniedException"}}, "Converse")

    _, files = room_files(1, "adverse")
    _, detail = run_case(client(make_runtime(tmp_path, model_factory=Fails)), files)
    run = detail["run"]
    assert (run["status"], run["gate"], run["abort_reason"]) == ("INCOMPLETE", "FAIL", "MODEL_AccessDeniedException")
    assert run["summary"]["annualised_mrr"] and detail["findings"]


def test_exhausted_token_budget_never_passes(tmp_path):
    cfg = tmp_path / "config"
    shutil.copytree(ROOT / "config", cfg)
    b = cfg / "budget.yaml"
    b.write_text(b.read_text().replace("max_input_tokens: 80000", "max_input_tokens: 1500"))
    rt = make_runtime(tmp_path / "x", DD_CONFIG_DIR=str(cfg))
    _, files = room_files(1, "positive")
    _, detail = run_case(client(rt), files)
    run = detail["run"]
    assert run["gate"] != "PASS"
    assert run["status"] == "INCOMPLETE"
    assert "BUDGET" in (run.get("abort_reason") or "")


def test_cross_owner_access_is_404(tmp_path):
    rt = make_runtime(tmp_path)
    c = client(rt)
    _, files = room_files(1, "adverse")
    case_id, detail = run_case(c, files)
    run_id = detail["run"]["run_id"]
    eid = detail["evidence"][0]["eid"]
    other = {"x-dd-local-user": "intruder"}
    for path in (
        f"/cases/{case_id}/documents",
        f"/cases/{case_id}/runs/{run_id}",
        f"/cases/{case_id}/runs/{run_id}/evidence/{eid}",
        f"/cases/{case_id}/runs/{run_id}/report",
        f"/cases/{case_id}/audit",
        f"/cases/{case_id}/reviews",
    ):
        assert c.get(path, headers=other).status_code == 404, path
    assert c.get("/cases", headers=other).json()["cases"] == []


def test_unauthenticated_calls_are_401(tmp_path):
    c = client(make_runtime(tmp_path))
    assert c.get("/cases").status_code == 401
    assert c.post("/cases", json={"name": "x"}).status_code == 401
    assert c.get("/health").status_code == 200


def test_duplicate_run_requests_invoke_paid_processing_once(tmp_path):
    calls: list[int] = []

    def factory():
        calls.append(1)
        return FakeBedrock()

    rt = make_runtime(tmp_path, model_factory=factory)
    c = client(rt)
    case = c.post("/cases", json={"name": "Dup"}, headers=USER).json()
    _, files = room_files(1, "positive")
    upload_room(c, case["case_id"], files)
    h = {**USER, "idempotency-key": "same-key-123"}
    r1 = c.post(f"/cases/{case['case_id']}/runs", headers=h)
    r2 = c.post(f"/cases/{case['case_id']}/runs", headers=h)
    assert r1.json()["run_id"] == r2.json()["run_id"]
    assert len(calls) == 1
    # A duplicate asynchronous event for the same run is a no-op.
    from worker.jobs import dispatch

    out = dispatch(
        rt, {"job": "run", "owner": "local-analyst1", "case_id": case["case_id"], "run_id": r1.json()["run_id"]}
    )
    assert out.get("skipped") is True
    assert len(calls) == 1


def test_upload_rejections(tmp_path):
    rt = make_runtime(tmp_path)
    c = client(rt)
    case = c.post("/cases", json={"name": "Bad uploads"}, headers=USER).json()
    cid = case["case_id"]
    r = c.post(
        f"/cases/{cid}/uploads",
        json={"files": [{"filename": "../evil.pdf", "content_type": "application/pdf", "size": 10}]},
        headers=USER,
    )
    assert r.status_code == 422
    r = c.post(
        f"/cases/{cid}/uploads",
        json={"files": [{"filename": "a.zip", "content_type": "application/zip", "size": 10}]},
        headers=USER,
    )
    assert r.status_code == 422
    # A file named .pdf whose bytes are an archive is rejected after upload.
    rec = upload_room(c, cid, {"01 - Fake.pdf": b"PK\x03\x04rest-of-zip"})
    assert rec["receipts"][0]["status"] == "FAILED"
    assert rec["receipts"][0]["error_code"] == "ARCHIVE_REJECTED"
    # Duplicate bytes are flagged, not double counted.
    rec = upload_room(c, cid, {"02 - A.csv": b"Title\nA,B\n1,2\n", "03 - Copy.csv": b"Title\nA,B\n1,2\n"})
    statuses = sorted(x["status"] for x in rec["receipts"])
    assert "DUPLICATE" in statuses


def test_kill_switch_blocks_runs_visibly_and_never_calls_the_model(tmp_path):
    """Cloud default (worker_enabled=false): new runs are refused with a clear error, and a run already queued
    when the switch is flipped ends visibly (never PASS) without any model call."""
    from worker.jobs import run_job

    _, files = room_files(1, "adverse")
    fake = FakeBedrock()
    rt = make_runtime(tmp_path, model_factory=lambda: fake)
    c = client(rt)
    case = c.post("/cases", json={"name": "Kill switch"}, headers=USER).json()
    cid = case["case_id"]
    upload_room(c, cid, files)

    blocked = make_runtime(tmp_path, model_factory=lambda: fake, DD_KILL_SWITCH="true")
    r = client(blocked).post(f"/cases/{cid}/runs", headers={**USER, "idempotency-key": uuid.uuid4().hex})
    assert r.status_code == 503 and r.json()["error"]["code"] == "KILL_SWITCH"

    class Recorder:
        def __init__(self):
            self.events = []

        def invoke(self, payload):
            self.events.append(payload)

    rt.invoker = recorder = Recorder()
    queued = c.post(f"/cases/{cid}/runs", headers={**USER, "idempotency-key": uuid.uuid4().hex})
    assert queued.status_code == 202 and recorder.events
    rid = queued.json()["run_id"]
    run_job(blocked, "local-analyst1", cid, rid)
    run = c.get(f"/cases/{cid}/runs/{rid}", headers=USER).json()["run"]
    assert run["status"] in ("FAILED", "INCOMPLETE") and run["gate"] != "PASS"
    assert fake.requests == []
