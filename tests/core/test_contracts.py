"""Contract tests: fixtures round-trip, budget arithmetic, policy narrowing, schemas for --json-schema."""

import json
from pathlib import Path

import pytest

from sutra.core import documents as d
from sutra.core.domain import BudgetBundle, Role
from sutra.core.events import EVENT_TYPES, dump_event, parse_event
from sutra.core.settings import Settings
from sutra.core.tools import ROLE_TOOLS, TOOL_INPUTS, connector_prefix

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = sorted((ROOT / "fixtures" / "events").glob("*.jsonl"))


def _kept(old, new) -> bool:
    """Everything in the recorded JSON is still there after a load; newer versions may add fields with defaults."""
    if isinstance(old, dict):
        return isinstance(new, dict) and all(
            [a["name"] for a in new["axes"]] == v if k == "drivers" else k in new and _kept(v, new[k])
            for k, v in old.items())
    if isinstance(old, list):
        return isinstance(new, list) and len(old) == len(new) and all(map(_kept, old, new))
    return old == new


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_fixture_events_round_trip(path: Path) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines, "fixture must not be empty"
    seqs = []
    for line in lines:
        ev = parse_event(line)
        assert _kept(json.loads(line), json.loads(dump_event(ev)))  # v0.1 recordings: S4's drivers became axes
        assert parse_event(dump_event(ev)) == ev
        seqs.append(ev.seq)
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs), "seq must strictly increase"


def test_fixtures_cover_core_event_types() -> None:
    seen = {json.loads(l)["type"] for p in FIXTURES for l in p.read_text(encoding="utf-8").splitlines()}
    must = {"project_created", "unit_created", "split_proposed", "split_decided", "audit_completed", "rework_routed",
            "approval_requested", "algedonic_signal_raised", "change_routed", "failure_analysed",
            "deliverable_manifest_written", "conflict_raised"}
    assert must <= seen
    assert seen <= set(EVENT_TYPES)


def test_budget_arithmetic() -> None:
    a = BudgetBundle(cost_usd=10, turns=100, seconds=600)
    b = BudgetBundle(cost_usd=4, turns=30, seconds=100)
    assert (a - b).turns == 70
    assert (b - a) == BudgetBundle.zero()
    assert a.scaled(0.15).turns == 15
    assert b.fits_within(a) and not a.fits_within(b)
    assert BudgetBundle(cost_usd=1, turns=50, seconds=600).lowest_fraction_of(a) == pytest.approx(0.1)


def test_policy_narrowing() -> None:
    parent = d.Policy(kind=d.PolicyLayerKind.GOAL_BRIEF, forbidden=["spend money"], allowed_connectors=["claude.ai Gmail"])
    ok = d.Policy(kind=d.PolicyLayerKind.CHILD_IDENTITY, forbidden=["spend money", "email anyone"], allowed_connectors=[])
    widens_connectors = d.Policy(kind=d.PolicyLayerKind.CHILD_IDENTITY, forbidden=["spend money"], allowed_connectors=["claude.ai Slack"])
    drops_prohibition = d.Policy(kind=d.PolicyLayerKind.CHILD_IDENTITY)
    no_approval = d.Policy(kind=d.PolicyLayerKind.CHILD_IDENTITY, forbidden=["spend money"], outbound_requires_approval=False)
    assert ok.narrows(parent)
    assert not widens_connectors.narrows(parent)
    assert not drops_prohibition.narrows(parent)
    assert not no_approval.narrows(parent)


@pytest.mark.parametrize("model", [d.IntakeQuestions, d.IdentityStatement, d.S4Analysis, d.SplitProposal,
                                   d.RubricVerdict, d.AuditResult, d.FollowUpClassification, d.ChangeRoute,
                                   d.DeliverableManifest, d.FailureAnalysis, d.Conflict])
def test_decision_documents_have_json_schemas(model) -> None:
    schema = model.model_json_schema()
    assert schema["type"] == "object" and schema["properties"]


def test_every_role_has_tools_and_inputs_exist() -> None:
    for role in Role:
        assert ROLE_TOOLS[role], role
        for tool in ROLE_TOOLS[role]:
            assert tool in TOOL_INPUTS


def test_settings_defaults() -> None:
    s = Settings()
    assert s.max_depth == 3 and s.max_concurrent_calls == 4 and s.reserve_fraction == 0.15
    assert s.models[Role.S5] == "opus" and s.models[Role.S2] == "haiku"
    assert s.thresholds.low_budget_fraction == 0.10 and s.thresholds.repeated_audit_failures == 3
    assert s.organisation_policy.allowed_connectors == []


def test_connector_prefix_matches_cli_naming() -> None:
    assert connector_prefix("claude.ai Gmail") == "mcp__claude_ai_Gmail"
    assert connector_prefix("claude-artifacts") == "mcp__claude-artifacts"
