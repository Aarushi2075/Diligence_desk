"""Citations: evidence always carries the source's own text, with its place in the original document.

An agent cites a line it was shown by its id, and Python copies the text from the document (`cite_line`). A figure that
Python read is cited with `validate_citation`, which checks that the source really shows that figure.
"""

from __future__ import annotations

import csv
import hashlib
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from diligence.corpus import Corpus, CorpusDoc
from diligence.extractors import Fact, currency_above, currency_hint, month_table, numbers_in, parse_money, periods_in
from diligence.redaction import MaskedText

MIN_QUOTE_CHARS = 6
_NEGATION = re.compile(
    r"\b(not|no|never|without|unsigned|non-binding|nil|none|cancelled|terminated|"
    r"withdrawn|rescinded|void)\b",
    re.I,
)
_NEGATION_EXEMPT = frozenset({"net_assets", "monthly_burn"})  # negative by nature
# An unconverted instrument still exists, so "not yet converted" supports its amount.
_OBLIGATION_METRICS = frozenset({"instrument_amount"})
_PENDING_IDIOM = re.compile(r"\bnot[ \t]+(?:yet|reflected)\b", re.I)
_QUOTE_MARKS = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'})
_DASH = re.compile(r"[‐-―]")
_TEXT_LINE = re.compile(r"\S(?:.*\S)?")

Span = tuple[int, int]


@dataclass(frozen=True)
class Place:
    page: int | None = None
    row: int | None = None


@dataclass(frozen=True)
class CitationCheck:
    code: str
    evidence: dict[str, Any] | None = None

    @property
    def ok(self) -> bool:
        return self.evidence is not None


@dataclass(frozen=True)
class Line:
    """One line of masked text, as an agent is shown it. The agent cites it by id."""

    doc: CorpusDoc
    number: int
    place: Place
    span: Span  # in the masked text of its page or row

    @property
    def id(self) -> str:
        return f"{self.doc.ref}:{self.number}"

    @property
    def text(self) -> str:
        return _masked(self.doc, self.place).text[slice(*self.span)]


def places(doc: CorpusDoc) -> list[Place]:
    if doc.kind == "pdf":
        return [Place(page=n) for n in sorted(doc.masked_pages)]
    return [Place(row=n) for n in sorted(doc.masked_rows)]


def _masked(doc: CorpusDoc, place: Place) -> MaskedText:
    return doc.masked_pages[place.page] if place.page is not None else doc.masked_rows[place.row or 0]


def numbered_lines(doc: CorpusDoc) -> list[Line]:
    """The lines of a PDF, numbered through all its pages, or the rows of a CSV with their own numbers."""
    if doc.kind == "csv":
        return [Line(doc, n, Place(row=n), (0, len(masked.text))) for n, masked in sorted(doc.masked_rows.items())]
    spans = [(place, m.span()) for place in places(doc) for m in _TEXT_LINE.finditer(_masked(doc, place).text)]
    return [Line(doc, n, place, span) for n, (place, span) in enumerate(spans, start=1)]


def is_negated(quote: str, metric: str) -> bool:
    if metric in _NEGATION_EXEMPT:
        return False
    if metric in _OBLIGATION_METRICS:
        quote = _PENDING_IDIOM.sub(" ", quote)
    return bool(_NEGATION.search(quote))


def _normalise(text: str) -> tuple[str, list[int]]:
    """Text with case, spacing, quote marks and dashes evened out, and each character's original index."""
    chars: list[str] = []
    index: list[int] = []
    for i, original in enumerate(text):
        c = _DASH.sub("-", unicodedata.normalize("NFKC", original).translate(_QUOTE_MARKS))
        if c.isspace():
            if not chars or chars[-1] == " ":
                continue
            c = " "
        for folded in c.casefold():
            chars.append(folded)
            index.append(i)
    return "".join(chars), index


def find_span(haystack: str, needle: str) -> Span | None:
    text, index = _normalise(haystack)
    wanted = _normalise(needle)[0].strip()
    start = text.find(wanted) if wanted else -1
    return None if start < 0 else (index[start], index[start + len(wanted) - 1] + 1)


def _shows_value(fact: Fact, quote: str, doc: CorpusDoc, place: Place) -> bool:
    # Cells are read one by one, so the comma in "2025-12,46500" is never taken for a thousands separator.
    in_cells = any(r.line == place.row and r.kind != "note" for r in doc.parsed.rows)
    parts = next(csv.reader([quote]), []) if in_cells else [quote]
    return any(value == fact.dvalue for part in parts for value in numbers_in(part))


def _month_cell(doc: CorpusDoc, page: int | None, quote: str, fact: Fact) -> tuple[str | None, str] | None:
    """(currency, month) if the quote is part of a month table that shows this value for exactly one such month."""
    if page is None or fact.metric not in ("mrr", "revenue") or not fact.period:
        return None
    found = {
        (currency, period)
        for period, value, currency, line in month_table(doc.parsed.pages[page - 1].text)
        if value == fact.dvalue and fact.period in (period, period[:4]) and find_span(line, quote)
    }
    return found.pop() if len(found) == 1 else None


def _document_currency(doc: CorpusDoc, page: int | None, offset: int) -> str | None:
    if page is None:
        return currency_hint(" ".join(r.raw for r in doc.parsed.rows if r.kind in ("title", "header")))
    text = doc.parsed.pages[page - 1].text
    return currency_above(text, offset) or currency_hint(text)


def _fact_problem(doc: CorpusDoc, place: Place, source: str, span: Span, fact: Fact) -> str | None:
    """Why the cited text does not show this figure, or None if it does."""
    quote = source[slice(*span)]
    cell = _month_cell(doc, place.page, quote, fact)
    if not _shows_value(fact, quote, doc, place):
        return "VALUE_MISMATCH"
    header = fact.extra.get("header", "")
    header = header if find_span(source, header) else ""
    if fact.currency:
        printed = {currency for _, currency, _, _ in parse_money(quote) if currency}
        if not printed and not header:  # a column header that Python read already names its currency
            stated = cell[0] if cell else _document_currency(doc, place.page, span[0])
            printed = {stated} if stated else set()
        if printed and fact.currency not in printed:
            return "CURRENCY_MISMATCH"
    if fact.period and cell is None:
        context = " ".join([quote, header, *(doc.parsed.header if doc.kind == "csv" else [])])
        if fact.period not in periods_in(context):
            return "PERIOD_MISMATCH"
    return "NEGATED" if is_negated(quote, fact.metric) else None


def _evidence(doc: CorpusDoc, place: Place, span: Span, masked_quote: str) -> dict[str, Any]:
    start, end = span
    locator = f"{doc.doc_key}|{place.page}|{place.row}|{start}|{end}"
    return {
        "eid": "E" + hashlib.sha256(locator.encode()).hexdigest()[:12],
        "doc_key": doc.doc_key,
        "doc_ref": doc.ref,
        "doc_id": doc.doc_id,
        "sha256": doc.parsed.sha256,
        "version_id": doc.version_id,
        "kind": doc.kind,
        "page": place.page,
        "row": place.row,
        "start": start,
        "end": end,
        "quote": (doc.parsed.text_at(page=place.page, row=place.row) or "")[start:end],
        "masked_quote": masked_quote,
        "role": doc.role,
        "independent": doc.independent,
        "limited": doc.limited,
        "bbox": _bbox(doc, place.page, span),
        "title": doc.title,
    }


def _bbox(doc: CorpusDoc, page: int | None, span: Span) -> list[int] | None:
    """The box around every printed line the quote touches."""
    if page is None:
        return None
    start, end = span
    boxes = [ln.bbox for ln in doc.parsed.pages[page - 1].lines if ln.start < end and ln.end > start and ln.bbox]
    if not boxes:
        return None
    lefts, tops, rights, bottoms = zip(*boxes, strict=True)
    return [round(v) for v in (min(lefts), min(tops), max(rights), max(bottoms))]


def validate_citation(
    corpus: Corpus, *, doc_ref: str, page: int | None, row: int | None, quote: str, fact: Fact | None = None
) -> CitationCheck:
    """Check a quote that Python took from a known page or row of the original document."""
    doc = corpus.by_ref.get(doc_ref)
    place = Place(page, row)
    if doc is None:
        return CitationCheck("WRONG_DOCUMENT")
    if place not in places(doc):
        return CitationCheck("OUT_OF_RANGE")
    if len(quote.strip()) < MIN_QUOTE_CHARS:
        return CitationCheck("QUOTE_TOO_SHORT")
    source = doc.parsed.text_at(page=page, row=row) or ""
    span = find_span(source, quote)
    if span is None:
        return CitationCheck("QUOTE_NOT_FOUND")
    if fact and (problem := _fact_problem(doc, place, source, span, fact)):
        return CitationCheck(problem)
    return CitationCheck("OK", _evidence(doc, place, span, corpus.masker.mask_str(source[slice(*span)])))


def cite_line(line: Line) -> dict[str, Any]:
    span = _masked(line.doc, line.place).original_span(*line.span)
    return _evidence(line.doc, line.place, span, line.text)


def cite_masked_quote(doc: CorpusDoc, quote: str) -> dict[str, Any] | None:
    """Evidence for words an agent copied from the masked text, or None if the document doesn't contain them."""
    for place in places(doc):
        masked = _masked(doc, place)
        if span := find_span(masked.text, quote):
            return _evidence(doc, place, masked.original_span(*span), masked.text[slice(*span)])
    return None


def bind_check(calc_inputs: list[str], evidence_ids: set[str]) -> bool:
    """True if every input of a calculation is backed by validated evidence."""
    return bool(calc_inputs) and all(e in evidence_ids for e in calc_inputs)
