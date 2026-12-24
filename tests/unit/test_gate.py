from pathlib import Path

import pytest

from diligence.config_loader import Policy, load_config
from diligence.gate import REQUIRED_CHECKS, GateInputs, RuleHit, evaluate_gate

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def policy() -> Policy:
    return load_config(ROOT / "config").policy


def clean(**kw) -> GateInputs:
    base = dict(completed=True, checks_run=list(REQUIRED_CHECKS), claims_total=5, claims_supported=5)
    base.update(kw)
    return GateInputs(**base)


def test_pass_only_when_everything_clean(policy):
    assert evaluate_gate(clean(), policy).gate == "PASS"


def test_verified_blocking_rule_fails_even_with_missing_inputs(policy):
    g = evaluate_gate(
        clean(missing_documents=["07"], claims_supported=1, hits=[RuleHit("MATERIAL_ARR_GAP", True, "F1")]), policy
    )
    assert g.gate == "FAIL" and g.blocking_rules == ["MATERIAL_ARR_GAP"]


def test_unverified_blocking_rule_flags_not_fails(policy):
    g = evaluate_gate(clean(hits=[RuleHit("MATERIAL_ARR_GAP", False, "F1")]), policy)
    assert g.gate == "FLAG"


@pytest.mark.parametrize(
    "kw,code",
    [
        ({"missing_documents": ["08"]}, "MISSING_REQUIRED_DOCUMENT"),
        ({"failed_stages": ["navigate"]}, "STAGE_FAILED"),
        ({"claims_total": 0, "claims_supported": 0}, "EMPTY_CLAIM_SET"),
        ({"coverage_gaps": ["C1: no mrr history"]}, "INCOMPLETE_COVERAGE"),
        ({"invalid_citations": 2}, "INVALID_CITATION"),
        ({"budget_exhausted": True}, "BUDGET_EXHAUSTED"),
        ({"review_conditions": ["F2: ambiguous"]}, "REVIEW_CONDITION"),
        ({"claims_supported": 4}, "CLAIMS_NOT_SUPPORTED"),
        ({"completed": False}, "INCOMPLETE_ANALYSIS"),
        ({"checks_run": ["inventory"]}, "CHECKS_NOT_RUN"),
        ({"hits": [RuleHit("RUNWAY_BELOW_THRESHOLD", True)]}, "RUNWAY_BELOW_THRESHOLD"),
    ],
)
def test_flag_conditions(policy, kw, code):
    g = evaluate_gate(clean(**kw), policy)
    assert g.gate == "FLAG"
    assert code in {r["code"] for r in g.reasons}


def test_unknown_rule_ids_cannot_pass(policy):
    g = evaluate_gate(clean(hits=[RuleHit("SOMETHING_NEW", True)]), policy)
    assert g.gate == "FLAG"
    assert g.rules[0]["known"] is False and g.rules[0]["priority"] == "P2"


def test_policy_driven_blocking(policy):
    p2 = policy.model_copy(update={"blocking": [*policy.blocking, "MISSING_REQUIRED_DOCUMENT"]})
    assert evaluate_gate(clean(missing_documents=["07"]), p2).gate == "FAIL"
    assert evaluate_gate(clean(missing_documents=["07"]), policy).gate == "FLAG"


def test_exception_fails_closed_to_flag(policy):
    class Boom(GateInputs):
        @property
        def hits(self):  # type: ignore[override]
            raise RuntimeError("boom")

    bad = clean()
    object.__setattr__(bad, "hits", None)  # iterating None raises inside evaluation
    g = evaluate_gate(bad, policy)
    assert g.gate == "FLAG" and g.reasons[0]["code"] == "GATE_ERROR"


def test_policy_validation_rejects_unknown_blocking_rule():
    with pytest.raises(ValueError):
        Policy.model_validate(
            {
                "version": "x",
                "arr_gap_pct_of_claim": 20,
                "cap_total_tolerance_percentage_points": 0.1,
                "runway_review_months": 6,
                "blocking": ["NOPE"],
                "rules": {},
            }
        )
