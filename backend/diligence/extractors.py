"""Read figures from page text and CSV rows by general financial vocabulary.

Used on the original documents, and by the fake model on the masked text it was shown.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from diligence.parsing import Row

_MONTH_NAMES = "jan feb mar apr may jun jul aug sep oct nov dec"
_MONTH_NUMBER = {name: n for n, name in enumerate(_MONTH_NAMES.split(), start=1)}

MONEY = re.compile(
    r"(?P<ccy>A\$|AU\$|US\$|NZ\$|AUD\s?|USD\s?|NZD\s?|EUR\s?|GBP\s?|€|£|\$)\s?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s?(?P<mult>k|m|bn|million|thousand|billion)?\b",
    re.I,
)
PCT = re.compile(r"(?P<num>-?\d+(?:\.\d+)?)\s?(?:%|per\s?cent|percent)", re.I)
_NUMBER = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])-?\d+(?:\.\d+)?")
_MULTIPLIED = re.compile(r"(\d+(?:\.\d+)?)\s?(k|m|million|thousand)\b", re.I)
_BRACKETED = re.compile(r"\((?:A\$|US\$|NZ\$|\$|€|£)?\s?(\d{1,3}(?:,\d{3})+(?:\.\d+)?)\)")
_MONTH_YEAR = re.compile(
    r"\b(?P<mon>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+(?P<year>20\d{2})\b",
    re.I,
)
_ISO_MONTH = re.compile(r"\b(?P<year>20\d{2})-(?P<mon>0[1-9]|1[0-2])\b")
_FINANCIAL_YEAR = re.compile(r"\bFY\s?(?P<year>20\d{2}|\d{2})\b", re.I)
_MULTIPLIER = {"k": 1000, "thousand": 1000, "m": 10**6, "million": 10**6, "bn": 10**9, "billion": 10**9}
_CURRENCY = {
    "A$": "AUD",
    "AU$": "AUD",
    "AUD": "AUD",
    "US$": "USD",
    "USD": "USD",
    "NZ$": "NZD",
    "NZD": "NZD",
    "€": "EUR",
    "EUR": "EUR",
    "£": "GBP",
    "GBP": "GBP",
}
_CURRENCY_CODE = re.compile(r"\b(AUD|USD|NZD|EUR|GBP)\b")
_UNIT = re.compile(r"(A\$|AU\$|US\$|NZ\$|\bAUD\b|\bUSD\b|\bNZD\b|\bEUR\b|\bGBP\b|€|£)(?!\s?\d)", re.I)


def ccy_code(token: str | None) -> str | None:
    """The ISO code for a currency marker. A bare '$' is ambiguous, so it has none."""
    return _CURRENCY.get((token or "").strip().upper())


def to_decimal(s: str) -> Decimal | None:
    try:
        value = Decimal(s.replace(",", "").strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def parse_money(text: str) -> list[tuple[Decimal, str | None, int, int]]:
    """(amount, currency, start, end) for each amount printed with a currency marker."""
    return [
        (
            Decimal(m["num"].replace(",", "")) * _MULTIPLIER.get((m["mult"] or "").lower(), 1),
            ccy_code(m["ccy"]),
            m.start(),
            m.end(),
        )
        for m in MONEY.finditer(text)
    ]


def numbers_in(text: str) -> list[Decimal]:
    """Every value the text could be stating: amounts, plain numbers, "1.5M" and bracketed negatives."""

    def value(digits: str) -> Decimal:
        return Decimal(digits.replace(",", ""))

    return [
        *(amount for amount, *_ in parse_money(text)),
        *(value(m[0]) for m in _NUMBER.finditer(text)),
        *(value(m[1]) * _MULTIPLIER[m[2].lower()] for m in _MULTIPLIED.finditer(text)),
        *(-value(m[1]) for m in _BRACKETED.finditer(text)),
    ]


def _unit_currencies(line: str) -> list[str]:
    """Currencies a heading or column header declares as its unit: markers with no amount attached, in order."""
    return [code for m in _UNIT.finditer(line) if (code := ccy_code(m[1]))]


def _only(values: list[str]) -> str | None:
    distinct = set(values)
    return distinct.pop() if len(distinct) == 1 else None


def currency_above(text: str, offset: int) -> str | None:
    """The unit declared by the closest line above `offset`. None if there is none or it names several currencies."""
    for line in reversed(text[:offset].split("\n")):
        if units := _unit_currencies(line):
            return _only(units)
    return None


def currency_hint(text: str) -> str | None:
    """Currency declared in a title or header such as 'Revenue (AUD)', or the only one its amounts use."""
    if m := _CURRENCY_CODE.search(text):
        return m[1]
    return _only([code for _, code, *_ in parse_money(text) if code])


def periods_in(text: str) -> list[str]:
    """Months as YYYY-MM and financial years as FYyyyy."""
    return [
        *(f"{m['year']}-{_MONTH_NUMBER[m['mon'].lower()[:3]]:02d}" for m in _MONTH_YEAR.finditer(text)),
        *(f"{m['year']}-{m['mon']}" for m in _ISO_MONTH.finditer(text)),
        *(f"FY{m['year'] if len(m['year']) == 4 else '20' + m['year']}" for m in _FINANCIAL_YEAR.finditer(text)),
    ]


@dataclass
class Fact:
    metric: str
    value: str
    currency: str | None
    period: str | None
    doc_ref: str
    page: int | None
    row: int | None
    quote: str
    label: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def dvalue(self) -> Decimal:
        return Decimal(self.value)


_MRR = re.compile(r"\bMRR\b|monthly recurring revenue", re.I)
_NOT_ACTUAL = re.compile(r"not yet|forecast|target", re.I)
_RAISE = re.compile(r"target raise|raising|raise of|seeking to raise|round size", re.I)
_INSTRUMENT = re.compile(r"\bsafe\b|convertible note|simple agreement for future equity", re.I)
_INSTRUMENT_AMOUNT = re.compile(r"purchase amount|outstanding|investment amount|principal", re.I)
_INCORPORATED = re.compile(r"incorporated(?: on)?\s+(\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]+\s+\d{4})", re.I)


def extract_lines(doc_ref: str, page: int | None, text: str, ccy_default: str | None = None) -> list[Fact]:
    """Facts that one sentence states by itself."""
    facts: list[Fact] = []

    def add(metric: str, value: Any, currency: str | None, period: str | None, line: str) -> None:
        facts.append(Fact(metric, str(value), currency, period, doc_ref, page, None, line))

    for line in filter(None, map(str.strip, text.split("\n"))):
        if money := parse_money(line):
            amount, currency, *_ = money[0]
            months = [p for p in periods_in(line) if not p.startswith("FY")]
            if _MRR.search(line) and len(months) == 1 and not _NOT_ACTUAL.search(line):
                add("mrr", amount, currency or ccy_default, months[0], line)
            if _RAISE.search(line):
                add("raise_target", amount, currency or ccy_default, None, line)
            if _INSTRUMENT.search(line) and _INSTRUMENT_AMOUNT.search(line):
                add("instrument_amount", amount, currency, None, line)
        if m := _INCORPORATED.search(line):
            add("incorporation_date", _iso_date(m[1]), None, None, line)
    return facts


def _iso_date(s: str) -> str:
    """'9 March 2024' as 2024-03-09. Anything else is returned as printed."""
    m = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", s)
    month = _MONTH_NUMBER.get(m[2].lower()[:3]) if m else None
    return f"{m[3]}-{month:02d}-{int(m[1]):02d}" if m and month else s


_MON = _MONTH_NAMES.replace(" ", "|")
_AMOUNT = r"\(?-?(?:A\$|US\$|NZ\$|\$|€|£)?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?"
_MONTH_ROW = re.compile(rf"^(?:(?:{_MON})[a-z]*\.?\s+{_AMOUNT}\s*)+$", re.I)
_MONTH_CELL = re.compile(rf"({_MON})[a-z]*\.?\s+({_AMOUNT})", re.I)
_LABELLED_AMOUNTS = re.compile(rf"^(?P<label>.*?[A-Za-z)].*?)\s+(?P<amounts>{_AMOUNT}(?:\s+{_AMOUNT})*)$")
_STATEMENT_LABELS = {
    "cash": re.compile(r"^(?:cash(?: at bank| balance| on hand| and cash equivalents)|closing cash)\b", re.I),
    "monthly_burn": re.compile(
        r"^(?:average\s+)?(?:monthly\s+(?:net\s+|cash\s+)*burn|(?:net\s+|cash\s+)*burn per month)", re.I
    ),
    "net_assets": re.compile(r"^(?:net assets|total equity)\b", re.I),
}
_REVENUE_LINE = re.compile(r"\b(?:total |annual )?revenue\b", re.I)
_REVENUE_LABEL = re.compile(r"^(?:total\s+)?revenue\b", re.I)
_YEAR_COLUMN = re.compile(r"\b(?:FY|CY)\s?20\d{2}\b")


def _signed(amount: str) -> Decimal:
    value = Decimal(re.sub(r"[^\d.]", "", amount))
    return -value if amount.startswith("(") or "-" in amount else value


def month_table(text: str) -> list[tuple[str, Decimal, str | None, str]]:
    """(period, value, currency, line) from rows like 'Jan 46,000  Feb 47,500'. The year must come from an MRR
    heading above that names exactly one year; without it the months are ambiguous and nothing is returned."""
    out: list[tuple[str, Decimal, str | None, str]] = []
    year: str | None = None
    currency: str | None = None
    in_rows = False
    for line in map(str.strip, text.split("\n")):
        if year and _MONTH_ROW.match(line):
            in_rows = True
            out += [
                (f"{year}-{_MONTH_NUMBER[m[1].lower()]:02d}", _signed(m[2]), currency, line)
                for m in _MONTH_CELL.finditer(line)
            ]
            continue
        if in_rows:
            year, currency, in_rows = None, None, False
        if _MRR.search(line):
            if not parse_money(line):
                year = _only(re.findall(r"\b20\d{2}\b", line)) or year
            currency = _only(_unit_currencies(line)) or currency
    return out


@dataclass(frozen=True)
class _YearColumns:
    header: str
    periods: list[str]
    units: list[str]

    def currency(self, column: int) -> str | None:
        return self.units[column] if len(self.units) == len(self.periods) else _only(self.units)


def extract_statement(doc_ref: str, page: int, text: str) -> list[Fact]:
    """Facts from financial statements printed as text: month tables, balance-sheet lines, annual revenue."""
    facts = [Fact("mrr", str(v), c, p, doc_ref, page, None, line) for p, v, c, line in month_table(text)]

    def add(line: str, metric: str, value: Decimal, currency: str | None, period: str | None, **more: Any) -> None:
        facts.append(Fact(metric, str(value), currency, period, doc_ref, page, None, line, **more))

    columns: _YearColumns | None = None
    offset = 0
    for raw in text.split("\n"):
        line, start = raw.strip(), offset
        offset += len(raw) + 1
        money = parse_money(line)
        years = _YEAR_COLUMN.findall(line)
        if len(years) >= 2 and not money:
            columns = _YearColumns(line, [y.replace(" ", "").upper() for y in years], _unit_currencies(line))
            continue
        fys = [p for p in periods_in(line) if p.startswith("FY")]
        if len(fys) == 1 and len(money) == 1 and _REVENUE_LINE.search(line) and "recurring" not in line.lower():
            add(line, "revenue", money[0][0], money[0][1], fys[0])
            continue
        m = _LABELLED_AMOUNTS.match(line)
        if not m:
            continue
        label, amounts = m["label"], [_signed(a) for a in m["amounts"].split()]
        if _REVENUE_LABEL.match(label) and columns and len(columns.periods) == len(amounts):
            for i, (period, value) in enumerate(zip(columns.periods, amounts, strict=True)):
                if period.startswith("FY"):
                    extra = {"header": columns.header}
                    add(line, "revenue", value, columns.currency(i), period, label=label, extra=extra)
            continue
        metric = next((k for k, pattern in _STATEMENT_LABELS.items() if pattern.search(label)), None)
        if metric and len(amounts) == 1:  # with several columns it is unclear which is current, so none is used
            value = abs(amounts[0]) if metric == "monthly_burn" else amounts[0]
            add(line, metric, value, money[-1][1] if money else currency_above(text, start), None, label=label)
    return facts


_TABLE_LABELS = {
    "cash": re.compile(r"^(?:cash(?: at bank| balance| on hand)?|closing cash)\b", re.I),
    "monthly_burn": re.compile(r"\bburn\b", re.I),
    "net_assets": re.compile(r"^(?:net assets|total equity)\b", re.I),
    "revenue": _REVENUE_LABEL,
}
# A register row that states the capital itself, not a holder.
_CAPITAL_ROW = re.compile(
    r"^(?:declared|authori[sz]ed|total)\b.*\b(?:capital|shares?|securities)\b|\bissued\s*(?:&|and)\s*reserved\b|"
    r"^(?:issued|share)\s+(?:share\s+)?capital\b|^shares on issue\b",
    re.I,
)
_CAPITAL_NOTE = re.compile(r"(?:total|issued)\s+shares[^0-9]{0,40}([\d,]{4,})|([\d,]{4,})\s+shares\s+on\s+issue", re.I)


def column(header: list[str], pattern: str) -> int | None:
    return next((i for i, h in enumerate(header) if re.search(pattern, h, re.I)), None)


def cell(row: Row, index: int | None) -> str:
    return row.cells[index] if index is not None and index < len(row.cells) else ""


@dataclass(frozen=True)
class Holding:
    row: Row
    label: str
    pct: Decimal | None  # as entered, never normalised
    shares: Decimal | None
    declared: bool = False  # states the total capital, so it is not a holder


def holdings(rows: list[Row]) -> list[Holding]:
    """The rows of an ownership table, then any total its notes declare. Empty if there is no percentage column."""
    header = next((r.cells for r in rows if r.kind == "header"), [])
    pct = column(header, r"%|percent|ownership")
    if pct is None:
        return []
    shares = column(header, r"\bshares\b|units|securities")
    holder = column(header, r"holder|name|investor") or 0
    out = []
    for r in rows:
        if r.kind in ("data", "total"):
            label = cell(r, holder)
            percent = to_decimal(cell(r, pct).replace("%", ""))
            declared = bool(_CAPITAL_ROW.search(label or cell(r, 0)))
            out.append(Holding(r, label, percent, to_decimal(cell(r, shares)), declared))
    for r in rows:
        if r.kind == "note" and (m := _CAPITAL_NOTE.search(r.raw)):
            out.append(Holding(r, "", None, to_decimal(m[1] or m[2]), declared=True))
    return out


def extract_table(doc_ref: str, rows: list[dict[str, Any]], title: str = "") -> list[Fact]:
    """Facts from a CSV. `rows` items: {line, cells, kind, raw}."""
    table = [Row(**r) for r in rows]
    header = next((r.cells for r in table if r.kind == "header"), None)
    if header is None:
        return []
    currency = currency_hint(title) or currency_hint(" ".join(header))
    facts = [
        *_monthly_revenue(doc_ref, header, table, currency),
        *_labelled_rows(doc_ref, header, table, currency),
        *_ownership(doc_ref, header, table),
    ]
    for r in table:
        if r.kind in ("note", "title"):
            for f in extract_lines(doc_ref, None, r.raw, currency):
                f.row = r.line
                facts.append(f)
    return facts


def _row_fact(doc_ref: str, row: Row, metric: str, value: Decimal, currency: str | None = None, **more: Any) -> Fact:
    return Fact(metric, str(value), currency, more.pop("period", None), doc_ref, None, row.line, row.raw, **more)


def _monthly_revenue(doc_ref: str, header: list[str], rows: list[Row], currency: str | None) -> Iterator[Fact]:
    month = column(header, r"\b(month|period)\b")
    recurring = [i for i, h in enumerate(header) if re.search(r"\bmrr\b|recurring", h, re.I)]
    if month is None or not recurring:
        return
    total = next((i for i in recurring if "total" in header[i].lower()), None)
    parts = [total] if total is not None else recurring
    for r in rows:
        periods = periods_in(cell(r, month))
        values = [to_decimal(cell(r, i)) for i in parts]
        if r.kind == "data" and periods and None not in values:
            yield _row_fact(doc_ref, r, "mrr", sum(values, Decimal(0)), currency, period=periods[0])


def _labelled_rows(doc_ref: str, header: list[str], rows: list[Row], currency: str | None) -> Iterator[Fact]:
    for r in rows:
        if r.kind not in ("data", "total"):  # "Total revenue" is classified as a total
            continue
        label = cell(r, 0)
        metric = next((k for k, pattern in _TABLE_LABELS.items() if pattern.search(label)), None)
        if metric == "revenue":
            for i, h in enumerate(header[1:], start=1):
                periods, value = periods_in(h), to_decimal(cell(r, i))
                if periods and value is not None:
                    yield _row_fact(doc_ref, r, metric, value, currency, period=periods[0], label=label)
        elif metric:
            values = [v for c in r.cells[1:] if (v := to_decimal(c)) is not None]
            if values:
                yield _row_fact(doc_ref, r, metric, values[-1], currency, label=label)


def _ownership(doc_ref: str, header: list[str], rows: list[Row]) -> Iterator[Fact]:
    if column(header, r"\bshares\b|units|securities|holder") is None:
        return  # percentages of something else
    for h in holdings(rows):
        if h.declared:
            if h.shares is not None:
                yield _row_fact(doc_ref, h.row, "declared_shares", h.shares)
        elif h.row.kind == "data":
            if h.pct is not None:
                yield _row_fact(doc_ref, h.row, "ownership_pct", h.pct, label=h.label)
            if h.shares is not None:
                yield _row_fact(doc_ref, h.row, "shares", h.shares, label=h.label)
