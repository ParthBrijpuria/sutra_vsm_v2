"""In-test fakes for the orchestrator: a scripted runner and small role drivers.

The real `FakeRunner` (Runtime) and drivers (VSM) are built elsewhere; these keep the
engine's tests independent of both.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timezone
from typing import Any

from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.changes import Changes
from sutra.core.domain import BudgetBundle, CheckLevel, Role, UnitKind, UnitState
from sutra.core.protocols import AgentResult, AgentSessionSpec, AgentTurn, RunErrorKind
from sutra.core.views import UnitView

TS = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)


class ScriptedRunner:
    """Answers each turn from a per-(unit, role) queue of results, else a default success.

    `hold(unit, role)` makes calls for that key block until `release(...)`, to test the cap,
    pausing and crashes mid-call.
    """

    def __init__(self, cost: float = 0.01, turns: int = 1) -> None:
        self.cost, self.turns = cost, turns
        self.queues: dict[tuple[str, Role], deque[AgentResult | Callable[[], AgentResult]]] = defaultdict(deque)
        self.calls: list[tuple[AgentSessionSpec, AgentTurn, bool]] = []
        self.cancelled: list[tuple[str, str | None]] = []
        self.running = 0
        self.peak = 0
        self._holds: dict[Any, asyncio.Event] = {}
        self.started = asyncio.Event()

    def script(self, unit_id: str, role: Role, *results: AgentResult) -> None:
        self.queues[(unit_id, role)].extend(results)

    def hold(self, key: Any = "*") -> asyncio.Event:
        ev = self._holds[key] = asyncio.Event()
        return ev

    def release(self, key: Any = "*") -> None:
        self._holds.pop(key).set()

    async def run_turn(self, spec: AgentSessionSpec, turn: AgentTurn, *, resume: bool) -> AgentResult:
        self.calls.append((spec, turn, resume))
        self.running += 1
        self.peak = max(self.peak, self.running)
        self.started.set()
        try:
            for key in ((spec.unit_id, spec.role), spec.unit_id, "*"):
                if key in self._holds:
                    await self._holds[key].wait()
                    break
            q = self.queues.get((spec.unit_id, spec.role))
            if q:
                r = q.popleft()
                r = r() if callable(r) else r
                return r.model_copy(update={"session_id": spec.session_id})
            return AgentResult(ok=True, text="done", session_id=spec.session_id, cost_usd=self.cost,
                               turns=self.turns, duration_ms=1500)
        finally:
            self.running -= 1

    async def cancel(self, project_id: str, unit_id: str | None = None) -> None:
        self.cancelled.append((project_id, unit_id))

    async def discover_connectors(self) -> list[str]:
        return ["claude.ai Gmail"]


def ok(cost: float = 0.01, turns: int = 1, structured: dict | None = None) -> AgentResult:
    return AgentResult(ok=True, session_id="", cost_usd=cost, turns=turns, duration_ms=1000, structured=structured)


def fail(kind: RunErrorKind = RunErrorKind.CRASH, retry_after: int | None = None, turns: int = 0) -> AgentResult:
    return AgentResult(ok=False, session_id="", error_kind=kind, error=f"{kind.value} error", turns=turns,
                       retry_after_seconds=retry_after)


Handler = Callable[[e.EventBase, UnitView, Any], Awaitable[list[e.EventBase] | None]]


class FnDriver:
    """A role driver made of a function; optional `target(event, state)` picks the unit."""

    def __init__(self, role: Role, triggers: Sequence[str], fn: Handler,
                 target: Callable[[e.EventBase, Any], str | None] | None = None) -> None:
        self.role = role
        self._triggers = list(triggers)
        self.fn = fn
        self.seen: list[tuple[str, str]] = []
        if target is not None:
            self.target_unit = target

    def triggers(self) -> Sequence[str]:
        return self._triggers

    async def handle(self, event, view, runner):
        self.seen.append((event.type, view.unit.id))
        return await self.fn(event, view, runner) or []


async def call(view: UnitView, runner, role: Role, prompt: str = "work", handles: list[int] = []) -> AgentResult:
    return await runner.call(role, f"You are {role.value}", AgentTurn(prompt=prompt, purpose=prompt, handles=handles))


async def change_done(orch, change_request_id: str) -> None:
    """The root, a leaf, gets the change, makes it and submits it."""
    at = {"ts": orch.now(), "project_id": orch.project_id}
    root = orch.state.project.root_unit_id
    routed, *_ = await orch.append(e.ChangeRouted(**at, change_request_id=change_request_id, route=d.ChangeRoute(
        at_unit_id=root, to_existing_child=root, reason="change")))
    await orch.append(
        e.AgentCallStarted(**at, unit_id=root, call_id="c-x", role=Role.LEAF, session_id="s", model="m",
                           purpose="change request", handles=[routed.seq]),
        e.AgentCallFinished(**at, unit_id=root, call_id="c-x", role=Role.LEAF, ok=True, cost_usd=0, turns=0,
                            duration_ms=0),
        e.DeliverableSubmitted(**at, unit_id=root, summary="changed"))
    await orch.idle()


def ev(cls, view: UnitView, unit_id: str | None = "<view>", **kw):
    uid = view.unit.id if unit_id == "<view>" else unit_id
    return cls(ts=TS, project_id=view.project.id, unit_id=uid, **kw)


def crit() -> list[d.AcceptanceCriterion]:
    return [d.AcceptanceCriterion(id="c1", description="works")]


def child_policy() -> d.Policy:
    return d.Policy(kind=d.PolicyLayerKind.CHILD_IDENTITY, forbidden=[])


def proposed(title: str, cost: float = 2.0, turns: int = 100, seconds: int = 1200) -> d.ProposedChild:
    budget = BudgetBundle(cost_usd=cost, turns=turns, seconds=seconds)
    return d.ProposedChild(key=title.lower(), title=title, goal=f"Do {title}", acceptance=crit(), estimate=d.ResourceEstimate(
        minimum=budget.scaled(0.5), expected=budget, high=budget, activities=[], basis=d.EstimateBasis.BREAKDOWN))


def create_children(view: UnitView, kids: list[tuple[str, d.ProposedChild]]) -> list[e.EventBase]:
    """Raw unit-creation events for `view.unit`'s children, as a driver might propose them (guarded path)."""
    parent = view.unit
    out: list[e.EventBase] = [ev(e.UnitKindChanged, view, parent.id, kind=UnitKind.VIABLE)]
    for uid, pc in kids:
        out.append(ev(e.UnitCreated, view, uid, parent_id=parent.id, depth=parent.depth + 1, title=pc.title,
                      path=f"{parent.path}/{uid}", policy=child_policy()))
        out.append(ev(e.BudgetAllocated, view, uid, from_unit_id=parent.id, amount=pc.budget,
                      reserve=BudgetBundle.zero()))  # the guard sets the real reserve
        out.append(ev(e.ContractSigned, view, uid, contract=d.Contract(
            id=f"k-{uid}", unit_id=uid, goal=pc.goal, acceptance=pc.acceptance, budget=pc.budget)))
        out.append(ev(e.ChildIdentityWritten, view, uid, policy=child_policy(), written_by=parent.id))
    return out


def mini_vsm(children: tuple[str, ...] = ("A", "B")) -> list[FnDriver]:
    """A tiny scripted VSM: intake, design (applied by the engine), leaf work, audits, acceptance, Final,
    follow-up classification (text ending in '?' is a question), and change requests routed to the first child."""

    async def s5_intake(event, view, runner):
        if event.type == "unit_created" and event.parent_id is None:
            await call(view, runner, Role.S5, "intake questions")
            return [ev(e.IntakeQuestionsAsked, view, questions=d.IntakeQuestions(questions=[
                d.IntakeQuestion(question="Who is it for?", why="audience")]))]
        if event.type == "intake_answered":
            await call(view, runner, Role.S5, "identity")
            return [ev(e.IdentityProposed, view, identity=d.IdentityStatement(
                tascoi=d.Tascoi(transformation="goal into result", actors=["units"], suppliers=["user"],
                                customers=["user"], owners=["user"], interveners=[]),
                statement="Transforms the goal into a result for the user."))]
        return []

    async def s3(event, view, runner):
        if event.type == "identity_proposed":
            await call(view, runner, Role.S3, "first structure")
            analysis = d.S4Analysis(activities=[d.Activity(name=c, description=c) for c in children],
                                    drivers=[d.ComplexityDriver.TECHNOLOGY])
            kids = [proposed(c) for c in children]
            kids[0] = kids[0].model_copy(update={"provides": ["i-api"]})
            kids[1] = kids[1].model_copy(update={"consumes": ["i-api"]})
            iface = d.InterfaceSpec(id="i-api", name="API", description="the API", path="units/root/_interfaces/i-api/api.json",
                                    provider=kids[0].key, consumers=[kids[1].key])
            structure = d.SplitProposal(unit_id=view.unit.id, reason="two skills",
                                        driver=d.ComplexityDriver.TECHNOLOGY, children=kids, interfaces=[iface])
            contract = d.Contract(id="k-root", unit_id=view.unit.id, goal=view.project.goal, acceptance=crit(),
                                  budget=view.budget.allocated)
            return [ev(e.DesignProposed, view, analysis=analysis, contract=contract, structure=structure)]
        if event.type == "change_request_started":
            target = view.children[0].id
            text = next(x.text for x in view.history
                        if x.type == "change_request_queued" and x.change_request_id == event.change_request_id)
            more = BudgetBundle(cost_usd=1.0, turns=50, seconds=600)
            return [ev(e.BudgetAllocated, view, target, from_unit_id=view.unit.id, amount=more,
                       reserve=BudgetBundle.zero()),
                    ev(e.ChangeRouted, view, None, change_request_id=event.change_request_id,
                       route=d.ChangeRoute(at_unit_id=view.unit.id, to_existing_child=target, reason=text)),
                    ev(e.UnitStateChanged, view, view.unit.id, state=UnitState.WORKING, reason=text),
                    ev(e.UnitStateChanged, view, target, state=UnitState.WORKING, reason=text)]
        return []

    async def leaf(event, view, runner):
        unit = view.unit
        if unit.kind != UnitKind.LEAF or unit.parent_id is None:
            return []
        if event.type == "unit_state_changed" and event.state != UnitState.WORKING:
            return []
        r = await call(view, runner, Role.LEAF, "work", [x.seq for x in Changes(view.history).waiting(unit.id)])
        if not r.ok:
            return [ev(e.ProgressReported, view, text=f"call failed: {r.error}")]
        return [ev(e.DeliverableSubmitted, view, summary=f"{unit.title} done")]

    async def audit(event, view, runner):
        await call(view, runner, Role.S3_STAR, "audit")
        return [ev(e.AuditCompleted, view, result=d.AuditResult(unit_id=view.unit.id, level="unit", passed=True,
                                                                results=[], summary="ok")),
                ev(e.CheckRecorded, view, level=CheckLevel.UNIT, passed=True),
                ev(e.UnitStateChanged, view, state=UnitState.DELIVERED)]

    async def integrate(event, view, runner):
        if event.state != UnitState.DELIVERED:
            return []
        kids = view.children
        if any(k.state == UnitState.WORKING for k in kids):
            return []
        await call(view, runner, Role.S3, "integrate")
        out: list[e.EventBase] = []
        for k in [k for k in kids if k.state == UnitState.DELIVERED]:
            out += [ev(e.CheckRecorded, view, k.id, level=CheckLevel.PARENT, passed=True),
                    ev(e.UnitStateChanged, view, k.id, state=UnitState.ACCEPTED)]
        for uid in [view.unit.id, *(k.id for k in kids if k.state != UnitState.FINAL)]:
            out += [ev(e.CheckRecorded, view, uid, level=CheckLevel.ROOT, passed=True),
                    ev(e.UnitStateChanged, view, uid, state=UnitState.FINAL)]
        return out

    async def follow_ups(event, view, runner):
        if event.type == "follow_up_received":
            await call(view, runner, Role.S5, "classify")
            kind = d.FollowUpKind.QUESTION if event.text.endswith("?") else d.FollowUpKind.CHANGE_REQUEST
            return [ev(e.FollowUpClassified, view, None, follow_up_id=event.follow_up_id,
                       classification=d.FollowUpClassification(kind=kind, reason="scripted"))]
        if event.type == "follow_up_classified" and event.classification.kind == d.FollowUpKind.QUESTION:
            await call(view, runner, Role.S5, "answer")
            return [ev(e.QuestionAnswered, view, None, follow_up_id=event.follow_up_id, answer="Because.")]
        return []

    async def s5_child_identity(event, view, runner):
        if event.parent_id is None:
            return []
        await call(view, runner, Role.S5, "child identity")
        return [ev(e.ChildIdentityWritten, view, event.unit_id, written_by=view.unit.id,
                   policy=view.policy.model_copy(update={"kind": d.PolicyLayerKind.CHILD_IDENTITY,
                                                         "rules": [*view.policy.rules, "stay in scope"]}))]

    def parent_target(event, state):
        return state.units[event.unit_id].parent_id if event.unit_id in state.units else None

    return [
        FnDriver(Role.S5, ["unit_created", "intake_answered"], s5_intake),
        FnDriver(Role.S3, ["identity_proposed", "change_request_started"], s3),
        FnDriver(Role.LEAF, ["contract_signed", "unit_state_changed"], leaf,
                 target=lambda event, state: event.contract.unit_id if event.type == "contract_signed"
                 else event.unit_id),
        FnDriver(Role.S3_STAR, ["deliverable_submitted"], audit),
        FnDriver(Role.S3, ["unit_state_changed"], integrate, target=parent_target),
        FnDriver(Role.S5, ["follow_up_received", "follow_up_classified"], follow_ups),
        FnDriver(Role.S5, ["unit_created"], s5_child_identity, target=parent_target),
    ]
