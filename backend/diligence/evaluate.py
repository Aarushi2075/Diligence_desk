"""Turn validated facts into findings, a summary and rule hits. Pure Python: no model output is read as prose."""

from __future__ import annotations

from typing import Any

from diligence.claim_checks import Claim, check_claim
from diligence.config_loader import LoadedConfig
from diligence.corpus import Corpus
from diligence.findings import EvalResult, Evaluation, VFact
from diligence.risk_checks import check_inventory, check_risks


def evaluate_claims(
    corpus: Corpus,
    cfg: LoadedConfig,
    claims: list[Claim],
    vfacts: list[VFact],
    claim_evidence: dict[str, str],
    base_evidence: dict[str, dict[str, Any]],
    invalid_claim_errors: list[str],
    needs_met: dict[str, str] | None = None,
) -> Evaluation:
    ctx = Evaluation(corpus, cfg, vfacts, claim_evidence, base_evidence, needs_met or {})
    check_inventory(ctx)
    for error in invalid_claim_errors:
        title = "Claim extraction produced an invalid claim"
        ctx.risk("INVALID_CLAIM_EXTRACTION", title, kind="GAP", detail=error, hit_detail=error)
    for claim in claims:
        check_claim(ctx, claim)
    return ctx


def evaluate_risks(ctx: Evaluation) -> EvalResult:
    check_risks(ctx)
    return ctx.r


__all__ = ["EvalResult", "Evaluation", "VFact", "evaluate_claims", "evaluate_risks"]
