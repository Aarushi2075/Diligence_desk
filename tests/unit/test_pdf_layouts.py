"""Evidence printed as PDF tables, claims read from their own text, and masking of names in those layouts."""

from __future__ import annotations

from decimal import Decimal

import pytest

from diligence.agreements import analyse_agreements
from diligence.claims import categorise, read_value
from diligence.extractors import extract_statement, month_table
from diligence.redaction import Masker, build_dictionary
from diligence.registers import ip_statements, ownership_register
from tests.fixtures.generate import _pdf_bytes
from tests.unit.test_citations_tools import CFG, _corpus


@pytest.mark.parametrize("given", ["3.4", "3.4M", "A$3.4M", "3400000", "3,400,000", None])
def test_claim_amount_is_read_from_the_claim_text(given):
    assert read_value("We have A$3.4M ARR.", "arr", given) == (Decimal(3_400_000), "AUD")


def test_claim_value_that_is_not_in_the_text_is_rejected():
    with pytest.raises(ValueError):
        read_value("We have A$3.4M ARR.", "arr", "9000000")
    # Words are not a figure: the claim stays and its own text decides.
    assert read_value("We have three signed contracts.", "signed_contracts", "lots") == (Decimal(3), None)


def test_claim_value_is_not_guessed_when_several_are_stated():
    assert read_value("ARR rose from A$1M to A$2M.", "arr", None) == (None, None)
    assert read_value("We have four signed contracts.", "signed_contracts", None)[0] == 4


def test_month_table_needs_a_single_year_above_it():
    rows = "Jan 41,000 Feb 42,500\nMar 43,000"
    assert [(p, v) for p, v, _, _ in month_table(f"MRR by month - 2026 (A$)\n{rows}")] == [
        ("2026-01", 41000),
        ("2026-02", 42500),
        ("2026-03", 43000),
    ]
    assert month_table(f"MRR by month\n{rows}") == []
    assert month_table(f"MRR 2025 and 2026\n{rows}") == []


def test_statement_lines_keep_sign_and_nearest_currency():
    text = "Revenue in USD\nBalance sheet (A$)\nCash at bank 300,000\nNet assets (45,000)\nMonthly burn (2026) (60,000)"
    got = {f.metric: (f.value, f.currency) for f in extract_statement("DOC03", 1, text)}
    assert got == {"cash": ("300000", "AUD"), "net_assets": ("-45000", "AUD"), "monthly_burn": ("60000", "AUD")}


def test_statement_with_several_columns_is_not_guessed():
    assert extract_statement("DOC03", 1, "Balance sheet (A$)\nCash at bank 300,000 250,000") == []


def test_side_by_side_signatures_and_prose_mentions():
    room = _corpus(
        {
            "01_Supply_Agreement.pdf": _pdf_bytes(
                [
                    [
                        "Supply Agreement",
                        "Signed for Alpha Pty Ltd Signed for Beta Ltd",
                        "Signature: ______ Signature: J. Doe",
                    ]
                ]
            ),
            "02_Letter_of_Intent.pdf": _pdf_bytes(
                [["Letter of Intent", "No fees until a contract is", "executed by both parties."]]
            ),
        }
    )
    supply, letter = analyse_agreements(room, CFG.coverage)
    assert [b.signed for b in supply.blocks] == [False, True] and supply.executed is False
    assert letter.blocks == []


def test_declared_capital_row_is_not_a_holder():
    room = _corpus(
        {
            "01_Cap_Table.csv": b"Cap table\nHolder,Shares,%\nFund A,60,60%\nFund B,40,40%\n"
            b"Declared issued & reserved capital,100,100%\nNote: A US$250,000 SAFE remains outstanding.\n"
        }
    )
    holdings = [h for h, _ in ownership_register(room)]
    assert sum(h.pct for h in holdings if not h.declared) == 100
    assert [h.shares for h in holdings if h.declared] == [100]
    assert room.docs[0].parsed.rows[-1].kind == "note"


@pytest.mark.parametrize(
    "line,gap,material",
    [
        ("The lead developer has no assignment of intellectual property.", True, True),
        ("T. Ng Lead developer Contractor No - contract has no IP assignment", True, True),
        ("Two designers: IP assignment not confirmed", True, False),
        ("The lead developer has signed an assignment of intellectual property.", False, False),
        ("There are no gaps in IP assignment for lead staff.", False, False),
        ("No IP assignments have been independently verified.", False, False),
    ],
)
def test_ip_statements_in_a_pdf_register(line, gap, material):
    room = _corpus({"01_Personnel_IP_Register.pdf": _pdf_bytes([["Personnel register", line]])})
    found = [s for s in ip_statements(room, CFG.coverage) if s.gap]
    assert bool(found) is gap
    if gap:
        assert found[0].material is material


def test_names_are_masked_in_every_layout():
    text = (
        "Present: Wren Aldous (Chair), Tove Marsh. In attendance: the bookkeeper.\n"
        "Idris Vale - Co-founder & CTO. Leads the team.\nPell Harrow Director 3 May 2024\n"
        "Name: [to be completed] Name: Sorrel Finch\nSignature: ____ Signature: S. Finch\n"
        "K. Brandt Retail 50,000\nMr Sorrel Finch represents Finch Global Holdings Ltd."
    )
    table = (["Holder", "Shares"], [["Juno Pike (Founder)", "10"], ["Northern Seed Fund", "5"]])
    masker = Masker(build_dictionary([text], [table]))
    out = masker.mask_str(text + "\nJuno Pike")
    for name in ["Aldous", "Tove", "Marsh", "Idris", "Vale", "Pell", "Harrow", "Sorrel", "S. Finch", "Brandt", "Juno"]:
        assert name not in out, name
    assert "Finch Global Holdings Ltd" in out  # organisations are not people
    assert masker.d.people["S. Finch"] == masker.d.people["Sorrel Finch"]
    assert masker.mask_str("Northern Seed Fund") == "Northern Seed Fund"


@pytest.mark.parametrize(
    "text,want",
    [
        ("The founders hold a majority stake.", "capitalisation"),
        ("We have five signed customer agreements.", "contracts"),
        ("Our office has a lovely view.", "other"),
    ],
)
def test_a_claim_the_model_left_unlabelled_is_categorised_from_config(text, want):
    assert categorise(text, CFG.coverage) == want
