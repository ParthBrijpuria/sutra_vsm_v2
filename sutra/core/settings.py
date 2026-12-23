"""User settings with v1 defaults (Q53). Stored in ~/.sutra/settings.json."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from sutra.core.documents import Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle, Model, Role

DEFAULT_MODELS: dict[Role, str] = {
    Role.S5: "opus",
    Role.S4: "opus",
    Role.S3: "sonnet",
    Role.S3_STAR: "sonnet",
    Role.LEAF: "sonnet",
    Role.S2: "haiku",
}

BUDGET_PRESETS: dict[str, BudgetBundle] = {
    "small": BudgetBundle(cost_usd=2.0, turns=150, seconds=30 * 60),
    "medium": BudgetBundle(cost_usd=10.0, turns=600, seconds=2 * 60 * 60),
    "large": BudgetBundle(cost_usd=40.0, turns=2000, seconds=6 * 60 * 60),
}


class AlgedonicThresholds(Model):
    low_budget_fraction: float = Field(default=0.10, ge=0, le=1)
    repeated_audit_failures: int = Field(default=3, ge=1)


class Settings(Model):
    models: dict[Role, str] = Field(default_factory=lambda: dict(DEFAULT_MODELS))
    max_depth: int = Field(default=3, ge=0)
    max_concurrent_calls: int = Field(default=4, ge=1)
    reserve_fraction: float = Field(default=0.15, ge=0, lt=1, description="Kept by a unit that splits when an estimate "
                                    "is missing")
    replan_share: float = Field(default=0.05, ge=0, le=1, description="Of the project's budget: once replanning for lack "
                                "of budget has cost this much, the user is asked instead")
    thresholds: AlgedonicThresholds = Field(default_factory=AlgedonicThresholds)
    organisation_policy: Policy = Field(
        default_factory=lambda: Policy(
            kind=PolicyLayerKind.ORGANISATION,
            outbound_requires_approval=True,
            allowed_connectors=[],  # F1: none by default; the user can add connectors (e.g. Gmail) in Settings
        )
    )
    question_budget: BudgetBundle = Field(
        default_factory=lambda: BudgetBundle(cost_usd=0.5, turns=20, seconds=300),
        description="Small fixed allowance per follow-up question (Q59)",
    )
    call_retries: int = Field(default=2, ge=0, description="Retries per failed CLI call (Q54)")
    library_enabled: bool = Field(default=True, description="Keep finished work and offer it to new projects "
                                  "(sutra/library)")
    improve_rounds: int = Field(default=2, ge=0, le=5, description="Most turns a worker gets to check and improve its first "
                                "version before the audit (0: none)")
    parent_check: Literal["full", "focused"] = Field(default="full", description="How a unit that split is checked against its "
                                                     "own criteria: everything again from the evidence, or in full only what "
                                                     "its parts' checks don't show and what crosses between them")
    limit_reports: int = Field(default=3, ge=1, description="Reports of a limit one worker may make before a person is asked")
    observer_cap_usd: float = Field(default=1.0, ge=0, description="The observer's own spend cap per project "
                                    "(docs/observer.md); never the run's budget")
    observer_models: dict[str, str] = Field(default_factory=lambda: {"caption": "haiku", "ask": "sonnet"})
