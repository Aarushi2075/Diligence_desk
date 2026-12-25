"""The review as a Microsoft Agent Framework workflow.

    prepare -> claims (agent) -> investigate (agent) -> assess -> decide -> report

The two agents only gather claims and evidence. Python does the calculations and applies the policy. When a step fails
or runs out of budget, the run can never return PASS. It goes straight to `decide`, except that an investigation cut
short is still assessed: what was found so far, and what Python reads by itself, is worth showing.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from agent_framework import (
    Agent,
    Executor,
    SupportsChatGetResponse,
    Workflow,
    WorkflowBuilder,
    WorkflowContext,
    handler,
)

from common.logs import get_logger, log_context
from diligence.agents import PROMPT_VERSION, claims_agent, investigator
from diligence.agents.claims_agent import ClaimExtraction
from diligence.agents.investigator import Investigation
from diligence.agents.middleware import ModelCallPolicy, RunLog, ToolCallPolicy
from diligence.budget import RunBudget, RunStopped
from diligence.citations import cite_masked_quote
from diligence.config_loader import LoadedConfig
from diligence.corpus import Corpus
from diligence.evaluate import EvalResult, evaluate_claims, evaluate_risks
from diligence.facts import read_facts
from diligence.gate import GateInputs, evaluate_gate
from diligence.models import Disposition, ReviewStatus, RunStatus, new_id, now_iso
from diligence.parsing import ParsedDocument
from diligence.redaction import REDACTOR_VERSION
from diligence.report import build_report_snapshot
from diligence.store import Repo

log = get_logger(__name__)

CLAIMS_OUTPUT_TOKENS = 1500
ACTIVITY_SHOWN = 60
REJECTIONS_SAVED = 50
RUN_LEVEL_REASONS = frozenset(
    {
        "INCOMPLETE_ANALYSIS",
        "CHECKS_NOT_RUN",
        "INVALID_CITATION",
        "BUDGET_EXHAUSTED",
        "STAGE_FAILED",
        "EMPTY_CLAIM_SET",
    }
)


@dataclass
class ReviewState:
    """What one run has established so far. It travels along the workflow's edges."""

    corpus: Corpus | None = None
    claims: list[dict[str, Any]] = field(default_factory=list)
    claim_errors: list[str] = field(default_factory=list)
    claim_evidence: dict[str, str] = field(default_factory=dict)
    evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    needs_met: dict[str, str] = field(default_factory=dict)
    rejected: list[dict[str, Any]] = field(default_factory=list)
    result: EvalResult = field(default_factory=EvalResult)
    checks_run: list[str] = field(default_factory=list)
    failed_step: str | None = None
    stop_reason: str | None = None


Counts = dict[str, Any]


@dataclass
class Review:
    """One run: its inputs and services, and the steps of the workflow."""

    repo: Repo
    chat_client: SupportsChatGetResponse
    cfg: LoadedConfig
    budget: RunBudget
    owner: str
    case_id: str
    run: dict[str, Any]
    parsed: dict[str, ParsedDocument]
    documents: list[dict[str, Any]]
    inventory: list[dict[str, Any]]

    def __post_init__(self) -> None:
        self.log = RunLog(publish=lambda: self.publish(self.run["stage"], "RUNNING"))

    def workflow(self) -> Workflow:
        prepare = Step(self, "prepare", self.prepare)
        claims = Step(self, "claims", self.extract_claims)
        investigate = Step(self, "investigate", self.investigate)
        assess = Step(self, "assess", self.assess)
        decide = Step(self, "decide", self.decide)
        report = Step(self, "report", self.report)
        builder = WorkflowBuilder(name="diligence-review", start_executor=prepare, output_from=[report])
        for step, following in ((prepare, claims), (claims, investigate)):
            builder.add_edge(step, following, condition=lambda state: state.stop_reason is None)
            builder.add_edge(step, decide, condition=lambda state: state.stop_reason is not None)
        return builder.add_chain([investigate, assess, decide, report]).build()

    def publish(self, stage: str, status: str, counts: Counts | None = None) -> None:
        """Save progress, so the analyst sees each step while it happens."""
        stages = [s for s in self.run.get("stages", []) if s["name"] != stage]
        entry = {"name": stage, "status": status, "at": now_iso(), **({"counts": counts} if counts else {})}
        self.run = self.repo.update_run(
            self.run,
            stage=stage,
            stages=[*stages, entry],
            usage=vars(self.budget.usage).copy(),
            activity=self.log.entries[-ACTIVITY_SHOWN:],
        )

    def _save(self, kind: str, name: str, content: Any) -> None:
        self.repo.put_json(self.repo.prefix(kind, self.owner, self.case_id, self.run["run_id"], name), content)

    async def _run_agent(
        self, name: str, instructions: str, prompt: str, task: ClaimExtraction | Investigation, max_tokens: int
    ) -> None:
        agent = Agent(
            self.chat_client,
            instructions,
            name=name,
            tools=task.tools(),
            default_options={"temperature": 0, "max_tokens": max_tokens},
            middleware=[
                ModelCallPolicy(self.budget, self.log, task, name),
                ToolCallPolicy(self.budget, self.log, task),
            ],
        )
        response = await agent.run(prompt)
        self._save("model", f"{name}.json", [message.to_dict() for message in response.messages])

    async def prepare(self, state: ReviewState) -> Counts:
        """Classify and mask the documents. Everything an agent sees comes from this masked corpus."""
        readable = [d for d in self.documents if d["status"] == "PARSED"]
        state.corpus = corpus = Corpus.build(readable, self.parsed, self.cfg.coverage, self.inventory)
        self._save("masks", "mapping.json", {"redactor_version": REDACTOR_VERSION, "mapping": corpus.masker.mapping()})
        state.checks_run.append("inventory")
        return {
            "documents": len(corpus.docs),
            "missing": len(corpus.missing),
            "unreadable": len(self.documents) - len(readable),
            "people_masked": len(corpus.masker.d.people),
            "uncertain_spans": len(corpus.uncertain_spans()),
        }

    async def extract_claims(self, state: ReviewState) -> Counts:
        corpus = _corpus(state)
        state.checks_run.append("claims")
        doc = next(iter(corpus.find_special("claims", self.cfg.coverage)), None)
        if doc is None:
            state.claim_errors = ["No claims document identified"]
            return {"claims": 0}
        extraction = ClaimExtraction(doc, self.cfg.coverage)
        await self._run_agent(
            "claims", claims_agent.INSTRUCTIONS, claims_agent.claims_prompt(doc), extraction, CLAIMS_OUTPUT_TOKENS
        )
        state.claims = list(extraction.claims.values())
        state.claim_errors = [f"{label}: {problem}" for label, problem in extraction.errors.items()]
        for claim in state.claims:
            if evidence := cite_masked_quote(doc, claim["text"]):
                state.evidence[evidence["eid"]] = evidence | {"role_in_finding": "claim"}
                state.claim_evidence[claim["claim_id"]] = evidence["eid"]
        return {"claims": len(state.claims), "invalid": len(state.claim_errors)}

    async def investigate(self, state: ReviewState) -> Counts:
        task = Investigation(_corpus(state), self.cfg.coverage, state.claims, self.budget, self.log)
        try:
            if not task.finished:
                await self._run_agent(
                    "investigate", investigator.INSTRUCTIONS, task.prompt(), task, investigator.MAX_OUTPUT_TOKENS
                )
        finally:
            state.evidence |= {item["eid"]: item for item in task.evidence.values()}
            state.needs_met = task.met
            state.rejected = list(task.rejected.values())
        if task.reported:  # an agent that never delivered did not check anything, so the run can't PASS
            state.checks_run.append("coverage")
        return task.counts

    async def assess(self, state: ReviewState) -> Counts:
        """Compare every claim with the evidence, then look for risks in all documents."""
        facts = read_facts(_corpus(state))
        state.evidence |= {fact.eid: fact.fact.extra["evidence"] for fact in facts}
        assessment = evaluate_claims(
            _corpus(state),
            self.cfg,
            state.claims,
            facts,
            state.claim_evidence,
            state.evidence,
            state.claim_errors,
            state.needs_met,
        )
        state.checks_run.append("calculations")
        state.result = evaluate_risks(assessment)
        unresolved = require_evidence(state.result)
        state.checks_run += ["citations", "risks"]
        return {
            "figures": len(facts),
            "findings": len(state.result.findings),
            "evidence": len(state.result.evidence),
            "unresolved": unresolved,
        }

    async def decide(self, state: ReviewState) -> Counts:
        """Apply the policy and save the outcome with the issues a person has to answer."""
        gate = evaluate_gate(self._gate_inputs(state), self.cfg.policy).to_dict()
        result, run_id = state.result, self.run["run_id"]
        cited = {eid for finding in result.findings for eid in finding["evidence"]}
        reviews = self._reviews(result, gate)
        repo, owner, case_id = self.repo, self.owner, self.case_id
        repo.put_many(
            repo.evidence_item(owner, case_id, run_id, {**item, "run_id": run_id})
            for eid, item in result.evidence.items()
            if eid in cited
        )
        repo.put_many(repo.finding_item(owner, case_id, run_id, {**f, "run_id": run_id}) for f in result.findings)
        repo.put_many(repo.review_item(owner, case_id, review) for review in reviews)
        counts = {
            "findings": len(result.findings),
            "evidence": len(cited),
            "reviews": len(reviews),
            "invalid_citations": len(state.rejected),
        }
        saved_claim_fields = ("claim_id", "text", "category", "metric", "value", "currency", "parent_id")
        self.run = repo.update_run(
            self.run,
            gate=gate["gate"],
            gate_detail=gate,
            summary=result.summary,
            claims=[{key: claim[key] for key in saved_claim_fields} for claim in state.claims],
            coverage_gaps=result.coverage_gaps,
            invalid_citations=state.rejected[:REJECTIONS_SAVED],
            counts=counts,
            pending_status=RunStatus.INCOMPLETE if state.stop_reason else RunStatus.COMPLETE,
            cost=self.budget.cost(),
            disposition=self.run.get("disposition") or Disposition.PENDING,
            abort_reason=state.stop_reason,
        )
        repo.append_event(
            owner,
            case_id,
            "RUN_RESULT",
            "system:worker",
            {
                "gate": gate["gate"],
                "blocking": gate["blocking_rules"],
                "policy_hash": self.run.get("policy_hash"),
                "model_id": self.run.get("model_id"),
                "prompt_version": PROMPT_VERSION,
                **counts,
            },
            run_id,
        )
        return counts

    def _gate_inputs(self, state: ReviewState) -> GateInputs:
        result = state.result
        supplied = {d.get("doc_id") for d in self.documents}
        missing = state.corpus.missing if state.corpus else [i for i in self.inventory if i["doc_id"] not in supplied]
        conditions = [
            f"{f['finding_id']}: {f['title']}" for f in result.findings if f["requires_review"] and not f["rule_ids"]
        ]
        if state.stop_reason:
            conditions.append(f"Run stopped: {state.stop_reason}")
        return GateInputs(
            completed=state.stop_reason is None,
            checks_run=state.checks_run,
            failed_stages=[state.failed_step] if state.failed_step else [],
            missing_documents=[m["doc_id"] for m in missing],
            claims_total=len(state.claims),
            claims_supported=result.claims_supported,
            coverage_gaps=list(dict.fromkeys(result.coverage_gaps)),
            invalid_citations=len(state.rejected),
            review_conditions=conditions,
            budget_exhausted=self.budget.exhausted,
            hits=[hit for hit in result.hits if hit.rule_id != "MISSING_REQUIRED_DOCUMENT"],
        )

    def _reviews(self, result: EvalResult, gate: dict[str, Any]) -> list[dict[str, Any]]:
        reviews = [
            self._review(
                finding_id=f["finding_id"],
                title=f["title"],
                kind=f["kind"],
                rule_ids=f["rule_ids"],
                priority=f["priority"] or "P3",
                blocking=any(self.cfg.policy.is_blocking(rule) for rule in f["rule_ids"]),
                automated={"verdict": f["verdict"], "rule_ids": f["rule_ids"]},
            )
            for f in result.findings
            if f["requires_review"] or f["rule_ids"]
        ]
        return reviews + [
            self._review(
                finding_id=None,
                title=f"{reason['code']}: {reason['detail']}",
                kind="RUN",
                rule_ids=[reason["code"]],
                priority="P1",
                blocking=False,
                automated={"reason": reason["code"]},
            )
            for reason in gate["reasons"]
            if reason["code"] in RUN_LEVEL_REASONS
        ]

    def _review(self, **details: Any) -> dict[str, Any]:
        return {
            "review_id": new_id("rev"),
            "run_id": self.run["run_id"],
            "status": ReviewStatus.OPEN,
            "history": [],
            "version": 1,
            "created_at": now_iso(),
            **details,
        }

    async def report(self, state: ReviewState) -> Counts:
        keys = build_report_snapshot(self.repo, self.owner, self.case_id, self.run["run_id"])
        return {"snapshot": keys["snapshot"]}


class Step(Executor):
    """Runs one step, reports its progress, and turns a failure into a stopped run that still gets a result."""

    def __init__(self, review: Review, name: str, action: Callable[[ReviewState], Awaitable[Counts]]) -> None:
        super().__init__(id=name)
        self._review = review
        self._action = action

    @handler
    async def run(self, state: ReviewState, ctx: WorkflowContext[ReviewState, ReviewState]) -> None:
        started = time.perf_counter()
        with log_context(stage=self.id):
            self._review.publish(self.id, "RUNNING")
            try:
                self._review.publish(self.id, "DONE", await self._action(state))
            except RunStopped as exc:
                log.warning("stage.stopped", stage_name=self.id, error_code=exc.code)
                self._stop(state, "BLOCKED", exc.code, exc.code)
            except Exception as exc:
                log.exception("stage.failed", stage_name=self.id)
                if self.id == "decide":  # without a saved result there is nothing to show; the run is marked FAILED
                    raise
                self._stop(state, "FAILED", type(exc).__name__, f"STAGE_ERROR:{self.id}")
            log.info("stage.done", stage_name=self.id, duration_ms=round((time.perf_counter() - started) * 1000))
        if self.id == "report":
            await ctx.yield_output(state)
        else:
            await ctx.send_message(state)

    def _stop(self, state: ReviewState, status: str, shown_reason: str, stop_reason: str) -> None:
        state.failed_step, state.stop_reason = self.id, stop_reason
        self._review.publish(self.id, status, {"reason": shown_reason})


def require_evidence(result: EvalResult) -> int:
    """Remove citations that don't resolve and send their findings to review. Returns how many findings had any."""
    unresolved = 0
    for finding in result.findings:
        known = [eid for eid in finding["evidence"] if eid in result.evidence]
        if len(known) < len(finding["evidence"]):
            unresolved += 1
            finding["evidence"] = known
            finding["requires_review"] = True
            finding["limitations"].append("Some cited evidence could not be resolved and was removed.")
        inputs = [eid for calculation in finding["calculations"] for eid in calculation["inputs"]]
        if any(eid and eid not in result.evidence for eid in inputs):
            finding["requires_review"] = True
            finding["limitations"].append("A calculation operand is not bound to validated evidence.")
    return unresolved


def _corpus(state: ReviewState) -> Corpus:
    if state.corpus is None:
        raise RuntimeError("prepare has not run")
    return state.corpus
