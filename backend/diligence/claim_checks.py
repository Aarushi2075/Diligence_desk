"""Compare each claim with the evidence. Nothing is supported by default."""

from __future__ import annotations

import re
from collections.abc import Iterable
from itertools import islice
from typing import Any

from diligence.agreements import agreement_kind, missing_agreements, org_key
from diligence.calculations import CalcError, D, Operand, annualise, gap_pct, growth_series, is_month
from diligence.citations import bind_check
from diligence.evidence import MAX_PASSAGES, mentions
from diligence.findings import Evaluation, Finding, VFact
from diligence.models import Verdict
from diligence.ownership import BASIS as OWNERSHIP_BASIS
from diligence.ownership import review_ownership
from diligence.parsing import normalise

Claim = dict[str, Any]


def check_claim(ctx: Evaluation, claim: Claim) -> None:
    check = _CHECKS.get(claim["category"])
    if check:
        finding = check(ctx, claim)
        _require_coverage(ctx, claim, finding)
    else:
        finding = _finding(
            ctx,
            claim,
            Verdict.UNVERIFIED,
            "Claim category has no verification method",
            limitations=["No automated check exists for this claim type."],
        )
    if finding["verdict"] == Verdict.UNVERIFIED:
        ctx.hit(finding, "UNVERIFIED_CLAIM")
    elif not finding["requires_review"]:
        ctx.r.claims_supported += 1


def _finding(
    ctx: Evaluation, claim: Claim, verdict: Verdict, title: str, *, evidence: Iterable[str] = (), **fields: Any
) -> Finding:
    """A finding about this claim, led by the claim's own line. Anything short of SUPPORTED needs a person."""
    stated = ctx.claim_evidence.get(claim["claim_id"])
    eids = [stated, *evidence] if stated else evidence
    finding = ctx.finding("CLAIM", title, evidence=eids, requires_review=verdict != Verdict.SUPPORTED, **fields)
    finding.update(claim_id=claim["claim_id"], category=claim["category"], statement=claim["text"], verdict=verdict)
    return finding


def _require_coverage(ctx: Evaluation, claim: Claim, finding: Finding) -> None:
    """Every evidence requirement of the category must be met: by a line the investigator cited, or by a passage
    that Python finds. Only documents of an allowed role count."""
    for name, requirement in ctx.coverage.claim_categories[claim["category"]].requirements.items():
        cited = ctx.needs_met.get(f"{claim['claim_id']}.{name}")
        if not cited:
            passage = next(mentions(ctx.corpus, requirement.keywords, requirement.roles), None)
            cited = next(iter(ctx.cite(passage)), None)
        if cited:
            finding.setdefault("coverage", {})[name] = cited
            continue
        label = name.replace("_", " ")
        ctx.r.coverage_gaps.append(f"{claim['claim_id']}: no {label} evidence ({', '.join(requirement.roles)})")
        finding["limitations"].append(f"Coverage gap: {label}.")
        ctx.mark(finding, "INCOMPLETE_COVERAGE")


def _by_month(facts: list[VFact]) -> dict[str, list[VFact]]:
    months: dict[str, list[VFact]] = {}
    for v in facts:
        if is_month(v.fact.period):
            months.setdefault(v.fact.period, []).append(v)
    return dict(sorted(months.items()))


def _disagree(facts: list[VFact]) -> bool:
    return len({v.fact.dvalue for v in facts}) > 1


def _check_revenue(ctx: Evaluation, claim: Claim) -> Finding:
    summary = ctx.r.summary
    limits = []
    if any(d.role == "PIPELINE" for d in ctx.corpus.docs) or any(a.kind == "LOI" for a in ctx.agreements):
        limits.append("Pipeline, forecasts and letters of intent are not recurring revenue and are excluded.")

    stated = ctx.claim_evidence.get(claim["claim_id"])
    metric = claim.get("metric")
    if claim.get("value") is None or stated is None or metric not in ("arr", "mrr"):
        title = "Revenue claim has no comparable stated figure"
        return _finding(ctx, claim, Verdict.UNVERIFIED, title, basis="Claim metric unclear", limitations=limits)
    claimed = Operand(D(claim["value"]), stated, claim.get("currency"))
    if metric == "arr":
        summary["claimed_arr"] = {"amount": str(claimed.value), "currency": claimed.currency}

    facts = ctx.independent("mrr", {"FINANCIAL"})
    if not facts:
        limits.append("No MRR history in the supplied set.")
        title = "No recurring revenue evidence found"
        return _finding(ctx, claim, Verdict.UNVERIFIED, title, basis="Monthly recurring billing", limitations=limits)
    months = _by_month(facts)
    if not months:
        return _finding(ctx, claim, Verdict.UNVERIFIED, "MRR evidence lacks usable periods", limitations=limits)

    month, latest = list(months.items())[-1]
    limits.append(f"Observed through {month}; later periods are not evidenced in the supplied set.")
    evidence = [v.eid for v in latest]
    if _disagree(latest):
        finding = _finding(
            ctx,
            claim,
            Verdict.CONFLICTING,
            f"Sources disagree on MRR for {month}",
            basis="Latest available monthly recurring revenue",
            evidence=evidence,
            limitations=limits,
        )
        ctx.hit(finding, "CONFLICTING_EVIDENCE")
        return finding

    observed = latest[0].operand
    basis = "Latest available annualised monthly billing" if metric == "arr" else "Latest MRR"
    calculations = []
    try:
        if metric == "arr":
            annual = annualise(observed)
            calculations.append(annual)
            observed = Operand(D(annual.result), observed.eid, annual.currency)
            summary["annualised_mrr"] = {"amount": annual.result, "currency": annual.currency, "as_of": month}
        gap = gap_pct(claimed, observed)
        calculations.append(gap)
    except CalcError as exc:
        finding = _finding(
            ctx,
            claim,
            Verdict.UNVERIFIED,
            "Claimed and observed revenue are not comparable",
            basis=basis,
            evidence=evidence,
            calculations=calculations,
            limitations=[*limits, exc.message],
        )
        ctx.hit(finding, "ARR_BASIS_INCOMPATIBLE", detail=exc.message)
        return finding

    threshold = ctx.policy.arr_gap_pct_of_claim
    if D(gap.result) == 0:
        verdict, title = Verdict.SUPPORTED, "Revenue claim matches observed recurring revenue"
    elif D(gap.result) >= threshold:
        verdict, title = Verdict.CONTRADICTED, f"Claimed revenue exceeds evidence by {gap.result}% of the claim"
    else:
        verdict, title = Verdict.PARTIALLY_SUPPORTED, f"Revenue claim differs from evidence by {gap.result}%"
    finding = _finding(
        ctx,
        claim,
        verdict,
        title,
        basis=basis,
        evidence=evidence,
        observed={"amount": str(observed.value), "currency": observed.currency, "as_of": month},
        calculations=calculations,
        limitations=limits,
    )
    if verdict == Verdict.CONTRADICTED:
        verified = bind_check(gap.inputs, set(ctx.r.evidence))
        ctx.hit(finding, "MATERIAL_ARR_GAP", verified=verified, detail=f"Gap {gap.result}% ≥ {threshold}%")
    return finding


def _check_growth(ctx: Evaluation, claim: Claim) -> Finding:
    if claim.get("value") is None:
        return _finding(ctx, claim, Verdict.UNVERIFIED, "Growth claim has no stated rate")
    claimed = D(claim["value"])
    names_mrr = claim.get("metric") == "mrr_growth_pct"
    limits = []
    if not names_mrr:
        limits.append(
            "Growth metric is not specified in the claim; compared against MRR month-over-month. "
            "Clarify the intended metric."
        )

    months = _by_month(ctx.independent("mrr", {"FINANCIAL"}))
    conflicting = [v.eid for facts in months.values() if _disagree(facts) for v in facts]
    if conflicting:
        title = "Sources disagree on MRR history"
        finding = _finding(ctx, claim, Verdict.CONFLICTING, title, evidence=conflicting, limitations=limits)
        ctx.hit(finding, "CONFLICTING_EVIDENCE")
        return finding

    points = [facts[0].operand for facts in months.values()]
    try:
        changes = growth_series(points)
    except CalcError as exc:
        limits.append(exc.message)
        return _finding(ctx, claim, Verdict.UNVERIFIED, "Growth could not be computed", limitations=limits)
    if not changes:
        limits.append("Growth needs consecutive comparable months.")
        return _finding(ctx, claim, Verdict.UNVERIFIED, "No consecutive comparable periods", limitations=limits)

    latest, best = D(changes[-1].result), max(D(c.result) for c in changes)
    if latest >= claimed:
        verdict = Verdict.SUPPORTED if names_mrr else Verdict.PARTIALLY_SUPPORTED
        title = "Latest growth meets the claimed rate"
    elif best >= claimed:
        verdict = Verdict.PARTIALLY_SUPPORTED
        title = "Claimed growth reached in some months but not the latest"
    else:
        verdict = Verdict.CONTRADICTED
        title = f"No observed month reaches {claimed}% growth (max {best}%)"
    evidence = [p.eid for p in points]
    finding = _finding(
        ctx,
        claim,
        verdict,
        title,
        basis="Month-over-month MRR growth",
        evidence=evidence,
        observed={"latest_pct": str(latest), "max_pct": str(best), "period": changes[-1].extra["to"]},
        calculations=changes,
        limitations=limits,
    )
    if verdict == Verdict.CONTRADICTED:
        ctx.hit(finding, "GROWTH_CLAIM_UNSUPPORTED", verified=bind_check(evidence, set(ctx.r.evidence)))
    return finding


def _check_contracts(ctx: Evaluation, claim: Claim) -> Finding:
    reviewed = [a for a in ctx.agreements if a.kind != "INSTRUMENT"]
    contracts = [a for a in reviewed if a.kind == "CONTRACT"]
    executed = [a for a in contracts if a.executed and a.binding]
    not_supplied = [m for m in missing_agreements(ctx.corpus, ctx.coverage) if agreement_kind(m["title"]) == "CONTRACT"]
    evidence = [eid for a in reviewed for eid in ctx.cite(*(b.passage for b in a.blocks), a.non_binding, a.party_line)]
    limits = []
    if not_supplied:
        limits.append(f"{len(not_supplied)} listed agreement(s) not supplied; execution cannot be verified.")
    if any(a.kind == "LOI" for a in reviewed):
        limits.append("Letters of intent are not executed binding contracts.")
    if claim.get("value") is None:
        title = "Contract claim has no stated count"
        return _finding(ctx, claim, Verdict.UNVERIFIED, title, evidence=evidence, limitations=limits)

    claimed = int(D(claim["value"]))
    customers = {org_key(a.counterparty) for a in executed if a.counterparty} or {a.doc.ref for a in executed}
    verified = len(customers)
    unknown = len(not_supplied) + sum(a.executed is None for a in contracts)
    if verified >= claimed:
        verdict, title = Verdict.SUPPORTED, "Claimed contracts are fully executed and binding"
    elif verified + unknown >= claimed:
        verdict, title = Verdict.UNVERIFIED, "Execution of some claimed contracts cannot be verified"
    else:
        verdict = Verdict.CONTRADICTED
        title = f"Only {verified} fully executed binding agreement(s) verified against {claimed} claimed"
    finding = _finding(
        ctx,
        claim,
        verdict,
        title,
        basis="Execution blocks and binding clauses",
        evidence=evidence,
        observed={
            "verified_executed": verified,
            "unverifiable": unknown,
            "claimed": claimed,
            "agreements_reviewed": len(reviewed),
        },
        limitations=limits,
    )
    if verdict == Verdict.CONTRADICTED:
        detail = f"{verified} verified + {unknown} unknown < {claimed}"
        ctx.hit(finding, "CONTRADICTED_EXECUTION_COUNT", detail=detail)
    return finding


def _check_ownership(ctx: Evaluation, claim: Claim) -> Finding:
    review = review_ownership(ctx)
    if review is None:
        limits = ["No register with ownership percentages in the supplied set."]
        return _finding(ctx, claim, Verdict.UNVERIFIED, "No ownership register found", limitations=limits)

    claimed = None if claim.get("value") is None else D(claim["value"])
    held = review.founder_pct
    claims_majority = claimed is None and re.search(r"\bmajority\b", claim["text"], re.I)
    if claims_majority and held is not None and held <= 50:
        verdict = Verdict.CONTRADICTED
        title = f"Founders are said to hold a majority, but the register shows {held}%"
    elif claimed is None or held is None:
        verdict, title = Verdict.UNVERIFIED, "Founder holdings could not be identified"
    elif claimed != held:
        verdict = Verdict.CONTRADICTED
        title = f"Claimed founder ownership {claimed}% differs from register {held}%"
    elif not review.total_is_valid:
        verdict = Verdict.CONFLICTING
        title = "Founder percentage matches the register, but the register is internally inconsistent"
    elif review.has_instruments:
        verdict = Verdict.PARTIALLY_SUPPORTED
        title = "Founder percentage matches current register; outstanding instruments not reflected"
    else:
        verdict, title = Verdict.SUPPORTED, "Founder ownership matches the register"
    finding = _finding(
        ctx,
        claim,
        verdict,
        title,
        basis=OWNERSHIP_BASIS,
        evidence=review.evidence,
        observed=review.observed,
        calculations=review.calculations,
        limitations=review.limitations,
    )
    review.report_issues(ctx, finding)
    return finding


def _investor_limit(ctx: Evaluation, text: str) -> tuple[bool, list[str]] | None:
    """When the claim limits who may invest: whether documents bear that out, and the lines that decide it."""
    scanners = ctx.coverage.risk_scanners
    kinds = scanners["investor_restriction"]
    if not any(k in normalise(text) for k in kinds):
        return None
    against = scanners["public_promotion"] + scanners["eligibility_missing"]
    if passages := list(islice(mentions(ctx.corpus, against, {"FUNDRAISING"}), MAX_PASSAGES)):
        return False, ctx.cite(*passages)
    backing = mentions(ctx.corpus, kinds, {"FUNDRAISING", "COMPLIANCE", "CORPORATE", "AGREEMENT"})
    passages = list(islice(backing, MAX_PASSAGES))
    return bool(passages), ctx.cite(*passages)


def _check_raise(ctx: Evaluation, claim: Claim) -> Finding:
    targets = ctx.independent("raise_target", {"FUNDRAISING", "CORPORATE", "AGREEMENT"})
    borne_out, investor_lines = _investor_limit(ctx, claim["text"]) or (None, [])
    if claim.get("value") is None or not targets:
        if claim.get("value") is not None or borne_out is None:
            title, limit = "Raise terms not evidenced", "No independent document states the raise terms."
        else:
            limit = "The claim states no amount, so only the investor type was looked at."
            title = (
                "Documents mention the investor type, but not that every investor was checked"
                if borne_out
                else "Documents don't show that only the stated type of investor can invest"
            )
        return _finding(ctx, claim, Verdict.UNVERIFIED, title, evidence=investor_lines, limitations=[limit])

    claimed, currency = D(claim["value"]), claim.get("currency")
    stated = {v.fact.dvalue for v in targets if v.fact.currency == currency}
    evidence = [v.eid for v in targets]
    if claimed in stated:
        matched = {"amount": str(claimed), "currency": currency}
        if borne_out is False:
            limit = (
                "Documents show public promotion or unchecked eligibility."
                if investor_lines
                else "No document says who may invest."
            )
            return _finding(
                ctx,
                claim,
                Verdict.PARTIALLY_SUPPORTED,
                "Raise amount matches, but the stated type of investor is not borne out",
                basis="Stated target raise and who the offer is open to",
                evidence=[*investor_lines, *evidence],
                observed=matched,
                limitations=[limit],
            )
        title = "Raise target matches offer documents"
        return _finding(
            ctx, claim, Verdict.SUPPORTED, title, basis="Stated target raise", evidence=evidence, observed=matched
        )
    if stated:
        title = "Raise target differs from offer documents"
        return _finding(ctx, claim, Verdict.CONTRADICTED, title, basis="Stated target raise", evidence=evidence)
    title = "Raise target currency differs or is unstated"
    return _finding(ctx, claim, Verdict.UNVERIFIED, title, evidence=evidence)


_CHECKS = {
    "revenue": _check_revenue,
    "growth": _check_growth,
    "contracts": _check_contracts,
    "capitalisation": _check_ownership,
    "fundraising": _check_raise,
}
