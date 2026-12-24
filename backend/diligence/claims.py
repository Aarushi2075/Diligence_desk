"""Claims as the founders state them. The model proposes a claim; Python accepts it only if the claims document
contains its exact words, and reads the amount from those words."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Literal, get_args

from pydantic import BaseModel, Field, ValidationError, field_validator

from diligence.citations import find_span
from diligence.config_loader import Coverage
from diligence.corpus import CorpusDoc
from diligence.extractors import PCT, ccy_code, numbers_in, parse_money, to_decimal

Category = Literal["revenue", "growth", "contracts", "capitalisation", "fundraising", "other"]
Metric = Literal[
    "arr",
    "mrr",
    "growth_pct",
    "mrr_growth_pct",
    "signed_contracts",
    "founder_ownership_pct",
    "raise_target",
    "other",
]
CATEGORIES = get_args(Category)
METRICS = get_args(Metric)
_NUM_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "twelve": 12,
    "twenty": 20,
}


class Claim(BaseModel):
    claim_id: str = Field(pattern=r"^C\d{1,2}(\.\d{1,2})?$")
    text: str = Field(min_length=6, max_length=600)
    category: Category
    metric: Metric = "other"
    value: str | None = None
    currency: str | None = None
    parent_id: str | None = None

    @field_validator("currency", mode="before")
    @classmethod
    def _currency(cls, v: Any) -> str | None:
        """An unknown or misspelt currency is dropped, not a reason to lose the claim; the text decides."""
        return ccy_code(v) if isinstance(v, str) else None

    @field_validator("value", mode="before")
    @classmethod
    def _value(cls, v: Any) -> Any:
        return str(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


_MONEY_METRICS = {"arr", "mrr", "raise_target"}
_PCT_METRICS = {"growth_pct", "mrr_growth_pct", "founder_ownership_pct"}


def read_value(text: str, metric: str, value: str | None) -> tuple[Decimal | None, str | None]:
    """(value, currency) as the claim text itself states them. The model says which number it means; Python reads
    the amount, so "1.5", "1.5M" and "1500000" all resolve to the A$1.5M in the text. A value that is not a number
    counts as no value. Raises ValueError when the model's number is not in the text."""
    given: Decimal | None = None
    if value is not None and value.strip():
        raw = value.strip().rstrip("%").strip()
        words = _NUM_WORDS.get(raw.lower())
        money = parse_money(raw) or parse_money(f"${raw}")
        given = Decimal(words) if words is not None else money[0][0] if money else to_decimal(raw)
        if given is None or not given.is_finite():
            given = None  # words such as "most" are not a figure; the claim is kept and its text still decides
    if metric in _MONEY_METRICS:
        stated = parse_money(text)
        for amount, ccy, start, end in stated:
            digits = re.search(r"\d[\d,]*(?:\.\d+)?", text[start:end])
            if given is not None and given in (amount, to_decimal(digits.group(0)) if digits else None):
                return amount, ccy
        if given is None:
            return (stated[0][0], stated[0][1]) if len(stated) == 1 else (None, None)
    elif metric in _PCT_METRICS and given is None:
        pcts = PCT.findall(text)
        return (Decimal(pcts[0]) if len(pcts) == 1 else None), None
    elif metric == "signed_contracts" and given is None:
        counts = [n for w, n in _NUM_WORDS.items() if re.search(rf"\b{w}\b", text, re.I)]
        return (Decimal(counts[0]) if len(counts) == 1 else None), None
    if given is None:
        return None, None
    spelled = {Decimal(n) for w, n in _NUM_WORDS.items() if re.search(rf"\b{w}\b", text, re.I)}
    if given not in set(numbers_in(text)) | spelled:
        raise ValueError("value does not appear in the claim text")
    return given, None


_DEFAULT_METRIC = {
    "growth": "growth_pct",
    "contracts": "signed_contracts",
    "capitalisation": "founder_ownership_pct",
    "fundraising": "raise_target",
}


def categorise(text: str, coverage: Coverage) -> str:
    """The category whose configured keywords the claim uses most; "other" when none match or two tie."""
    hits = {
        name: sum(bool(re.search(rf"\b{re.escape(k)}s?\b", text, re.I)) for k in cat.keywords)
        for name, cat in coverage.claim_categories.items()
    }
    best = max(hits.values(), default=0)
    top = [name for name, n in hits.items() if n == best]
    return top[0] if best and len(top) == 1 else "other"


def text_by_page(doc: CorpusDoc) -> dict[int, str]:
    """The masked claims document as the claims agent sees it. A CSV counts as one page."""
    if doc.kind == "csv":
        return {1: "\n".join(masked.text for _, masked in sorted(doc.masked_rows.items()))}
    return {n: masked.text for n, masked in sorted(doc.masked_pages.items())}


def validate_claim(raw: Any, doc: CorpusDoc, coverage: Coverage) -> dict[str, Any]:
    """The claim as the document states it. Raises ValueError, with a message for the model, if it doesn't."""
    try:
        claim = Claim.model_validate(raw)
    except ValidationError as exc:
        fields = sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]})
        raise ValueError(f"invalid or missing: {', '.join(fields) or 'claim'}") from exc
    page = next((n for n, text in text_by_page(doc).items() if find_span(text, claim.text)), None)
    if page is None:
        raise ValueError("text not found verbatim in the claims document")
    if claim.category == "other":  # an unlabelled claim would otherwise skip its checks
        claim.category = categorise(claim.text, coverage)
    if claim.metric == "other":
        annual = claim.category == "revenue" and re.search(r"\bARR\b|annual\w* recurring", claim.text, re.I)
        claim.metric = "arr" if annual else _DEFAULT_METRIC.get(claim.category, "other")
    if claim.metric == "growth_pct" and re.search(r"\bMRR\b|monthly recurring revenue", claim.text, re.I):
        claim.metric = "mrr_growth_pct"  # the claim itself says which growth it means
    value, currency = read_value(claim.text, claim.metric, claim.value)
    return {
        **claim.model_dump(),
        "value": None if value is None else format(value, "f"),
        "currency": currency or claim.currency,
        "page": page if doc.kind == "pdf" else None,
        "doc_ref": doc.ref,
    }
