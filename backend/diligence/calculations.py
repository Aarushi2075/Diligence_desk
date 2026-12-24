"""Traceable Decimal calculations.

Every result keeps its formula and the evidence IDs of its operands. A missing value is never read as zero, and
currencies are never converted.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

MONTHS_PER_YEAR = 12


class CalcError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Operand:
    value: Decimal
    eid: str  # evidence ID the value came from
    currency: str | None = None
    period: str | None = None  # YYYY-MM, FYyyyy or None
    metric: str = ""


@dataclass
class Calc:
    operation: str
    inputs: list[str]
    formula: str
    result: str
    currency: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def D(v: Any) -> Decimal:
    """Strict Decimal conversion: floats are refused because they have already lost precision."""
    if isinstance(v, Decimal):
        return v
    if isinstance(v, float):
        raise CalcError("FLOAT_INPUT", "Floats are not accepted; use strings or Decimal.")
    if v is None:
        raise CalcError("MISSING_INPUT", "A required value is missing.")
    try:
        return Decimal(str(v).replace(",", "").strip())
    except InvalidOperation as exc:
        raise CalcError("INVALID_NUMBER", f"Not a number: {v!r}") from exc


def _rounded(v: Decimal, places: str) -> str:
    return str(v.quantize(Decimal(places), rounding=ROUND_HALF_UP))


def _require(*operands: Operand | None) -> None:
    if None in operands:
        raise CalcError("MISSING_INPUT", "A required value is missing; it is not assumed to be zero.")


def _same_currency(a: Operand, b: Operand) -> str | None:
    if a.currency == b.currency:
        return a.currency
    if a.currency is None or b.currency is None:
        raise CalcError("UNKNOWN_CURRENCY", "Currency is unknown for at least one operand.")
    codes = ", ".join(sorted((a.currency, b.currency)))
    raise CalcError("FX_MISMATCH", f"Currencies differ ({codes}); implicit FX conversion is not allowed.")


_MONTH = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")


def is_month(period: str | None) -> bool:
    return bool(_MONTH.fullmatch(period or ""))


def month_index(period: str | None) -> int:
    m = _MONTH.fullmatch(period or "")
    if not m:
        raise CalcError("PERIOD_INVALID", f"Expected a YYYY-MM month, got {period!r}.")
    return int(m[1]) * MONTHS_PER_YEAR + int(m[2]) - 1


def annualise(mrr: Operand | None) -> Calc:
    _require(mrr)
    if mrr.metric not in ("", "mrr"):
        raise CalcError("BASIS_MISMATCH", "Only monthly recurring revenue can be annualised as ARR.")
    if mrr.value < 0:
        raise CalcError("NEGATIVE_VALUE", "MRR cannot be negative.")
    month_index(mrr.period)
    return Calc(
        "annualise",
        [mrr.eid],
        f"{mrr.value} × {MONTHS_PER_YEAR}",
        str(mrr.value * MONTHS_PER_YEAR),
        mrr.currency,
        {"as_of": mrr.period, "multiplier": MONTHS_PER_YEAR},
    )


def pct_change(previous: Operand | None, current: Operand | None) -> Calc:
    _require(previous, current)
    currency = _same_currency(previous, current)
    if month_index(current.period) - month_index(previous.period) != 1:
        raise CalcError(
            "PERIOD_MISMATCH", f"Periods {previous.period} and {current.period} are not consecutive months."
        )
    if previous.value == 0:
        raise CalcError("ZERO_DIVISION", "Previous period value is zero; growth is undefined.")
    change = (current.value - previous.value) / previous.value * 100
    return Calc(
        "pct_change",
        [previous.eid, current.eid],
        f"({current.value} − {previous.value}) ÷ {previous.value} × 100",
        _rounded(change, "0.0001"),
        currency,
        {"from": previous.period, "to": current.period},
    )


def growth_series(points: list[Operand]) -> list[Calc]:
    """Month-over-month growth between consecutive months only; gaps are skipped, not bridged."""
    by_month: dict[int, Operand] = {}
    for p in sorted(points, key=lambda p: month_index(p.period)):
        known = by_month.setdefault(month_index(p.period), p)
        if known.value != p.value:
            raise CalcError("DUPLICATE_PERIOD", f"Conflicting values for {p.period}.")
    return [pct_change(by_month[a], by_month[b]) for a, b in itertools.pairwise(by_month) if b - a == 1]


def gap_pct(claimed: Operand | None, observed: Operand | None) -> Calc:
    """|claimed − observed| ÷ claimed × 100, on a comparable basis and currency."""
    _require(claimed, observed)
    currency = _same_currency(claimed, observed)
    if claimed.value <= 0:
        raise CalcError("ZERO_DIVISION", "Claimed value must be positive to compute a gap percentage.")
    difference = claimed.value - observed.value
    return Calc(
        "gap_pct",
        [claimed.eid, observed.eid],
        f"|{claimed.value} − {observed.value}| ÷ {claimed.value} × 100",
        _rounded(abs(difference) / claimed.value * 100, "0.01"),
        currency,
        {"difference": str(difference)},
    )


def total(values: list[Operand], operation: str = "sum") -> Calc:
    if not values:
        raise CalcError("MISSING_INPUT", "Nothing to total.")
    result = sum((v.value for v in values), Decimal(0))
    return Calc(operation, [v.eid for v in values], " + ".join(str(v.value) for v in values), str(result))


def runway_months(cash: Operand | None, burn: Operand | None) -> Calc:
    _require(cash, burn)
    currency = _same_currency(cash, burn)
    if burn.value <= 0:
        raise CalcError("ZERO_DIVISION", "Monthly burn must be positive to compute runway.")
    months = _rounded(cash.value / burn.value, "0.01")
    return Calc("runway", [cash.eid, burn.eid], f"{cash.value} ÷ {burn.value}", months, currency)
