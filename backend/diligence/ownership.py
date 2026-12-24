"""Check the ownership register against itself: totals, declared capital and instruments it leaves out."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from diligence.calculations import Calc, Operand, total
from diligence.findings import Evaluation, Finding
from diligence.parsing import normalise
from diligence.registers import founders, ownership_register

BASIS = "Register percentages as entered"


@dataclass
class OwnershipReview:
    total: Decimal
    founder_pct: Decimal | None = None
    total_is_valid: bool = True
    has_instruments: bool = False
    calculations: list[Calc] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    issues: list[tuple[str, bool, str]] = field(default_factory=list)  # rule, verified, detail

    @property
    def observed(self) -> dict[str, str | None]:
        founder_pct = None if self.founder_pct is None else str(self.founder_pct)
        return {"founder_pct_as_entered": founder_pct, "register_total_pct": str(self.total)}

    def report_issues(self, ctx: Evaluation, finding: Finding) -> None:
        for rule_id, verified, detail in self.issues:
            ctx.hit(finding, rule_id, verified=verified, detail=detail)


def review_ownership(ctx: Evaluation) -> OwnershipReview | None:
    """None when no register states percentages."""
    register = [(h, next(iter(ctx.cite(passage)), "")) for h, passage in ownership_register(ctx.corpus)]
    holders = [(h, eid) for h, eid in register if not h.declared]
    if not holders:
        return None

    percentages = total([Operand(h.pct, eid) for h, eid in holders], "sum_pct")
    review = OwnershipReview(
        total=Decimal(percentages.result),
        calculations=[percentages],
        evidence=[eid for _, eid in holders if eid],
        limitations=["Percentages are as entered in the register; not normalised and no dilution is projected."],
    )
    ctx.r.summary["cap_total_pct"] = percentages.result

    names = founders(ctx.corpus, ctx.coverage)
    held_by_founders = [
        Operand(h.pct, eid) for h, eid in holders if any(n in h.label for n in names) or "founder" in h.row.raw.lower()
    ]
    if held_by_founders:
        founder_total = total(held_by_founders, "sum_founder_pct")
        review.calculations.append(founder_total)
        review.founder_pct = Decimal(founder_total.result)
        ctx.r.summary["founder_pct_as_entered"] = founder_total.result

    tolerance = ctx.policy.cap_total_tolerance_percentage_points
    if abs(review.total - 100) > tolerance:
        review.total_is_valid = False
        verified = all(eid for _, eid in holders)
        detail = f"Register totals {review.total}% (tolerance ±{tolerance})"
        review.issues.append(("INVALID_CAP_TOTAL", verified, detail))

    declared, declared_eid = next(((h.shares, eid) for h, eid in register if h.declared), (None, ""))
    listed = [Operand(h.shares, eid) for h, eid in holders if h.shares is not None]
    if declared is not None and listed:
        share_total = total(listed, "sum_shares")
        if Decimal(share_total.result) != declared:
            review.calculations.append(share_total)
            review.evidence += [declared_eid] if declared_eid else []
            detail = f"Listed {share_total.result} vs declared {declared}"
            review.issues.append(("SHARE_COUNT_MISMATCH", True, detail))

    instruments = ctx.independent("instrument_amount")
    if instruments or _instrument_missing(ctx):
        review.has_instruments = True
        review.evidence += [v.eid for v in instruments]
        review.limitations.append("Outstanding instruments exist and may change ownership; dilution is not projected.")
        review.issues.append(("OUTSTANDING_INSTRUMENT", True, "Outstanding instrument referenced"))
    return review


def _instrument_missing(ctx: Evaluation) -> bool:
    words = "|".join(map(re.escape, ctx.coverage.risk_scanners["outstanding_instrument"]))
    return any(re.search(rf"\b(?:{words})s?\b", normalise(m["title"])) for m in ctx.corpus.missing)
