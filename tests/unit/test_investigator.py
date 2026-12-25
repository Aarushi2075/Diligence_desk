"""The agents' tools: what they serve, what they refuse, and when the work counts as finished."""

from __future__ import annotations

import json
import shutil

import pytest

from diligence.agents import investigator
from diligence.agents.claims_agent import ClaimExtraction, claims_prompt
from diligence.agents.investigator import Investigation
from diligence.agents.middleware import RunLog
from diligence.budget import RunBudget
from diligence.config_loader import load_config
from tests.conftest import ROOT
from tests.fixtures.generate import _csv_bytes, _pdf_bytes
from tests.unit.test_citations_tools import CFG, _corpus

INDEX = ["Data Room Index", "01  Founder Claims", "02  Billing Summary", "03  Revenue History", "04  Missing Deed"]
CLAIMS = [{"claim_id": "C1", "category": "revenue", "text": "ARR is A$600,000."}]


@pytest.fixture(scope="module")
def corpus():
    claims_page = ["Founder Claims", "Prepared by Ada Quill (ada@x.example).", "1. ARR is A$600,000."]
    billing_page = ["Billing Summary", "Current MRR (March 2026) is A$50,000.", "Invoices are issued monthly."]
    history = [["Revenue History (AUD)"], ["Month", "MRR"], ["2026-02", "46500"], ["2026-03", "50000"]]
    return _corpus(
        {
            "00 - Data Room Index.pdf": _pdf_bytes([INDEX]),
            "01 - Founder Claims.pdf": _pdf_bytes([claims_page]),
            "02 - Billing Summary.pdf": _pdf_bytes([billing_page, ["Second page"]]),
            "03 - Revenue History.csv": _csv_bytes(history),
        }
    )


def investigation(corpus, budget=None) -> Investigation:
    limits = budget or RunBudget(CFG.budget, "test")
    return Investigation(corpus, CFG.coverage, CLAIMS, limits, RunLog(lambda: None))


def test_the_agent_is_briefed_on_needs_and_the_masked_data_room(corpus):
    task = investigation(corpus)
    briefing = json.loads(task.prompt().split("\n", 1)[1])
    assert {n["id"]: n["documents"] for n in briefing["needs"]} == {
        "C1.recurring_billing": ["DOC02", "DOC03"],
        "C1.mrr_history": ["DOC02", "DOC03"],
    }
    assert {"doc": "DOC04", "title": "Missing Deed", "status": "MISSING"} in briefing["documents"]
    assert [t.name for t in task.tools()] == ["search_documents", "read_documents", "record_evidence"]


def test_reading_returns_whole_masked_documents_line_by_line(corpus):
    task = investigation(corpus)
    reply = task.read_documents(["DOC01", "DOC02", "DOC03", "DOC04", "../../etc/passwd"])
    claims, billing, history, missing, unsafe = reply["documents"]
    assert "PERSON_1" in claims["lines"] and "Ada" not in str(reply)
    assert billing["lines"].splitlines() == [
        "[DOC02:1] Billing Summary",
        "[DOC02:2] Current MRR (March 2026) is A$50,000.",
        "[DOC02:3] Invoices are issued monthly.",
        "[DOC02:4] Second page",
    ]
    assert history["lines"].splitlines()[-1] == "[DOC03:4] 2026-03,50000"
    assert "error" in missing and "error" in unsafe
    assert reply["not_read_yet"] == []
    assert task.read_documents(["DOC02"])["documents"][0]["lines"] == "Already shown above."


def test_a_long_document_is_read_in_parts(corpus, monkeypatch):
    monkeypatch.setattr(investigator, "MAX_READ_CHARS", 60)
    task = investigation(corpus)
    reply = task.read_documents(["DOC02"])
    assert reply["documents"][0]["continue_with_start_at"] == 3 and "DOC02" in reply["not_read_yet"]
    second = task.read_documents(["DOC02"], start_at=3)["documents"][0]
    assert second["lines"].startswith("[DOC02:3]") and "continue_with_start_at" not in second


def test_search_shows_the_best_lines_and_makes_them_citable(corpus):
    task = investigation(corpus)
    found = task.search_documents("MRR march")
    assert found["lines"].splitlines()[0] == "[DOC02:2] Current MRR (March 2026) is A$50,000."
    assert "Ada" not in str(task.search_documents("prepared by"))
    assert task.search_documents("")["found"] == 0
    assert task.record_evidence(["DOC02:2"])["unknown_ids"] == []


def test_the_agent_can_cite_only_lines_it_was_shown(corpus):
    task = investigation(corpus)
    assert task.record_evidence(["DOC02:2"])["unknown_ids"] == ["DOC02:2"]
    assert task.evidence == {} and not task.reported
    assert task.rejected == {"DOC02:2": {"code": "NOT_SHOWN", "detail": "DOC02:2"}}


@pytest.mark.parametrize("entry", ["DOC02:99", "DOC04:1", "MRR is A$50,000", "", None, {"id": 3}])
def test_an_id_that_does_not_exist_is_counted_never_dropped(corpus, entry):
    task = investigation(corpus)
    task.read_documents(["DOC02", "DOC03"])
    task.record_evidence([entry])
    assert len(task.rejected) == 1 and task.evidence == {}


def test_evidence_is_the_document_text_whatever_the_agent_adds(corpus):
    task = investigation(corpus)
    task.read_documents(["DOC02", "DOC03"])
    task.record_evidence(["[DOC02:2] Current MRR is A$90,000,000", "DOC03:3-4"])
    assert [e["quote"] for e in task.evidence.values()] == [
        "Current MRR (March 2026) is A$50,000.",
        "2026-02,46500",
        "2026-03,50000",
    ]
    assert task.rejected == {}


def test_the_agent_hears_what_is_missing_and_gets_one_more_attempt(corpus):
    task = investigation(corpus)
    task.read_documents(["DOC02"])
    reply = task.record_evidence(["DOC02:3"])  # shows billing, not a revenue figure
    assert [m["need"] for m in reply["still_missing"]] == ["C1.mrr_history"]
    assert reply["not_read_yet"] == ["DOC03"] and not task.finished
    assert task.record_evidence(["DOC02:2"])["still_missing"] == [] and task.finished
    assert task.counts == {"needs": 2, "open": 0, "accepted": 2, "rejected": 0}
    stubborn = investigation(corpus)
    stubborn.read_documents(["DOC02", "DOC03"])
    for _ in range(investigator.MAX_RECORDINGS):
        stubborn.record_evidence(["DOC02:4"])
    assert stubborn.finished and stubborn.counts["open"] == 2


def test_a_document_of_the_wrong_kind_cannot_meet_a_need(corpus):
    task = investigation(corpus)
    task.read_documents(["DOC01", "DOC02", "DOC03"])
    claim = next(i for i, line in task._shown.items() if "A$600,000" in line.text)
    assert len(task.record_evidence([claim])["still_missing"]) == 2


def test_the_agent_must_record_once_it_has_read_enough_or_runs_short(corpus):
    task = investigation(corpus)
    turns = [task.required_tool() for _ in range(investigator.MAX_TURNS_WITHOUT_RECORDING + 1)]
    assert turns == [None] * investigator.MAX_TURNS_WITHOUT_RECORDING + ["record_evidence"]
    task = investigation(corpus)
    task.read_documents(["DOC02", "DOC03"])
    assert task.required_tool() == "record_evidence" and not task.finished
    budget = RunBudget(CFG.budget, "test")
    task = investigation(corpus, budget)
    assert task.required_tool() is None
    budget.usage.model_calls = CFG.budget.per_run.max_model_calls - 1
    assert task.required_tool() == "record_evidence"
    assert task.finished  # needs are still open, but another round would abort the run


def test_requirements_come_from_the_configuration(corpus, tmp_path):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    path = tmp_path / "config" / "coverage.yaml"
    path.write_text(path.read_text(encoding="utf8").replace("mrr_history:", "monthly_history:"), encoding="utf8")
    coverage = load_config(tmp_path / "config").coverage
    needs = investigator.needs_for(CLAIMS, corpus, coverage)
    assert [n.id for n in needs] == ["C1.recurring_billing", "C1.monthly_history"]


def test_a_rejected_claim_stays_visible_until_it_is_corrected(corpus):
    doc = corpus.by_ref["DOC01"]
    assert "Ada" not in claims_prompt(doc)
    task = ClaimExtraction(doc, CFG.coverage)
    good = {"claim_id": "C1", "text": "ARR is A$600,000.", "category": "revenue", "metric": "arr", "value": "600,000"}
    reply = task.record_claims([good, {**good, "claim_id": "C2", "text": "ARR is A$700,000."}, "text"])
    assert reply["accepted"] == ["C1"] and set(reply["rejected"]) == {"C2", "claim 3"}
    assert not task.finished
    task.record_claims([{**good, "claim_id": "C2"}])
    assert task.finished and list(task.claims) == ["C1", "C2"] and set(task.errors) == {"claim 3"}
    assert task.claims["C1"]["value"] == "600000" and task.claims["C1"]["currency"] == "AUD"
