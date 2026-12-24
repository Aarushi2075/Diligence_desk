"""Collect findings, the evidence behind them and the rule hits handed to the gate."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, NotRequired, TypedDict

from diligence.agreements import analyse_agreements
from diligence.calculations import Calc, Operand
from diligence.config_loader import LoadedConfig
from diligence.corpus import Corpus, Passage
from diligence.evidence import cite, distinct
from diligence.extractors import Fact
from diligence.gate import RuleHit
from diligence.models import Verdict


class Finding(TypedDict):
    """The stored and exported shape."""

    finding_id: str
    kind: str  # CLAIM | RISK | GAP
    title: str
    rule_ids: list[str]
    priority: str | None
    claim_id: str | None
    category: str | None
    statement: str | None
    verdict: Verdict | None
    basis: str | None
    observed: dict[str, Any] | None
    calculations: list[dict[str, Any]]
    evidence: list[str]
    limitations: list[str]
    requires_review: bool
    detail: str
    coverage: NotRequired[dict[str, str]]  # requirement -> evidence


@dataclass
class VFact:
    """A fact whose citation was validated, and the evidence that backs it."""

    fact: Fact
    eid: str
    role: str
    independent: bool
    limited: bool

    @property
    def operand(self) -> Operand:
        return Operand(self.fact.dvalue, self.eid, self.fact.currency, self.fact.period, self.fact.metric)


def _empty_summary() -> dict[str, Any]:
    keys = ("claimed_arr", "annualised_mrr", "founder_pct_as_entered", "runway_months", "cap_total_pct")
    return dict.fromkeys(keys)


@dataclass
class EvalResult:
    findings: list[Finding] = field(default_factory=list)
    hits: list[RuleHit] = field(default_factory=list)
    evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    coverage_gaps: list[str] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=_empty_summary)
    claims_supported: int = 0


class Evaluation:
    """What every check reads, and the result (`r`) they build together."""

    def __init__(
        self,
        corpus: Corpus,
        cfg: LoadedConfig,
        facts: list[VFact],
        claim_evidence: dict[str, str],
        evidence: dict[str, dict[str, Any]],
        needs_met: dict[str, str],
    ) -> None:
        self.corpus = corpus
        self.policy = cfg.policy
        self.coverage = cfg.coverage
        self.facts = facts
        self.claim_evidence = claim_evidence
        self.needs_met = needs_met  # "<claim id>.<requirement>" -> evidence the investigator cited
        self.agreements = analyse_agreements(corpus, cfg.coverage)
        self.r = EvalResult(evidence=dict(evidence))

    def independent(self, metric: str, roles: Collection[str] | None = None) -> list[VFact]:
        """Facts from documents that can corroborate a claim, not merely repeat it."""
        return [v for v in self.facts if v.independent and v.fact.metric == metric and (not roles or v.role in roles)]

    def cite(self, *passages: Passage | None) -> list[str]:
        """Evidence IDs for the passages that validate."""
        found = [e for p in passages if p and (e := cite(self.corpus, p))]
        for e in found:
            self.r.evidence.setdefault(e["eid"], e)
        return [e["eid"] for e in found]

    def finding(
        self,
        kind: str,
        title: str,
        *,
        basis: str | None = None,
        evidence: Iterable[str] = (),
        calculations: Sequence[Calc] = (),
        limitations: Iterable[str] = (),
        observed: dict[str, Any] | None = None,
        detail: str = "",
        requires_review: bool = False,
    ) -> Finding:
        eids = distinct(evidence, self.r.evidence, {i for c in calculations for i in c.inputs})
        finding = Finding(
            finding_id=f"F{len(self.r.findings) + 1:03d}",
            kind=kind,
            title=title,
            rule_ids=[],
            priority=None,
            claim_id=None,
            category=None,
            statement=None,
            verdict=None,
            basis=basis,
            observed=observed,
            calculations=[c.to_dict() for c in calculations],
            evidence=eids,
            limitations=[*limitations, *self._weak_sources(eids)],
            requires_review=requires_review,
            detail=detail,
        )
        self.r.findings.append(finding)
        return finding

    def risk(self, rule_id: str, title: str, *, kind: str = "RISK", hit_detail: str = "", **fields: Any) -> Finding:
        """A finding raised by one verified rule."""
        finding = self.finding(kind, title, **fields)
        self.hit(finding, rule_id, detail=hit_detail)
        return finding

    def mark(self, finding: Finding, rule_id: str) -> None:
        """Send the finding to review under this rule."""
        if rule_id not in finding["rule_ids"]:
            finding["rule_ids"].append(rule_id)
        finding["priority"] = min(finding["priority"] or "P3", self.policy.priority(rule_id))
        finding["requires_review"] = True

    def hit(self, finding: Finding, rule_id: str, *, verified: bool = True, detail: str = "") -> None:
        """Mark the finding and tell the gate."""
        self.mark(finding, rule_id)
        self.r.hits.append(RuleHit(rule_id, verified, finding["finding_id"], detail or finding["title"]))

    def _weak_sources(self, eids: list[str]) -> list[str]:
        """Caveats for the reader. They never change a verdict or the gate."""
        sources = [self.r.evidence[e] for e in eids if e in self.r.evidence]
        refs = sorted({e["doc_ref"] for e in sources if e["limited"]})
        return [f"{ref} is marked draft, unsigned or unaudited, so it is weaker proof." for ref in refs]
