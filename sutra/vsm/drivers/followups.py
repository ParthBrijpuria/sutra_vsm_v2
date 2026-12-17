"""Follow-ups (Q57-Q64) and failure analysis (Q63).

- FollowUpReceived: root S5 classifies it (question or change request). A question is answered
  straight away from the project's state and history, at any time (Q62). The engine queues change
  requests and starts them once Ready and approved. A user override to "question" is answered too.
- ChangeRequestStarted: if the change alters the identity, root S5 revises it; then the change is
  routed one level at a time (Q64): S4 analyses the impact on this unit's operational units, S3
  gives each part to an existing child or proposes a new one. Only units on the path wake up: a
  leaf that receives a part makes the change; a viable unit routes it further.
- ProjectStatusChanged(FAILED): root S4 explains what failed, where and why, what completed, and
  suggests fixes written as change requests; the run report is written too.
"""

from __future__ import annotations

from pathlib import Path

from sutra.core import events as ev
from sutra.core.documents import (
    ChangeRoute,
    FailureAnalysis,
    FollowUpClassification,
    FollowUpKind,
    IdentityStatement,
    S4Analysis,
)
from sutra.core.domain import BudgetBundle, ProjectStatus, Role, UnitKind, UnitState
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import attachments, render
from sutra.vsm.decisions import ChangePlan
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.history import Tree, unit_budget
from sutra.vsm.lifecycle import basefn, working_events
from sutra.vsm.report import write_run_report
from sutra.vsm.rubric import joint_criteria, process_criteria, slug, titled
from sutra.vsm.summary import collect, project_summary


def _root(event, state) -> str | None:
    return state.project.root_unit_id


class FollowUpDriver(BaseDriver):
    role = Role.S5
    trigger_types = ("follow_up_received", "follow_up_classified")
    target_unit = staticmethod(_root)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        match event:
            case ev.FollowUpReceived():
                c = await self.decide(runner, view, "classify_follow_up", FollowUpClassification,
                                      purpose="classify follow-up", message=event.text,
                                      attached=follow_up_files(view.history, event.follow_up_id),
                                      identity=render.identity(view.identity), status=view.project.status.value)
                out: list = [ev.FollowUpClassified(**self.base(view, None), follow_up_id=event.follow_up_id,
                                                   classification=c)]
                if c.kind == FollowUpKind.QUESTION:
                    out += await self.answer(view, runner, event.follow_up_id, event.text)
                return out
            case ev.FollowUpClassified(overridden_by_user=True, classification=c) if c.kind == FollowUpKind.QUESTION:
                text = next((e.text for e in view.history if isinstance(e, ev.FollowUpReceived)
                             and e.follow_up_id == event.follow_up_id), None)
                answered = any(isinstance(e, ev.QuestionAnswered) and e.follow_up_id == event.follow_up_id
                               for e in view.history)
                if text is not None and not answered:
                    return await self.answer(view, runner, event.follow_up_id, text)
        return []

    async def answer(self, view: UnitView, runner: UnitRunner, follow_up_id: str, question: str) -> list:
        result = await self.act(runner, view, "answer_question", purpose="answer question", question=question,
                                history=project_summary(view.history),
                                attached=follow_up_files(view.history, follow_up_id))
        return [ev.QuestionAnswered(**self.base(view, None), follow_up_id=follow_up_id,
                                    answer=result.text.strip() or "(no answer)")]


def follow_up_files(history, follow_up_id: str) -> list:
    """The files the user sent with one follow-up (docs/attachments.md)."""
    asks = [e.seq for e in history if isinstance(e, ev.FollowUpReceived)]
    me = next((e.seq for e in history if isinstance(e, ev.FollowUpReceived) and e.follow_up_id == follow_up_id), 0)
    since = max((s for s in asks if s < me), default=0)
    return attachments.for_message(history, [follow_up_id], me, since)


class ChangeDriver(BaseDriver):
    """Routes a change request one level at a time (runs S5, S4 and S3 of the unit it reaches)."""

    role = Role.S3
    trigger_types = ("change_request_started", "change_routed")

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.ChangeRequestStarted):
            return state.project.root_unit_id
        if isinstance(event, ev.ChangeRouted):
            child = event.route.to_existing_child
            if child and child != event.route.at_unit_id:
                return child
        return None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.project.status != ProjectStatus.RUNNING:
            return []
        facts = collect(view.history)
        match event:
            case ev.ChangeRequestStarted(change_request_id=cid) if cid in facts.change_requests:
                text = facts.change_requests[cid]["text"]
                out: list = []
                if self._identity_change(view, cid):
                    identity = await self.decide(runner, view, "revise_identity", IdentityStatement, role=Role.S5,
                                                 purpose="revise identity", identity=render.identity(view.identity),
                                                 change_request=text)
                    out.append(ev.IdentityProposed(**self.base(view, view.unit.id), identity=identity))
                return out + await self.route(view, runner, cid, text)
            case ev.ChangeRouted(route=route) if route.to_existing_child == view.unit.id and view.children:
                return await self.route(view, runner, event.change_request_id, route.reason)
        return []

    def _identity_change(self, view: UnitView, cid: str) -> bool:
        queued = next((e for e in view.history if isinstance(e, ev.ChangeRequestQueued) and e.change_request_id == cid),
                      None)
        if queued is None:
            return False
        classified = [e for e in view.history if isinstance(e, ev.FollowUpClassified)
                      and e.follow_up_id == queued.follow_up_id]
        return bool(classified) and classified[-1].classification.identity_change

    async def route(self, view: UnitView, runner: UnitRunner, cid: str, change: str) -> list:
        me = view.unit.id
        tree = Tree.from_history(view.history)
        base = basefn(view.project.id, self.now)
        if view.unit.kind == UnitKind.LEAF or not view.children:
            # the unit does the work itself (a leaf root): route to itself so its leaf session wakes
            return [*working_events(tree, me, f"Change request {cid}", base),
                    ev.ChangeRouted(**base(None), change_request_id=cid,
                                    route=ChangeRoute(at_unit_id=me, to_existing_child=me, reason=change))]
        kids = {c.id for c in view.children}
        children = "\n".join(
            f"- {c.id}: {c.title}; goal: {view.child_contracts[c.id].goal if c.id in view.child_contracts else '?'}; "
            f"state: {tree.units[c.id].state.value if c.id in tree.units else '?'}; budget left: "
            f"{render.budget(unit_budget(view.history, c.id).available)}"
            + ("; needs extra_budget for any new part" if _needs_budget(tree, view.history, c.id) else "")
            for c in view.children)
        analysis = await self.decide(runner, view, "impact", S4Analysis, role=Role.S4, purpose="change impact",
                                     check=lambda a: [f"unknown units {[u for u in a.affected_unit_ids if u not in kids]}"]
                                     if any(u not in kids for u in a.affected_unit_ids) else [],
                                     change_request=change, identity=render.identity(view.identity), children=children)
        available = view.budget.available

        def check(plan: ChangePlan) -> list[str]:
            problems = []
            total = BudgetBundle.zero()
            for i, r in enumerate(plan.routes):
                if (r.to_existing_child is None) == (r.new_child is None):
                    problems.append(f"route {i + 1}: give exactly one of to_existing_child or new_child")
                if r.to_existing_child is not None and r.to_existing_child not in kids:
                    problems.append(f"route {i + 1}: {r.to_existing_child!r} is not an operational unit here")
                if r.new_child is not None:
                    total = total + r.new_child.budget
                    if r.extra_budget is not None:
                        problems.append(f"route {i + 1}: extra_budget is only for an existing child")
                if r.extra_budget is not None:
                    total = total + r.extra_budget
            if not total.fits_within(available):
                problems.append(f"the budgets asked for exceed what this unit can carve ({render.budget(available)})")
            return problems

        def advise(plan: ChangePlan) -> list[str]:
            others = [(c.id.removeprefix("u-"), c.title) for c in view.children]
            return [f"route {i + 1}: {p}" for i, r in enumerate(plan.routes) if r.new_child is not None
                    for p in [*joint_criteria(r.new_child.key or slug(r.new_child.title), r.new_child.title,
                                              r.new_child.acceptance, others),
                              *process_criteria(r.new_child.key or slug(r.new_child.title), r.new_child.acceptance)]]

        plan = await self.decide(runner, view, "route_change", ChangePlan, purpose="route change", check=check,
                                 advise=advise,
                                 change_request=change, analysis=render.doc(analysis), children=children,
                                 available=render.budget(available), unit_id=me)
        plan = fund_accepted_children(plan, tree, view.history, available,
                                      {k: c.budget for k, c in view.child_contracts.items()})
        out: list = [ev.AnalysisRecorded(**base(me), analysis=analysis.model_copy(
            update={"affected_unit_ids": sorted(analysis.affected_unit_ids)}))]
        out += working_events(tree, me, f"Change request {cid}", base)
        for r in plan.routes:
            kid = (r.new_child.model_copy(update={"acceptance": titled(r.new_child.acceptance)})
                   if r.new_child is not None else None)
            route = ChangeRoute(at_unit_id=me, to_existing_child=r.to_existing_child, new_child=kid,
                                reason=r.reason)
            if r.to_existing_child:
                out += working_events(tree, r.to_existing_child, f"Change request {cid}", base)
                if r.extra_budget is not None:
                    current = unit_budget(view.history, r.to_existing_child)
                    out.append(ev.BudgetAllocated(**base(r.to_existing_child), from_unit_id=me, amount=r.extra_budget,
                                                  reserve=current.reserve))
            out.append(ev.ChangeRouted(**base(None), change_request_id=cid, route=route))
        return out


def _usable(b: BudgetBundle | None) -> bool:
    return b is not None and b.cost_usd > 1e-9 and b.turns > 0 and b.seconds > 0


def _needs_budget(tree: Tree, history, uid: str) -> bool:
    """An Accepted or Final unit returned its leftover to its parent; any unit with nothing left can't work."""
    rec = tree.units.get(uid)
    if rec is not None and rec.state in (UnitState.ACCEPTED, UnitState.FINAL):
        return True
    return not _usable(unit_budget(history, uid).available)


def _smaller(a: BudgetBundle, b: BudgetBundle) -> BudgetBundle:
    return BudgetBundle(cost_usd=min(a.cost_usd, b.cost_usd), turns=min(a.turns, b.turns),
                        seconds=min(a.seconds, b.seconds))


def fund_accepted_children(plan: ChangePlan, tree: Tree, history, available: BudgetBundle,
                           contract_budgets: dict[str, BudgetBundle]) -> ChangePlan:
    """Enforced in code, not only in the prompt: a route to an existing child that has no budget left
    (Accepted/Final, its leftover returned) must carry extra_budget. When S3 left it out (or empty),
    the child gets an equal share of what remains after the budgets S3 did ask for, capped at its
    original contract budget."""
    needy = [i for i, r in enumerate(plan.routes)
             if r.to_existing_child and not _usable(r.extra_budget) and _needs_budget(tree, history, r.to_existing_child)]
    if not needy:
        return plan
    asked = BudgetBundle.zero()
    for i, r in enumerate(plan.routes):
        if r.new_child is not None:
            asked = asked + r.new_child.budget
        if i not in needy and r.extra_budget is not None:
            asked = asked + r.extra_budget
    share = (available - asked).scaled(1 / len(needy))
    routes = list(plan.routes)
    for i in needy:
        r = routes[i]
        cap = contract_budgets.get(r.to_existing_child)
        routes[i] = r.model_copy(update={"extra_budget": _smaller(share, cap) if cap is not None else share})
    return plan.model_copy(update={"routes": routes})


def since_last_change(history, upto: int) -> str:
    """A fact from the log, not a guess (real p-d444fced: S4 blamed an assembly deadline when the change request had
    never started an agent call): what ran after the last change request started."""
    start = next((e for e in reversed(history) if isinstance(e, ev.ChangeRequestStarted) and e.seq < upto), None)
    if start is None:
        return ""
    calls = [e for e in history if isinstance(e, ev.AgentCallStarted) and start.seq < e.seq < upto]
    if not calls:
        return (f"\n\nAfter change request {start.change_request_id} started (event {start.seq}), no agent call ran "
                "before the project stopped.")
    last = calls[-1]
    return (f"\n\nAfter change request {start.change_request_id} started (event {start.seq}), {len(calls)} agent "
            f"call(s) ran; the last was {last.role} \"{last.purpose}\" on {last.unit_id} (event {last.seq}).")


class FailureDriver(BaseDriver):
    role = Role.S4
    trigger_types = ("project_status_changed",)
    target_unit = staticmethod(_root)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if not (isinstance(event, ev.ProjectStatusChanged) and event.status == ProjectStatus.FAILED):
            return []
        if any(isinstance(e, ev.FailureAnalysed) and e.seq > event.seq for e in view.history):
            return []
        tree = Tree.from_history(view.history)
        ids = set(tree.units)
        done = sorted(u.id for u in tree.units.values()
                      if u.state in (UnitState.DELIVERED, UnitState.ACCEPTED, UnitState.FINAL))

        def check(a: FailureAnalysis) -> list[str]:
            unknown = [u for u in [*a.failed_unit_ids, *a.completed_unit_ids] if u not in ids]
            problems = [f"unknown unit ids {unknown}"] if unknown else []
            if not a.suggestions:
                problems.append("suggest at least one fix")
            return problems

        def advise(a: FailureAnalysis) -> list[str]:
            n = len(a.cause.split())
            return ([f"cause has {n} words: make it one short sentence (about 20 words) and move the rest to details"]
                    if n > 30 else [])

        facts = (project_summary(view.history) + (f"\n\nWhy the project stopped: {event.reason}" if event.reason else "")
                 + since_last_change(view.history, event.seq))
        facts += "\n\nUnits whose work passed an audit: " + (", ".join(done) or "none")
        analysis = await self.decide(runner, view, "failure", FailureAnalysis, purpose="failure analysis",
                                     check=check, advise=advise, failure_facts=facts)
        completed = sorted(set(analysis.completed_unit_ids) | set(done))
        analysis = analysis.model_copy(update={"completed_unit_ids": completed,
                                               "failed_unit_ids": [u for u in analysis.failed_unit_ids
                                                                   if u not in completed]})
        out: list = [ev.FailureAnalysed(**self.base(view, None), analysis=analysis)]
        path = write_run_report(Path(view.project.workspace), [*view.history, *out])
        out.append(ev.RunReportWritten(**self.base(view, None), path=path))
        return out
