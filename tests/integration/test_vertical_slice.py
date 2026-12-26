"""End-to-end local vertical slice: upload → parse → run (fake model) → evidence → review →
disposition → report. Offline; no AWS credentials; no paid inference."""

from __future__ import annotations

import json

import pytest

from adapters.fake_bedrock import FakeBedrock
from tests.fixtures.generate import labelled_key, spec_pii
from tests.helpers import USER, client, make_runtime, room_files, run_case

pytestmark = pytest.mark.integration


@pytest.fixture
def adverse(tmp_path):
    rt = make_runtime(tmp_path)
    c = client(rt)
    spec, files = room_files(1, "adverse")
    case_id, detail = run_case(c, files)
    return rt, c, spec, case_id, detail


def test_adverse_room_fails_with_expected_rules(adverse):
    _rt, _c, spec, _case_id, detail = adverse
    key = labelled_key(spec)
    run = detail["run"]
    assert run["status"] == "COMPLETE", run.get("abort_reason")
    assert run["gate"] == "FAIL"
    assert run["disposition"] == "PENDING"
    fired = {rid for f in detail["findings"] for rid in f["rule_ids"]}
    missing = set(key["expected_rules"]) - fired
    assert not missing, f"expected rules not fired: {missing}"
    assert set(run["gate_detail"]["blocking_rules"]) >= {
        "MATERIAL_ARR_GAP",
        "INVALID_CAP_TOTAL",
        "CONTRADICTED_EXECUTION_COUNT",
        "MATERIAL_IP_ASSIGNMENT_GAP",
    }


def test_adverse_numbers_match_key(adverse):
    _, _, spec, _, detail = adverse
    key = labelled_key(spec)
    s = detail["run"]["summary"]
    assert s["annualised_mrr"]["amount"] == key["observed_annualised_mrr"]
    assert s["claimed_arr"]["amount"] == key["claimed_arr"]
    assert s["founder_pct_as_entered"] == key["founder_pct_as_entered"]
    assert s["cap_total_pct"] == key["cap_total_pct"]
    assert s["runway_months"] == key["runway_months"]
    arr = next(f for f in detail["findings"] if f.get("category") == "revenue")
    gap = next(x for x in arr["calculations"] if x["operation"] == "gap_pct")
    assert gap["result"] == key["arr_gap_pct"]


def test_missing_documents_visible_and_never_cited(adverse):
    _, c, spec, case_id, detail = adverse
    key = labelled_key(spec)
    docs = c.get(f"/cases/{case_id}/documents", headers=USER).json()
    assert sorted(m["doc_id"] for m in docs["completeness"]["missing"]) == key["missing_documents"]
    cited_docs = {e["doc_id"] for e in detail["evidence"]}
    assert not cited_docs & set(key["missing_documents"])


def test_every_citation_opens_correct_source(adverse):
    _, c, _, case_id, detail = adverse
    run_id = detail["run"]["run_id"]
    assert detail["evidence"], "no evidence persisted"
    for ev in detail["evidence"]:
        r = c.get(f"/cases/{case_id}/runs/{run_id}/evidence/{ev['eid']}", headers=USER)
        assert r.status_code == 200, r.text
        body = r.json()
        path = body["url"].replace("http://testserver", "")
        blob = c.get(path)
        assert blob.status_code == 200
        if ev["kind"] == "csv":
            lines = blob.content.decode("utf-8-sig").splitlines()
            assert lines[ev["row"] - 1].strip() == ev["quote"].strip() or ev["quote"] in lines[ev["row"] - 1]
        else:
            import io

            import pdfplumber

            with pdfplumber.open(io.BytesIO(blob.content)) as pdf:
                assert ev["quote"] in (pdf.pages[ev["page"] - 1].extract_text() or "")


def test_review_decision_disposition_and_report(adverse):
    _, c, _, case_id, detail = adverse
    run_id = detail["run"]["run_id"]
    reviews = c.get(f"/cases/{case_id}/reviews", params={"run_id": run_id}, headers=USER).json()["reviews"]
    assert reviews
    rv = reviews[0]
    bad = c.post(
        f"/cases/{case_id}/reviews/{rv['review_id']}/decisions",
        json={"action": "CONFIRM", "reason": "x" * 2001, "expected_version": 1},
        headers=USER,
    )
    assert bad.status_code == 422
    ok = c.post(
        f"/cases/{case_id}/reviews/{rv['review_id']}/decisions",
        json={"action": "CONFIRM", "reason": "Checked the cited source page.", "expected_version": 1},
        headers=USER,
    )
    assert ok.status_code == 200 and ok.json()["status"] == "CONFIRMED"
    stale = c.post(
        f"/cases/{case_id}/reviews/{rv['review_id']}/decisions",
        json={"action": "DISPUTE", "reason": "Second reviewer disagrees.", "expected_version": 1},
        headers=USER,
    )
    assert stale.status_code == 409
    run = c.get(f"/cases/{case_id}/runs/{run_id}", headers=USER).json()["run"]
    clear = c.post(
        f"/cases/{case_id}/runs/{run_id}/disposition",
        json={
            "disposition": "CLEAR_FOR_NEXT_STAGE",
            "reason": "Trying to clear a failing run.",
            "expected_version": run["version"],
        },
        headers=USER,
    )
    assert clear.status_code == 409
    esc = c.post(
        f"/cases/{case_id}/runs/{run_id}/disposition",
        json={
            "disposition": "ESCALATE",
            "reason": "Blocking rules need partner review.",
            "expected_version": run["version"],
        },
        headers=USER,
    )
    assert esc.status_code == 200 and esc.json()["disposition"] == "ESCALATE"
    report = c.get(f"/cases/{case_id}/runs/{run_id}/report", headers=USER)
    assert "X-Amz-Signature" not in report.text and "/local/blob" not in report.text
    js = report.json()
    assert js["mock"] is True and js["disposition"] == "ESCALATE"
    assert js["gate"] == "FAIL"
    assert len(js["pending_decisions"]) == len(reviews) - 1
    audit = c.get(f"/cases/{case_id}/audit", params={"limit": 200}, headers=USER).json()["events"]
    types = {e["type"] for e in audit}
    assert {
        "CASE_CREATED",
        "RUN_QUEUED",
        "RUN_STARTED",
        "RUN_RESULT",
        "REVIEW_DECISION",
        "DISPOSITION_SET",
        "REPORT_SNAPSHOT",
    } <= types


@pytest.mark.parametrize(("seed", "mode"), [(3, "fake"), (2, "bedrock")])
def test_requests_to_the_model_and_logs_omit_pii(tmp_path, capsys, seed, mode):
    """Every serialised Converse request of a whole run, as the Bedrock connector sends it."""
    model = FakeBedrock()
    rt = make_runtime(tmp_path, model_factory=lambda: model, DD_MODEL_MODE=mode)
    spec, files = room_files(seed, "adverse")
    _, detail = run_case(client(rt), files)
    run = detail["run"]
    assert run["model_mode"] == mode and run["status"] == "COMPLETE"
    assert run["gate"] == labelled_key(spec)["expected_gate"]
    sent = json.dumps(model.requests, ensure_ascii=False)
    assert '"toolUse"' in sent and '"toolResult"' in sent
    logged = capsys.readouterr().out + "".join(p.read_text() for p in (tmp_path / "logs").glob("*.jsonl"))
    for pii in spec_pii(spec):
        assert pii not in sent, "PII in a serialised Bedrock request"
        assert pii not in logged, "PII leaked to logs"
