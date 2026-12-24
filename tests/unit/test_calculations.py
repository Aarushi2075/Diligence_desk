from decimal import Decimal

import pytest

from diligence.calculations import (
    CalcError,
    D,
    Operand,
    annualise,
    gap_pct,
    growth_series,
    month_index,
    pct_change,
    runway_months,
    total,
)


def op(v, eid="E1", ccy="AUD", period=None, metric=""):
    return Operand(Decimal(v), eid, ccy, period, metric)


@pytest.mark.parametrize("mrr,expected", [("53000", "636000"), ("12345.5", "148146.0"), ("0", "0")])
def test_annualise(mrr, expected):
    c = annualise(op(mrr, period="2026-03", metric="mrr"))
    assert c.result == expected and c.inputs == ["E1"] and c.operation == "annualise"
    assert c.extra["as_of"] == "2026-03"


def test_annualise_rejects_wrong_basis_missing_and_negative():
    with pytest.raises(CalcError) as e:
        annualise(op("100", period="2026-01", metric="revenue"))
    assert e.value.code == "BASIS_MISMATCH"
    with pytest.raises(CalcError) as e:
        annualise(None)
    assert e.value.code == "MISSING_INPUT"
    with pytest.raises(CalcError) as e:
        annualise(op("-1", period="2026-01", metric="mrr"))
    assert e.value.code == "NEGATIVE_VALUE"
    with pytest.raises(CalcError) as e:
        annualise(op("1", period="FY2022", metric="mrr"))
    assert e.value.code == "PERIOD_INVALID"


def test_pct_change_and_errors():
    c = pct_change(op("61000", "A", period="2026-05"), op("62300", "B", period="2026-06"))
    assert c.result == "2.1311"
    with pytest.raises(CalcError) as e:
        pct_change(op("1", period="2026-09"), op("2", period="2026-11"))
    assert e.value.code == "PERIOD_MISMATCH"
    with pytest.raises(CalcError) as e:
        pct_change(op("0", period="2026-10"), op("2", period="2026-11"))
    assert e.value.code == "ZERO_DIVISION"
    with pytest.raises(CalcError) as e:
        pct_change(op("1", ccy="AUD", period="2026-10"), op("2", ccy="USD", period="2026-11"))
    assert e.value.code == "FX_MISMATCH"
    with pytest.raises(CalcError) as e:
        pct_change(op("1", ccy=None, period="2026-10"), op("2", ccy="USD", period="2026-11"))
    assert e.value.code == "UNKNOWN_CURRENCY"


def test_year_boundary_is_consecutive():
    assert pct_change(op("100", period="2025-12"), op("110", period="2026-01")).result == "10.0000"


def test_growth_series_skips_gaps_and_detects_conflicts():
    pts = [op("100", "a", period="2026-01"), op("110", "b", period="2026-02"), op("130", "c", period="2026-04")]
    out = growth_series(pts)
    assert len(out) == 1 and out[0].extra == {"from": "2026-01", "to": "2026-02"}
    dup_same = [op("100", "a", period="2026-01"), op("100", "a2", period="2026-01"), op("120", "b", period="2026-02")]
    assert growth_series(dup_same)[0].result == "20.0000"
    with pytest.raises(CalcError) as e:
        growth_series([op("100", period="2026-01"), op("101", period="2026-01")])
    assert e.value.code == "DUPLICATE_PERIOD"


@pytest.mark.parametrize(
    "claimed,observed,expected",
    [("1500000", "900000", "40.00"), ("1000", "1000", "0.00"), ("1000", "1200", "20.00"), ("3", "1", "66.67")],
)
def test_gap_pct(claimed, observed, expected):
    assert gap_pct(op(claimed, "C"), op(observed, "O")).result == expected


def test_gap_pct_rejects_zero_claim_and_fx():
    with pytest.raises(CalcError) as e:
        gap_pct(op("0"), op("1"))
    assert e.value.code == "ZERO_DIVISION"
    with pytest.raises(CalcError) as e:
        gap_pct(op("10", ccy="AUD"), op("10", ccy="USD"))
    assert e.value.code == "FX_MISMATCH"
    with pytest.raises(CalcError):
        gap_pct(None, op("1"))


def test_total_and_runway():
    t = total([op("48", "a"), op("35", "b"), op("24", "c")], "sum_pct")
    assert t.result == "107" and t.inputs == ["a", "b", "c"]
    with pytest.raises(CalcError):
        total([])
    assert runway_months(op("360000"), op("80000")).result == "4.50"
    with pytest.raises(CalcError) as e:
        runway_months(op("1"), op("0"))
    assert e.value.code == "ZERO_DIVISION"
    with pytest.raises(CalcError) as e:
        runway_months(op("1", ccy="AUD"), op("1", ccy="NZD"))
    assert e.value.code == "FX_MISMATCH"


def test_strict_decimal_conversion():
    assert D("1,234.50") == Decimal("1234.50")
    assert D(Decimal("2")) == Decimal("2")
    for bad, code in ((1.5, "FLOAT_INPUT"), (None, "MISSING_INPUT"), ("abc", "INVALID_NUMBER")):
        with pytest.raises(CalcError) as e:
            D(bad)
        assert e.value.code == code


def test_month_index():
    assert month_index("2026-01") - month_index("2025-12") == 1
    with pytest.raises(CalcError):
        month_index("2026-13")
