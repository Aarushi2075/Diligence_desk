"""Citation checks on a small synthetic corpus."""

from __future__ import annotations

from pathlib import Path

import pytest

from diligence.citations import (
    bind_check,
    cite_line,
    cite_masked_quote,
    find_span,
    is_negated,
    numbered_lines,
    validate_citation,
)
from diligence.config_loader import load_config
from diligence.corpus import Corpus, extract_inventory
from diligence.extractors import Fact
from diligence.parsing import doc_id_from_filename, parse_document
from tests.fixtures.generate import _csv_bytes, _pdf_bytes

ROOT = Path(__file__).resolve().parents[2]
CFG = load_config(ROOT / "config")


def _corpus(files: dict[str, bytes]) -> Corpus:
    recs, parsed = [], {}
    for name, data in files.items():
        p = parse_document(data, name)
        k = p.sha256[:16]
        parsed[k] = p
        recs.append({"doc_key": k, "doc_id": doc_id_from_filename(name), "filename": name, "object_key": f"raw/x/{k}"})
    inv_rec = next((r for r in recs if r["doc_id"] == "00"), None)
    inv = extract_inventory(parsed[inv_rec["doc_key"]], "00") if inv_rec else []
    return Corpus.build(recs, parsed, CFG.coverage, inv)


@pytest.fixture(scope="module")
def corpus() -> Corpus:
    return _corpus(
        {
            "00 - Data Room Index.pdf": _pdf_bytes(
                [
                    [
                        "Data Room Index",
                        "01  Founder Claims",
                        "02  Billing Summary",
                        "03  Revenue History",
                        "04  Missing Agreement",
                    ]
                ]
            ),
            "01 - Founder Claims.pdf": _pdf_bytes(
                [["Founder Claims", "Prepared by Ada Quill (ada@x.example).", "1. ARR is A$900,000."]]
            ),
            "02 - Billing Summary.pdf": _pdf_bytes(
                [
                    [
                        "Billing Summary",
                        "Current MRR (March 2026) is A$50,000.",
                        "Billing is not finalised for April 2026.",
                    ],
                    ["Monthly detail", "February 2026: MRR A$46,500"],
                ]
            ),
            "03 - Revenue History.csv": _csv_bytes(
                [
                    ["Revenue History (AUD)"],
                    ["Month", "MRR"],
                    ["2026-02", "46500"],
                    ["2026-03", "50000"],
                    ["Note: from billing"],
                ]
            ),
        }
    )


def fact(**kw) -> Fact:
    base = dict(
        metric="mrr",
        value="50000",
        currency="AUD",
        period="2026-03",
        doc_ref="DOC02",
        page=1,
        row=None,
        quote="Current MRR (March 2026) is A$50,000.",
    )
    base.update(kw)
    return Fact(**base)


def test_missing_document_detected(corpus):
    assert [m["doc_id"] for m in corpus.missing] == ["04"]


PAGE_1 = {"doc_ref": "DOC02", "page": 1, "row": None}
MRR_LINE = "Current MRR (March 2026) is A$50,000."


def test_python_citation_resolves_to_the_original_text(corpus):
    chk = validate_citation(corpus, **PAGE_1, quote="current mrr (march 2026) is a$50,000.", fact=fact())
    assert chk.ok, chk.code
    assert chk.evidence["quote"] == MRR_LINE
    assert chk.evidence["eid"].startswith("E") and len(chk.evidence["eid"]) == 13
    assert chk.evidence["bbox"]


def test_a_quote_over_two_lines_gets_a_box_around_both():
    corpus = _corpus({"02 - Terms.pdf": _pdf_bytes([["This offer is not binding on", "either party until signed."]])})
    page = {"doc_ref": "DOC02", "page": 1, "row": None}
    first = validate_citation(corpus, **page, quote="This offer is not binding on").evidence["bbox"]
    second = validate_citation(corpus, **page, quote="either party until signed.").evidence["bbox"]
    both = validate_citation(corpus, **page, quote="not binding on either party").evidence["bbox"]
    assert both == [min(first[0], second[0]), first[1], max(first[2], second[2]), second[3]]


@pytest.mark.parametrize(
    "change,code",
    [
        ({"doc_ref": "DOC04"}, "WRONG_DOCUMENT"),  # listed, never supplied
        ({"doc_ref": "DOC99"}, "WRONG_DOCUMENT"),
        ({"page": 9}, "OUT_OF_RANGE"),
        ({"page": None, "row": 3}, "OUT_OF_RANGE"),  # a PDF has no rows
        ({"page": None}, "OUT_OF_RANGE"),
        ({"quote": "MRR"}, "QUOTE_TOO_SHORT"),
        ({"quote": "Current MRR (March 2026) is A$55,000."}, "QUOTE_NOT_FOUND"),
        ({"fact": fact(value="60000")}, "VALUE_MISMATCH"),
        ({"fact": fact(currency="USD")}, "CURRENCY_MISMATCH"),
        ({"fact": fact(period="2026-04")}, "PERIOD_MISMATCH"),
        (
            {
                "quote": "Billing is not finalised for April 2026.",
                "fact": fact(value="2026", period="2026-04", currency=None),
            },
            "NEGATED",
        ),
    ],
)
def test_citation_rejections(corpus, change, code):
    chk = validate_citation(corpus, **{**PAGE_1, "quote": MRR_LINE, "fact": fact(), **change})
    assert not chk.ok and chk.code == code


def test_csv_cells_are_read_one_by_one_and_the_title_gives_the_currency(corpus):
    row = {"doc_ref": "DOC03", "page": None, "row": 3, "quote": "2026-02,46500"}
    assert validate_citation(corpus, **row, fact=fact(value="46500", period="2026-02")).ok
    usd = fact(value="46500", period="2026-02", currency="USD")
    assert validate_citation(corpus, **row, fact=usd).code == "CURRENCY_MISMATCH"
    assert validate_citation(corpus, **{**row, "row": 99}).code == "OUT_OF_RANGE"


def test_lines_are_numbered_through_a_pdf_and_by_row_in_a_csv(corpus):
    pdf, table = numbered_lines(corpus.by_ref["DOC02"]), numbered_lines(corpus.by_ref["DOC03"])
    assert [line.number for line in pdf] == list(range(1, len(pdf) + 1))
    assert {line.place.page for line in pdf} == {1, 2}
    assert [(line.id, line.place.row) for line in table] == [(f"DOC03:{n}", n) for n in range(1, len(table) + 1)]
    for line in [*pdf, *table]:
        source = line.doc.parsed.text_at(page=line.place.page, row=line.place.row)
        cited = cite_line(line)
        assert cited["quote"] == source[cited["start"] : cited["end"]] and cited["quote"].strip()


def test_masked_text_maps_back_to_the_original(corpus):
    claims = corpus.by_ref["DOC01"]
    line = next(line for line in numbered_lines(claims) if "Prepared" in line.text)
    assert "PERSON_1" in line.text and "Ada" not in line.text
    assert "Ada Quill" in cite_line(line)["quote"] and "Ada" not in cite_line(line)["masked_quote"]
    assert cite_masked_quote(claims, "Prepared by PERSON_1")["quote"] == "Prepared by Ada Quill"
    assert cite_masked_quote(claims, "Prepared by PERSON_2") is None


def test_helpers():
    assert find_span("Hello   World’s", "world's") == (8, 15)
    assert find_span("abc", "") is None
    assert bind_check(["E1", "E2"], {"E1", "E2", "E3"}) and not bind_check(["E1", "E9"], {"E1"})
    assert not bind_check([], {"E1"})


def test_negation_scope_for_obligations():
    # A pending obligation still exists: "not yet converted" supports the outstanding amount.
    assert not is_negated("Note: outstanding SAFE of US$180,000 not yet converted.", "instrument_amount")
    # Any other negation still blocks support, for obligations and everything else.
    assert is_negated("The SAFE of US$180,000 was cancelled.", "instrument_amount")
    assert is_negated("No convertible notes of US$180,000 are outstanding.", "instrument_amount")
    assert is_negated("Revenue of A$10,000 not yet received.", "revenue")
    assert is_negated("MRR is not A$50,000.", "mrr")
    # Negative-framed metrics are exempt.
    assert not is_negated("Net assets are negative (A$-20,000), not positive.", "net_assets")
