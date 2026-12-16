"""Shared helpers for VSM tests (imported as a plain module; tests/vsm is on sys.path)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sutra.core.events import parse_event

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "events"
FIXED_TS = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def load_events(name: str) -> list:
    with open(FIXTURES / name, encoding="utf-8") as f:
        return [parse_event(line) for line in f if line.strip()]


class Ids:
    """Deterministic id factory for tests."""

    def __init__(self) -> None:
        self.n = 0

    def __call__(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.n}"


# ---------------------------------------------------------------- driver test kit
from dataclasses import dataclass, field as dfield  # noqa: E402
from typing import Any  # noqa: E402

from sutra.core.documents import Contract, Policy, PolicyLayerKind  # noqa: E402
from sutra.core.domain import (  # noqa: E402
    BudgetBundle, Project, ProjectStatus, Role, Unit, UnitBudget, UnitKind,
)
from sutra.core.protocols import AgentResult, AgentTurn  # noqa: E402
from sutra.core.settings import Settings  # noqa: E402
from sutra.core.views import UnitView  # noqa: E402

ORG = Policy(kind=PolicyLayerKind.ORGANISATION, forbidden=["Spend money"], allowed_connectors=["claude.ai Gmail"])
BRIEF = Policy(kind=PolicyLayerKind.GOAL_BRIEF, rules=["Keep it simple"])
ROOT_POLICY = Policy(kind=PolicyLayerKind.CHILD_IDENTITY, forbidden=["Spend money"],
                     allowed_connectors=["claude.ai Gmail"], rules=["Keep it simple"])


@dataclass
class Call:
    role: Role
    system: str
    turn: AgentTurn


@dataclass
class ScriptedRunner:
    """A UnitRunner returning scripted answers per purpose, in order. Records every call."""

    answers: dict[str, list[Any]] = dfield(default_factory=dict)
    calls: list[Call] = dfield(default_factory=list)

    def add(self, purpose: str, *answers: Any) -> "ScriptedRunner":
        self.answers.setdefault(purpose, []).extend(answers)
        return self

    async def call(self, role: Role, system_prompt: str, turn: AgentTurn) -> AgentResult:
        self.calls.append(Call(role, system_prompt, turn))
        queue = self.answers.get(turn.purpose)
        if not queue:
            raise AssertionError(f"no scripted answer for purpose {turn.purpose!r}")
        answer = queue.pop(0)
        if isinstance(answer, AgentResult):
            return answer
        if hasattr(answer, "model_dump"):
            answer = answer.model_dump(mode="json")
        if isinstance(answer, dict):
            return AgentResult(ok=True, structured=answer, session_id="s", cost_usd=0.01, turns=1)
        return AgentResult(ok=True, text=str(answer), session_id="s", cost_usd=0.01, turns=1)

    def purposes(self) -> list[str]:
        return [c.turn.purpose for c in self.calls]


def unit(uid: str, *, parent: str | None = None, depth: int = 0, title: str | None = None,
         kind: UnitKind = UnitKind.LEAF, path: str | None = None, project: str = "p1") -> Unit:
    return Unit(id=uid, project_id=project, parent_id=parent, depth=depth, kind=kind, title=title or uid,
                created_at=FIXED_TS, path=path or (f"units/root" if parent is None else f"units/root/{uid}"))


def budget(cost: float = 10, turns: int = 600, seconds: int = 7200) -> BudgetBundle:
    return BudgetBundle(cost_usd=cost, turns=turns, seconds=seconds)


def make_view(u: Unit, *, status: ProjectStatus = ProjectStatus.RUNNING, history: list | None = None,
              children: list[Unit] | None = None, child_contracts: dict[str, Contract] | None = None,
              contract: Contract | None = None, policy: Policy = ROOT_POLICY, identity=None,
              intake_answers: list[str] | None = None, allocated: BudgetBundle | None = None,
              settings: Settings | None = None, goal: str = "Build an expense-sharing web app") -> UnitView:
    alloc = allocated or budget()
    return UnitView(
        project=Project(id=u.project_id, name="p", goal=goal, workspace="C:/w", status=status,
                        root_unit_id="u-root", created_at=FIXED_TS),
        unit=u, contract=contract, policy=policy, policy_chain=[ORG, BRIEF, policy], identity=identity,
        intake_answers=intake_answers or [],
        budget=UnitBudget(allocated=alloc, reserve=alloc.scaled(0.15), delegated=BudgetBundle.zero(),
                          spent=BudgetBundle.zero()),
        budget_total=alloc, parent_id=u.parent_id, children=children or [],
        child_contracts=child_contracts or {}, settings=settings or Settings(), history=history or [],
    )


class FakeState:
    """Just enough of the engine's projection for `target_unit`."""

    def __init__(self, units: list[Unit], root: str = "u-root"):
        self.units = {u.id: u for u in units}

        class _P:
            root_unit_id = root

        self.project = _P()
