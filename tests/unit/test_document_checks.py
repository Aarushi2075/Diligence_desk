"""Checks added after reviewing a full report: page counts, documents that call themselves drafts, claims
without a number, who may invest, and one contributor recorded in two documents. All rooms here are invented."""

from __future__ import annotations

from decimal import Decimal

import pytest

from diligence.agreements import names_organisation
from diligence.calculations import Operand, total
from diligence.claims import read_value, validate_claim
from diligence.corpus import Passage, extract_inventory
from diligence.evaluate import VFact, evaluate_claims, evaluate_risks
from diligence.evidence import cite
from diligence.extractors import Fact
from diligence.parsing import parse_document
from diligence.registers import ip_statements, same_contributor
from tests.fixtures.generate import _csv_bytes, _pdf_bytes
from tests.unit.test_citations_tools import CFG, _corpus


def _inventory(*lines: str) -> dict[str, tuple[str, int | None]]:
    p = parse_document(_pdf_bytes([["Data Room Index", *lines]]), "00_Index.pdf")
    return {i["doc_id"]: (i["title"], i["expected_pages"]) for i in extract_inventory(p, "00")}


def _run(room, claims=(), facts=()):
    ctx = evaluate_claims(room, CFG, list(claims), list(facts), {}, {}, [])
    return evaluate_risks(ctx)


# ---- page counts --------------------------------------------------------------------------------
def test_page_counts_are_read_from_the_list_and_removed_from_titles():
    got = _inventory("No. Document Format Pages", "01 Offer Letter PDF 3", "02 Cap Table CSV 1", "03 Lease (4 pages)")
    assert got == {"01": ("Offer Letter", 3), "02": ("Cap Table", 1), "03": ("Lease", 4)}
    assert _inventory("04 Trading Plan 12 pages") == {"04": ("Trading Plan", 12)}


@pytest.mark.parametrize("pages", ["—", "–", "-", "n/a", ""])
def test_the_file_format_is_removed_from_a_title_without_a_page_count(pages):
    got = _inventory("No. Document Format Pages", f"01 Cap Table CSV {pages}", "02 Offer Letter PDF 3")
    assert got == {"01": ("Cap Table", None), "02": ("Offer Letter", 3)}


def test_a_number_that_is_not_a_page_count_stays_in_the_title():
    assert _inventory("01 Results PDF 3") == {"01": ("Results PDF 3", None)}  # the list has no pages column
    assert _inventory("No. Document Pages", "02 Accounts 2025") == {"02": ("Accounts 2025", None)}


@pytest.mark.parametrize("listed,short", [(3, True), (2, False), (1, False)])
def test_a_file_shorter_than_listed_goes_to_review_and_cannot_fail_the_company(listed, short):
    room = _corpus(
        {
            "00_Index.pdf": _pdf_bytes([["Data Room Index", "No. Document Pages", f"01 Lease PDF {listed}"]]),
            "01_Lease.pdf": _pdf_bytes([["Lease"], ["Second page"]]),
        }
    )
    hits = [h for h in _run(room).hits if h.rule_id == "INCOMPLETE_DOCUMENT"]
    assert bool(hits) is short
    assert not CFG.policy.is_blocking("INCOMPLETE_DOCUMENT")


def test_short_documents_are_one_finding_that_names_each_with_its_counts():
    index = ["Data Room Index", "No. Document Pages", "01 Lease PDF 3", "02 Offer Letter PDF 1", "03 Handbook PDF 4"]
    room = _corpus(
        {
            "00_Index.pdf": _pdf_bytes([index]),
            "01_Lease.pdf": _pdf_bytes([["Lease"]]),
            "02_Offer_Letter.pdf": _pdf_bytes([["Offer Letter"]]),
            "03_Handbook.pdf": _pdf_bytes([["Handbook"], ["Second page"]]),
        }
    )
    result = _run(room)
    [finding] = [f for f in result.findings if "INCOMPLETE_DOCUMENT" in f["rule_ids"]]
    assert finding["title"] == "Fewer pages supplied than the inventory lists: DOC01 (1 of 3), DOC03 (2 of 4)"
    assert [result.evidence[e]["quote"] for e in finding["evidence"]] == ["01 Lease PDF 3", "03 Handbook PDF 4"]
    assert any("inventory itself may be wrong" in x for x in finding["limitations"])
    assert len([h for h in result.hits if h.rule_id == "INCOMPLETE_DOCUMENT"]) == 1


# ---- the same counterparty twice ----------------------------------------------------------------
@pytest.mark.parametrize(
    "title,name,same",
    [
        ("Contract A — Corvane Master Services Agreement", "Corvane Australia Pty Ltd", True),
        ("Contract A – Corvane Statement of Work", "Corvane Australia Pty Ltd", True),
        ("Corvane Australia Pty Ltd - Supply Agreement", "Corvane Australia Pty Ltd", True),
        ("Services Agreement (Corvane Foods)", "Corvane Foods Group Limited", True),
        ("Contract B — Corvane Foods Agreement", "Corvane Mining Pty Ltd", False),
        ("Contract B — Australia Group Services Agreement", "Corvane Australia Pty Ltd", False),
        ("Contract B — Master Services Agreement", "Corvane Services Pty Ltd", False),
        ("Customer Services Agreement", "Customer Services Ltd", False),
        ("Contract B — Tarrowby Licence", "Corvane Australia Pty Ltd", False),
    ],
)
def test_a_listed_title_is_matched_on_the_distinctive_part_of_a_company_name(title, name, same):
    assert names_organisation(title, name, CFG.coverage.risk_scanners) is same


@pytest.mark.parametrize(
    "missing,hits", [("Corvane Statement of Work Agreement", 1), ("Australia Supply Agreement", 0)]
)
def test_a_missing_agreement_with_a_known_counterparty_is_reported(missing, hits):
    index = ["Data Room Index", "01 Contract A — Corvane Master Services Agreement", f"02 Contract B — {missing}"]
    recital = "This agreement is between Tarrowby Ltd (Supplier) and Corvane Australia Pty Ltd (Customer)."
    room = _corpus(
        {
            "00_Index.pdf": _pdf_bytes([index]),
            "01_Contract_A.pdf": _pdf_bytes([["Master Services Agreement", recital]]),
        }
    )
    result = _run(room)
    found = [f for f in result.findings if "SAME_COUNTERPARTY" in f["rule_ids"]]
    assert len(found) == hits
    if hits:
        assert "DOC02 (missing)" in found[0]["title"]
        assert [result.evidence[e]["doc_ref"] for e in found[0]["evidence"]] == ["DOC01", "DOC00"]


# ---- evidence shown once ------------------------------------------------------------------------
def test_overlapping_quotes_are_shown_once_but_calculation_inputs_stay():
    text = "Customer Corvane Foods owes A$40,000"
    room = _corpus({"01_Accounts.pdf": _pdf_bytes([["Accounts", text, "Cash at bank 90,000"]])})
    ctx = evaluate_claims(room, CFG, [], [], {}, {}, [])
    quotes = ["owes A$40,000", text, "Customer Corvane Foods", "Cash at bank 90,000", text]
    part, whole, name, cash, _ = ids = ctx.cite(*(Passage(room.docs[0], q, page=1) for q in quotes))
    assert ctx.finding("RISK", "t", evidence=ids)["evidence"] == [whole, cash]
    amount = Operand(Decimal(40000), part, "AUD")
    kept = ctx.finding("RISK", "t", evidence=ids, calculations=[total([amount], "sum")])["evidence"]
    assert kept == [part, name, cash]


def test_a_line_and_a_quote_from_it_are_one_piece_of_evidence():
    line = "Target raise A$2,000,000, advertised to the public on our website"
    room = _corpus({"01_Offer.pdf": _pdf_bytes([["Fundraising Offer", line]])})
    d = room.docs[0]
    ev = cite(room, Passage(d, "Target raise A$2,000,000", page=1))
    fact = VFact(Fact("raise_target", "2000000", "AUD", None, d.ref, 1, None, "x"), ev["eid"], d.role, True, False)
    cl = {"claim_id": "C1", "text": "We are raising A$2M from wholesale investors only.", "category": "fundraising"}
    cl |= {"metric": "raise_target", "value": "2000000", "currency": "AUD"}
    result = evaluate_claims(room, CFG, [cl], [fact], {}, {ev["eid"]: ev}, []).r
    claim = next(f for f in result.findings if f["kind"] == "CLAIM")
    assert [result.evidence[e]["quote"] for e in claim["evidence"]] == [line]


# ---- registers ----------------------------------------------------------------------------------
def test_a_register_of_percentages_alone_with_declared_capital_is_still_checked():
    table = b"Cap table\nHolder,Shares,%\nFund A,,70%\nFund B,,40%\nDeclared issued capital,100,\n"
    result = _run(_corpus({"01_Cap_Table.csv": table}))
    assert result.summary["cap_total_pct"] == "110"


@pytest.mark.parametrize("title,instrument", [("File Note", False), ("Convertible Note Deed", True)])
def test_only_a_missing_instrument_can_change_ownership(title, instrument):
    table = b"Cap table\nHolder,Shares,%\nFund A,60,60%\nFund B,40,40%\n"
    index = _pdf_bytes([["Data Room Index", "01 Cap Table", f"02 {title}"]])
    result = _run(_corpus({"00_Index.pdf": index, "01_Cap_Table.csv": table}))
    assert ("OUTSTANDING_INSTRUMENT" in {h.rule_id for h in result.hits}) is instrument


# ---- documents that call themselves drafts ------------------------------------------------------
@pytest.mark.parametrize(
    "name,lines,limited",
    [
        (
            "01_Management_Accounts.pdf",
            ["Management Accounts", "These figures have not been", "audited."],
            True,
        ),
        ("01_Management_Accounts.pdf", ["Management Accounts", "Prepared by the bookkeeper."], False),
        ("01_Board_Minutes.pdf", ["Board Minutes", "DRAFT", "Present: the chair."], True),
        (
            "01_Board_Minutes.pdf",
            ["Board Minutes", "a", "b", "c", "d", "e", "The chair tabled the unaudited accounts."],
            False,
        ),
    ],
)
def test_draft_wording_inside_a_document_is_noticed(name, lines, limited):
    assert _corpus({name: _pdf_bytes([lines])}).docs[0].limited is limited


def test_weak_proof_is_a_caveat_and_not_a_review_reason():
    room = _corpus(
        {"01_Management_Accounts.pdf": _pdf_bytes([["Management Accounts", "Unaudited", "Net assets (50,000)"]])}
    )
    d = room.docs[0]
    ev = cite(room, Passage(d, "Net assets (50,000)", page=1))
    fact = VFact(Fact("net_assets", "-50000", "AUD", None, d.ref, 1, None, "x"), ev["eid"], d.role, True, True)
    ctx = evaluate_claims(room, CFG, [], [fact], {}, {ev["eid"]: ev}, [])
    res = evaluate_risks(ctx)
    f = next(f for f in res.findings if "NEGATIVE_NET_ASSETS" in f["rule_ids"])
    assert any("weaker proof" in x for x in f["limitations"])
    assert {h.rule_id for h in res.hits} == {"NEGATIVE_NET_ASSETS"}


# ---- claims without a number --------------------------------------------------------------------
def test_a_claim_with_words_for_a_value_is_kept():
    text = "The founders hold a majority stake."
    room = _corpus({"01_Investor_Claims.pdf": _pdf_bytes([["Investor Claims", text]])})
    raw = {
        "claims": [
            {
                "claim_id": "C1",
                "text": text,
                "category": "capitalisation",
                "metric": "founder_ownership_pct",
                "value": "majority",
                "page": 1,
            }
        ]
    }
    assert validate_claim(raw["claims"][0], room.docs[0], CFG.coverage)["value"] is None
    with pytest.raises(ValueError):  # a number the text does not state is still refused
        read_value(text, "founder_ownership_pct", "51")


@pytest.mark.parametrize(
    "text,metric",
    [
        ("Monthly recurring revenue has grown 2% month-over-month.", "mrr_growth_pct"),
        ("Our MRR grows 4% a month.", "mrr_growth_pct"),
        ("We are growing 4% per month.", "growth_pct"),
    ],
)
def test_the_claim_text_decides_which_growth_is_meant(text, metric):
    room = _corpus({"01 - Claims.pdf": _pdf_bytes([[text]])})
    raw = {"claim_id": "C1", "text": text, "category": "growth", "metric": "growth_pct"}
    assert validate_claim(raw, room.docs[0], CFG.coverage)["metric"] == metric


# ---- who may invest -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    "claim,offer,verdict",
    [
        ("We are raising A$2M from wholesale investors only.", "The offer is open to all.", "PARTIALLY_SUPPORTED"),
        ("We are raising A$2M from wholesale investors only.", "Terms on request.", "PARTIALLY_SUPPORTED"),
        ("We are raising A$2M from wholesale investors only.", "Only wholesale investors may apply.", "SUPPORTED"),
        ("We are raising A$2M.", "The offer is open to all.", "SUPPORTED"),
    ],
)
def test_the_investor_part_of_a_raise_claim_is_checked(claim, offer, verdict):
    room = _corpus({"01_Offer.pdf": _pdf_bytes([["Fundraising Offer", "Target raise A$2,000,000", offer]])})
    d = room.docs[0]
    ev = cite(room, Passage(d, "Target raise A$2,000,000", page=1))
    fact = VFact(Fact("raise_target", "2000000", "AUD", None, d.ref, 1, None, "x"), ev["eid"], d.role, True, False)
    cl = {"claim_id": "C1", "text": claim, "category": "fundraising", "metric": "raise_target"}
    cl |= {"value": "2000000", "currency": "AUD"}
    ctx = evaluate_claims(room, CFG, [cl], [fact], {}, {ev["eid"]: ev}, [])
    f = next(f for f in ctx.r.findings if f["kind"] == "CLAIM")
    assert f["verdict"] == verdict
    cl["value"] = None  # the same words as a claim of their own, with no amount
    f = next(f for f in evaluate_claims(room, CFG, [cl], [fact], {}, {}, []).r.findings if f["kind"] == "CLAIM")
    assert f["verdict"] == "UNVERIFIED"


# ---- one contributor, two documents -------------------------------------------------------------
def _groups(files: dict[str, bytes]) -> list[int]:
    room = _corpus(files)
    return sorted(len(g) for g in same_contributor([s for s in ip_statements(room, CFG.coverage) if s.gap]))


def test_a_gap_recorded_in_two_documents_is_one_finding():
    register = _pdf_bytes([["Personnel register", "The lead developer has no IP assignment."]])
    minutes = _pdf_bytes([["Board Minutes", "The lead developer has not signed an IP assignment."]])
    files = {"01_Personnel_IP_Register.pdf": register, "02_Board_Minutes.pdf": minutes}
    assert _groups(files) == [2]
    hits = [h for h in _run(_corpus(files)).hits if h.rule_id == "MATERIAL_IP_ASSIGNMENT_GAP"]
    assert len(hits) == 1 and hits[0].verified


def test_different_people_are_never_merged():
    table = [["Contractor register"], ["Name", "Role", "IP assignment"]]
    table += [["Wren Aldous", "Lead developer", "Not signed"], ["Tove Marsh", "Lead developer", "Not signed"]]
    assert _groups({"01_Contractor_IP_Register.csv": _csv_bytes(table)}) == [1, 1]
    designer = _pdf_bytes([["Board Minutes", "The lead designer has not signed an IP assignment."]])
    developer = _pdf_bytes([["Personnel register", "The lead developer has no IP assignment."]])
    assert _groups({"01_Personnel_IP_Register.pdf": developer, "02_Board_Minutes.pdf": designer}) == [1, 1]
