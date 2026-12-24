"""Look for risks in every document, whichever ones the model chose to read.

Findings are prompts for a person to look closer, never legal rulings.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from itertools import islice
from typing import Any

from diligence.agreements import Agreement, missing_agreements, names_organisation, org_key, signed_labels
from diligence.calculations import CalcError, runway_months
from diligence.corpus import Passage
from diligence.evidence import MAX_PASSAGES, mentions
from diligence.findings import Evaluation, VFact
from diligence.ownership import BASIS as OWNERSHIP_BASIS
from diligence.ownership import review_ownership
from diligence.registers import IpStatement, ip_statements, same_contributor


def check_inventory(ctx: Evaluation) -> None:
    """Documents the inventory lists that are absent, or shorter than it says."""
    corpus = ctx.corpus
    for item in corpus.missing:
        doc_id, title = item["doc_id"], corpus.masker.mask_str(item["title"])
        finding = ctx.finding(
            "GAP",
            f"Document {doc_id} listed in the inventory but not supplied",
            detail=f"Inventory lists {doc_id} ({title}); no file was uploaded. "
            "Conclusions depending on it are limited.",
            evidence=ctx.cite(*_inventory_lines(ctx, [item])),
            limitations=["Source document absent from the supplied set."],
        )
        ctx.mark(finding, "MISSING_REQUIRED_DOCUMENT")  # the gate counts missing documents itself

    listed = {i["doc_id"]: i for i in corpus.inventory if i["expected_pages"]}
    short = [
        (d, listed[d.doc_id])
        for d in corpus.docs
        if d.kind == "pdf" and d.doc_id in listed and d.parsed.page_count < listed[d.doc_id]["expected_pages"]
    ]
    if short:  # one finding: when many documents differ, the list is as likely to be wrong as the files
        counts = ", ".join(f"{d.ref} ({d.parsed.page_count} of {item['expected_pages']})" for d, item in short)
        ctx.risk(
            "INCOMPLETE_DOCUMENT",
            f"Fewer pages supplied than the inventory lists: {counts}",
            kind="GAP",
            detail="Pages may be missing. Each document is shown with its supplied and listed page counts.",
            evidence=ctx.cite(*_inventory_lines(ctx, [item for _, item in short])),
            limitations=["The inventory itself may be wrong or out of date, so this does not prove pages are missing."],
            hit_detail=counts,
        )


def _inventory_lines(ctx: Evaluation, items: list[dict[str, Any]]) -> list[Passage]:
    """Where each inventory lists these documents."""
    found = []
    inventories = [list(d.passages()) for d in ctx.corpus.find_special("inventory", ctx.coverage)]
    for item in items:
        number = re.compile(rf"0*{int(item['doc_id'])}\b")
        for passages in inventories:
            numbered = [p for p in passages if number.match(p.text)]
            found += [p for p in numbered if item["title"] in p.text][:1] or numbered[:1]
    return found


def check_risks(ctx: Evaluation) -> None:
    if ctx.r.summary["cap_total_pct"] is None:  # no claim was about ownership, but the register still has to add up
        _check_register(ctx)
    _check_execution(ctx)
    _check_counterparties(ctx)
    _check_finances(ctx)
    _check_incorporation(ctx)
    _check_indicators(ctx)
    _check_contributors(ctx)
    _check_readability(ctx)


def _check_register(ctx: Evaluation) -> None:
    review = review_ownership(ctx)
    if review and review.issues:
        finding = ctx.finding(
            "RISK",
            "Ownership register needs review",
            basis=OWNERSHIP_BASIS,
            evidence=review.evidence,
            observed=review.observed,
            calculations=review.calculations,
            limitations=review.limitations,
        )
        review.report_issues(ctx, finding)


def _check_execution(ctx: Evaluation) -> None:
    labels = signed_labels(ctx.corpus)
    for a in ctx.agreements:
        if a.kind == "INSTRUMENT":
            continue
        unsigned = [b.passage for b in a.blocks if not b.signed]
        if unsigned:
            label = a.executed_label or labels.get(org_key(a.counterparty or ""))
            detail = "An execution block has no signature."
            if label:
                detail += " The document or management register describes it as signed."
            ctx.risk(
                "UNSIGNED_EXECUTION_BLOCK",
                f"{a.doc.ref}: execution block blank for {len(unsigned)} party(ies)",
                detail=detail,
                evidence=ctx.cite(*unsigned, label),
            )
        if not a.binding:
            ctx.risk(
                "NON_BINDING_AGREEMENT",
                f"{a.doc.ref}: agreement is expressly non-binding",
                evidence=ctx.cite(a.non_binding),
            )


def _check_counterparties(ctx: Evaluation) -> None:
    by_party: dict[str, list[Agreement]] = {}
    for a in ctx.agreements:
        if a.kind != "INSTRUMENT" and a.counterparty:
            by_party.setdefault(org_key(a.counterparty), []).append(a)
    listed = missing_agreements(ctx.corpus, ctx.coverage)
    phrases = ctx.coverage.risk_scanners
    for group in by_party.values():
        absent = [m for m in listed if names_organisation(m["title"], group[0].counterparty, phrases)]
        refs = [a.doc.ref for a in group] + [f"DOC{m['doc_id']} (missing)" for m in absent]
        if len(refs) > 1:
            ctx.risk(
                "SAME_COUNTERPARTY",
                f"Multiple agreements with the same counterparty ({', '.join(refs)})",
                evidence=ctx.cite(*(a.party_line for a in group), *_inventory_lines(ctx, absent)),
            )


def _check_finances(ctx: Evaluation) -> None:
    cash, burn, net_assets = (_first(ctx, metric) for metric in ("cash", "monthly_burn", "net_assets"))
    if cash and burn:
        evidence, threshold = [cash.eid, burn.eid], ctx.policy.runway_review_months
        try:
            runway = runway_months(cash.operand, burn.operand)
        except CalcError as exc:
            title = "Runway could not be computed"
            ctx.finding("RISK", title, detail=exc.message, evidence=evidence, requires_review=True)
        else:
            ctx.r.summary["runway_months"] = runway.result
            if Decimal(runway.result) < threshold:
                title = f"Runway {runway.result} months is below {threshold}"
                ctx.risk("RUNWAY_BELOW_THRESHOLD", title, calculations=[runway], evidence=evidence)
    if net_assets and net_assets.fact.dvalue < 0:
        ctx.risk(
            "NEGATIVE_NET_ASSETS",
            "Balance sheet shows negative net assets",
            evidence=[net_assets.eid],
            observed={"amount": net_assets.fact.value, "currency": net_assets.fact.currency},
        )


def _first(ctx: Evaluation, metric: str) -> VFact | None:
    """Python's own reading comes before the model's, so a mislabelled model figure cannot displace it."""
    return next(iter(ctx.independent(metric)), None)


def _check_incorporation(ctx: Evaluation) -> None:
    incorporated = _first(ctx, "incorporation_date")
    if not incorporated:
        return
    try:
        founded = date.fromisoformat(incorporated.fact.value)
    except ValueError:
        return
    for v in ctx.independent("revenue"):
        period = v.fact.period or ""
        if period.startswith("FY") and v.fact.dvalue > 0 and date(int(period[2:]) - 1, 7, 1) < founded:
            ctx.risk(
                "PERIOD_BEFORE_INCORPORATION",
                f"{period} revenue reported for a period beginning before incorporation",
                evidence=[v.eid, incorporated.eid],
                limitations=["Assumes an Australian 1 July – 30 June financial year."],
            )
            return


def _check_indicators(ctx: Evaluation) -> None:
    """Wording that calls for a closer look."""
    phrases = ctx.coverage.risk_scanners

    def scan(rule_id: str, title: str, wording: list[str], roles: set[str], detail: str = "") -> bool:
        passages = list(islice(mentions(ctx.corpus, wording, roles), MAX_PASSAGES))
        if passages:
            ctx.risk(rule_id, title, detail=detail, evidence=ctx.cite(*passages))
        return bool(passages)

    scan(
        "PEP_OR_UBO_INDICATOR",
        "PEP or beneficial-ownership screening indicator requires escalation",
        phrases["pep"] + phrases["ubo_unverified"],
        {"COMPLIANCE"},
        "An indicator is a screening prompt, not proof of wrongdoing.",
    )
    if not scan(
        "THIRD_PARTY_PAYMENT",
        "Payments routed through third parties",
        phrases["third_party_payment"],
        {"FINANCIAL"},
    ):
        scan(
            "THIRD_PARTY_PAYMENT",
            "Payment terms allow a third party to pay",
            phrases["third_party_payment_terms"],
            {"AGREEMENT", "COMPLIANCE"},
        )
    scan(
        "FUNDRAISING_REVIEW",
        "Fundraising promotion or eligibility evidence warrants counsel review",
        phrases["public_promotion"] + phrases["eligibility_missing"],
        {"FUNDRAISING", "ASSERTION"},
        "Review by counsel is recommended. This is not a conclusion that any conduct is unlawful.",
    )


def _check_contributors(ctx: Evaluation) -> None:
    statements = ip_statements(ctx.corpus, ctx.coverage)
    for group in same_contributor([s for s in statements if s.gap]):
        evidence = _cite_statements(ctx, group)
        limits = []
        if len({s.passage.doc.ref for s in group}) > 1 and not all(s.names for s in group):
            limits.append("More than one document describes this gap without a name; it is treated as one person.")
        if any(s.material for s in group):
            finding = ctx.finding(
                "RISK",
                "Contributor without an evidenced IP assignment",
                detail="Documentation risk only; not a legal ruling.",
                evidence=evidence,
                limitations=limits,
            )
            ctx.hit(finding, "MATERIAL_IP_ASSIGNMENT_GAP", verified=bool(evidence))
        else:
            ctx.finding(
                "RISK",
                "IP assignment not evidenced for a contributor",
                detail="Documentation risk only; the contributor's role was not identified as material.",
                evidence=evidence,
                limitations=limits,
                requires_review=True,
            )
    for group in same_contributor([s for s in statements if s.prior_employer]):
        ctx.risk(
            "PRIOR_EMPLOYER_RIGHTS",
            "Prior employer may claim rights to contributed work",
            evidence=_cite_statements(ctx, group),
        )


def _cite_statements(ctx: Evaluation, group: list[IpStatement]) -> list[str]:
    return ctx.cite(*(s.passage for s in group[:MAX_PASSAGES]))


def _check_readability(ctx: Evaluation) -> None:
    for d in ctx.corpus.docs:
        for warning in d.parsed.warnings:
            if warning["code"] == "UNREADABLE_PAGE":
                title = f"{d.ref} page {warning['page']} has no extractable text"
                ctx.risk("UNREADABLE_PAGE", title, kind="GAP", detail=warning["detail"])
    if withheld := ctx.corpus.uncertain_spans():
        ctx.risk(
            "UNCERTAIN_REDACTION",
            f"{len(withheld)} span(s) withheld from the model as uncertain personal information",
            kind="GAP",
            detail="Withheld spans were not analysed by the model.",
        )
