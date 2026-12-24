"""Decide PASS, FLAG or FAIL from the YAML policy. The model has no input here.

FAIL when a verified blocking rule fires, even if other inputs are missing. PASS only when the analysis completed,
every required check ran, every claim is supported and nothing is left to review. FLAG otherwise.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from common.logs import get_logger
from diligence.config_loader import Policy
from diligence.models import Gate

log = get_logger(__name__)

REQUIRED_CHECKS = ("inventory", "claims", "coverage", "citations", "calculations", "risks")


@dataclass
class RuleHit:
    rule_id: str
    verified: bool
    finding_id: str | None = None
    detail: str = ""


@dataclass
class GateInputs:
    completed: bool
    checks_run: list[str]
    failed_stages: list[str] = field(default_factory=list)
    missing_documents: list[str] = field(default_factory=list)
    claims_total: int = 0
    claims_supported: int = 0
    coverage_gaps: list[str] = field(default_factory=list)
    invalid_citations: int = 0
    review_conditions: list[str] = field(default_factory=list)
    budget_exhausted: bool = False
    hits: list[RuleHit] = field(default_factory=list)


@dataclass
class GateResult:
    gate: str
    blocking_rules: list[str]
    reasons: list[dict[str, str]]
    rules: list[dict[str, Any]]
    policy_version: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_gate(i: GateInputs, policy: Policy) -> GateResult:
    try:
        return _evaluate(i, policy)
    except Exception:  # fail closed: an error never becomes a PASS
        log.exception("gate.error")
        return GateResult(Gate.FLAG, [], [_reason("GATE_ERROR", "Gate evaluation failed")], [], policy.version)


def _evaluate(i: GateInputs, policy: Policy) -> GateResult:
    rules = [
        {
            "rule_id": h.rule_id,
            "priority": policy.priority(h.rule_id),
            "blocking": policy.is_blocking(h.rule_id),
            "verified": h.verified,
            "finding_id": h.finding_id,
            "detail": h.detail,
            "known": h.rule_id in policy.rules,
        }
        for h in [*i.hits, *_run_state_hits(i)]
    ]
    blocking = sorted({r["rule_id"] for r in rules if r["blocking"] and r["verified"]})
    if blocking:
        gate, reasons = Gate.FAIL, [_reason(rule_id, "Verified blocking rule") for rule_id in blocking]
    else:
        reasons = _open_conditions(i) + [_reason(r["rule_id"], r["detail"] or "Rule fired") for r in rules]
        gate = Gate.FLAG if reasons else Gate.PASS
    log.info("gate.evaluated", gate=str(gate), blocking=blocking, rules_fired=len(rules), policy_version=policy.version)
    return GateResult(gate, blocking, reasons, rules, policy.version)


def _reason(code: str, detail: str) -> dict[str, str]:
    return {"code": code, "detail": detail}


def _run_state_hits(i: GateInputs) -> list[RuleHit]:
    """How the run went, as rule hits, so that policy governs these conditions too."""
    found = [("MISSING_REQUIRED_DOCUMENT", f"Document {d} listed but not supplied") for d in i.missing_documents]
    found += [("STAGE_FAILED", f"Stage {s} failed") for s in i.failed_stages]
    if i.claims_total == 0:
        found.append(("EMPTY_CLAIM_SET", "No claims extracted"))
    found += [("INCOMPLETE_COVERAGE", gap) for gap in i.coverage_gaps]
    if i.invalid_citations:
        found.append(("INVALID_CITATION", f"{i.invalid_citations} citation(s) failed validation"))
    if i.budget_exhausted:
        found.append(("BUDGET_EXHAUSTED", "Run stopped at a budget ceiling"))
    return [RuleHit(rule_id, verified=True, detail=detail) for rule_id, detail in found]


def _open_conditions(i: GateInputs) -> list[dict[str, str]]:
    """Reasons to hold back a PASS that are not rules."""
    reasons = []
    if not i.completed:
        reasons.append(_reason("INCOMPLETE_ANALYSIS", "Analysis did not complete"))
    if not_run := [c for c in REQUIRED_CHECKS if c not in i.checks_run]:
        reasons.append(_reason("CHECKS_NOT_RUN", ", ".join(not_run)))
    if unsupported := i.claims_total - i.claims_supported:
        reasons.append(_reason("CLAIMS_NOT_SUPPORTED", f"{unsupported} of {i.claims_total} claims not supported"))
    return reasons + [_reason("REVIEW_CONDITION", c) for c in i.review_conditions]
