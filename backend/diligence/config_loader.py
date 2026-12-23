"""Load and validate the versioned YAML policy, coverage and budget files."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    """An unknown key in a YAML file is an error, not a silently ignored setting."""

    model_config = ConfigDict(extra="forbid")


class RuleDef(_Strict):
    priority: str = Field(pattern=r"^P[1-3]$")
    description: str


class Policy(_Strict):
    version: str
    arr_gap_pct_of_claim: Decimal = Field(ge=0)
    cap_total_tolerance_percentage_points: Decimal = Field(ge=0)
    runway_review_months: Decimal = Field(ge=0)
    blocking: list[str]
    rules: dict[str, RuleDef]

    def model_post_init(self, _ctx: Any) -> None:
        unknown = [r for r in self.blocking if r not in self.rules]
        if unknown:
            raise ValueError(f"blocking rules not in catalogue: {unknown}")

    def priority(self, rule_id: str) -> str:
        return self.rules[rule_id].priority if rule_id in self.rules else "P2"

    def is_blocking(self, rule_id: str) -> bool:
        return rule_id in self.blocking


class RoleDef(_Strict):
    independent: bool
    keywords: list[str]


class RequirementDef(_Strict):
    roles: list[str]
    keywords: list[str]


class CategoryDef(_Strict):
    keywords: list[str]
    requirements: dict[str, RequirementDef]


class SpecialDoc(_Strict):
    doc_ids: list[str]
    title_keywords: list[str]


class Coverage(_Strict):
    version: str
    document_roles: dict[str, RoleDef]
    special_documents: dict[str, SpecialDoc]
    limited_corroboration_keywords: list[str]
    limited_text_phrases: dict[str, list[str]] = {}
    claim_categories: dict[str, CategoryDef]
    risk_scanners: dict[str, list[str]]

    def model_post_init(self, _ctx: Any) -> None:
        for cat, cdef in self.claim_categories.items():
            for req, rdef in cdef.requirements.items():
                bad = [r for r in rdef.roles if r not in self.document_roles]
                if bad:
                    raise ValueError(f"{cat}.{req} references unknown roles {bad}")


class PerRun(_Strict):
    max_model_calls: int = Field(gt=0)
    max_tool_calls: int = Field(gt=0)
    max_input_tokens: int = Field(gt=0)
    max_output_tokens: int = Field(gt=0)


class ModelRates(_Strict):
    input_usd_per_million: Decimal | None = None
    output_usd_per_million: Decimal | None = None
    rate_date: str | None = None


class Pricing(_Strict):
    region: str
    models: dict[str, ModelRates]


class PaidRuns(_Strict):
    per_person: int
    everyone: int


class ModelPacing(_Strict):
    requests_per_minute: int = Field(gt=0)
    max_attempts: int = Field(ge=1)
    throttle_backoff_seconds: int = Field(ge=0)
    error_backoff_seconds: int = Field(ge=0)


class Budget(_Strict):
    per_run: PerRun
    paid_runs_per_utc_day: PaidRuns
    time: dict[str, int]
    concurrency: dict[str, int]
    model_pacing: ModelPacing
    limits: dict[str, int]
    pricing: Pricing


@dataclass(frozen=True)
class LoadedConfig:
    policy: Policy
    coverage: Coverage
    budget: Budget
    policy_hash: str
    coverage_hash: str
    budget_hash: str


def load_config(config_dir: Path) -> LoadedConfig:
    """The hashes are recorded with every run, so a result can be traced to the exact files that produced it."""
    policy, coverage, budget = ((config_dir / f"{name}.yaml").read_bytes() for name in ("policy", "coverage", "budget"))
    return LoadedConfig(
        policy=Policy.model_validate(yaml.safe_load(policy)),
        coverage=Coverage.model_validate(yaml.safe_load(coverage)),
        budget=Budget.model_validate(yaml.safe_load(budget)),
        policy_hash=hashlib.sha256(policy).hexdigest(),
        coverage_hash=hashlib.sha256(coverage).hexdigest(),
        budget_hash=hashlib.sha256(budget).hexdigest(),
    )
