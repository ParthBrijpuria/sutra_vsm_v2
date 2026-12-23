"""Follow-ups (Q57-Q64) and failure analysis (Q63).

- FollowUpReceived: root S5 classifies it (question or change request). A question is answered
  straight away from the project's state and history, at any time (Q62). The engine queues change requests. While
  the project runs it starts them at once, one after the other; once it is Ready, when the user approves.
  A user override to "question" is answered too.
- ChangeRequestStarted: if the change alters the identity, root S5 revises it; then the change is
  routed one level at a time (Q64): S4 analyses the impact on this unit's operational units, S3
  gives each part to an existing child or proposes a new one. Only units on the path wake up: a
  leaf that receives a part makes the change; a viable unit routes it further. Every contract on the path is signed
  again with the change in it, so nobody is audited against the old wording. Whatever a unit is doing goes on: a
  leaf gets the change with its next turn (`LeafDriver`), and what it submitted before that isn't audited.
- ProjectStatusChanged(FAILED): root S4 explains what failed, where and why, what completed, and
  suggests fixes written as change requests; the run report is written too.
"""

from __future__ import annotations

from pathlib import Path

from sutra.core import allocation
from sutra.core import events as ev
from sutra.core.allocation import Need, may_replan
from sutra.core.changes import Changes
from sutra.core.documents import (
    AcceptanceCriterion,
    ChangeRoute,
    Contract,
    FailureAnalysis,
    FollowUpClassification,
    FollowUpKind,
    IdentityStatement,
    ProposedChild,
    ResourceEstimate,
    S4Analysis,
)
from sutra.core.domain import BudgetBundle, ProjectStatus, Role, UnitKind, UnitState
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import attachments, feasibility, render
from sutra.vsm.decisions import ChangePlan, RouteStep
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.history import Tree, unit_budget
from sutra.vsm.lifecycle import all_in, basefn, waits_for_stopped
from sutra.vsm.report import write_run_report
from sutra.vsm.requirements import settled_text, unknown_ids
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
    trigger_types = ("change_request_started", "change_routed", "child_identity_written")

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.ChangeRequestStarted):
            return state.project.root_unit_id
        if isinstance(event, ev.ChangeRouted):
            child = event.route.to_existing_child
            if child and child != event.route.at_unit_id:
                return child
        if isinstance(event, ev.ChildIdentityWritten) and state.running_change_requests():
            return event.written_by  # a unit that just split passes on what came in after it proposed the split
        return None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        """Passes on every change that reached this unit and isn't passed on yet, whatever woke it."""
        if view.project.status != ProjectStatus.RUNNING:
            return []
        facts, me, out = collect(view.history), view.unit.id, []
        for cid, reached in Changes(view.history).unrouted(me).items():
            change = "\n\n".join(dict.fromkeys(e.route.reason for e in reached if isinstance(e, ev.ChangeRouted)))
            asked = asked_by(view.history, me, reached)
            if not change:  # at the root, in the user's words
                change = facts.change_requests[cid]["text"]
                if self._identity_change(view, cid):
                    identity = await self.decide(runner, view, "revise_identity", IdentityStatement, role=Role.S5,
                                                 purpose="revise identity", identity=render.identity(view.identity),
                                                 change_request=change)
                    out.append(ev.IdentityProposed(**self.base(view, me), identity=identity))
                if view.contract is not None:
                    contract = changed_contract(view.history, view.contract, change)
                    asked = _new_in(contract, view.contract)
                    view = view.model_copy(update={"contract": contract})
                    out.append(ev.ContractSigned(**self.base(view, me), contract=contract))
            routed = await self.route(view, runner, cid, change, asked)
            view = view.model_copy(update={"child_contracts": view.child_contracts | {
                e.unit_id: e.contract for e in routed if isinstance(e, ev.ContractSigned)}})
            out += routed
        return out

    def _identity_change(self, view: UnitView, cid: str) -> bool:
        queued = next((e for e in view.history if isinstance(e, ev.ChangeRequestQueued) and e.change_request_id == cid),
                      None)
        if queued is None:
            return False
        classified = [e for e in view.history if isinstance(e, ev.FollowUpClassified)
                      and e.follow_up_id == queued.follow_up_id]
        return bool(classified) and classified[-1].classification.identity_change

    async def route(self, view: UnitView, runner: UnitRunner, cid: str, change: str, asked: list[str]) -> list:
        """`asked`: the criteria this change put in this unit's own contract. What S3 routes serves them unless it says
        otherwise."""
        me = view.unit.id
        tree = Tree.from_history(view.history)
        base = basefn(view.project.id, self.now)
        if view.unit.kind == UnitKind.LEAF or not view.children:
            # the unit does the work itself (a leaf root): route to itself so its leaf session wakes
            return [ev.ChangeRouted(**base(None), change_request_id=cid,
                                    route=ChangeRoute(at_unit_id=me, to_existing_child=me, reason=change))]
        own = view.contract.acceptance if view.contract is not None else []
        kids = {c.id for c in view.children}
        # the change would go to some of its units only, and nothing wakes the others that the stop interrupted
        closed = {c.id for c in view.children if tree.units[c.id].stopped and not all_in(tree, c.id)}
        lacks = {c.id: w for c in view.children if (w := waits_for_stopped(view.history, tree, c.id))}
        children = "\n".join(
            f"- {c.id}: {c.title}; goal: {view.child_contracts[c.id].goal if c.id in view.child_contracts else '?'}; "
            f"state: {tree.units[c.id].state.value}"
            + ("; the user stopped it with work still open below it: nothing can be sent to it" if c.id in closed else
               "; the user stopped it: a change sent to it starts it again" if tree.units[c.id].stopped else "")
            + (f"; it waits for what {', '.join(sorted(lacks[c.id]))} was to make" if c.id in lacks else "")
            + "".join(f"\n  - [{a.id}] {a.description}" for a in (
                view.child_contracts[c.id].acceptance if c.id in view.child_contracts else []))
            for c in view.children)
        analysis = await self.decide(runner, view, "impact", S4Analysis, role=Role.S4, purpose="change impact",
                                     check=lambda a: [f"unknown units {[u for u in a.affected_unit_ids if u not in kids]}"]
                                     if any(u not in kids for u in a.affected_unit_ids) else [],
                                     change_request=change, identity=render.identity(view.identity), children=children)

        def check(plan: ChangePlan) -> list[str]:
            problems, sent_to = [], {r.to_existing_child for r in plan.routes}
            for i, r in enumerate(plan.routes):
                if (r.to_existing_child is None) == (r.new_child is None):
                    problems.append(f"route {i + 1}: give exactly one of to_existing_child or new_child")
                if r.to_existing_child is not None and r.to_existing_child not in kids:
                    problems.append(f"route {i + 1}: {r.to_existing_child!r} is not an operational unit here")
                if r.to_existing_child in closed:
                    problems.append(f"route {i + 1}: the user stopped {r.to_existing_child!r} with work still open below "
                                    "it: give this part to another unit or a new one")
                if without := lacks.get(r.to_existing_child, set()) - sent_to:
                    problems.append(f"route {i + 1}: {r.to_existing_child!r} waits for what {', '.join(sorted(without))} was "
                                    "to make, and the user stopped that: send a change there too, or give this part to "
                                    "another unit or a new one")
            return problems

        def advise(plan: ChangePlan) -> list[str]:  # it estimates: nothing here may tell it the budget
            others = [(c.id.removeprefix("u-"), c.title) for c in view.children]
            parts = {str(i): r.new_child or ProposedChild(title="", goal=r.reason, acceptance=[], estimate=r.estimate)
                     for i, r in enumerate(plan.routes) if r.new_child or r.estimate}
            too_big = feasibility.replan(allocation.plan(
                view.history, me, view.budget.remaining, parts, fallback=view.settings.reserve_fraction, running=[
                    c.id for c in view.children if c.state == UnitState.WORKING]), view.budget.remaining) if parts and may_replan(
                        view.history, view.settings.replan_share) else []
            serves = [s for r in plan.routes for a in [*r.acceptance, *(r.new_child.acceptance if r.new_child else [])]
                      for s in a.serves]
            return too_big + unknown_ids(own, serves) + [f"route {i + 1}: estimate: {p}" for i, r in enumerate(plan.routes) if r.estimate
                              for p in r.estimate.problems()] + [
                f"route {i + 1}: {p}" for i, r in enumerate(plan.routes) if r.new_child is not None
                    for p in [*(f"estimate: {e}" for e in r.new_child.estimate_problems()),
                              *joint_criteria(r.new_child.key or slug(r.new_child.title), r.new_child.title,
                                              r.new_child.acceptance, others),
                              *process_criteria(r.new_child.key or slug(r.new_child.title), r.new_child.acceptance)]]

        plan = await self.decide(runner, view, "route_change", ChangePlan, purpose="route change", check=check,
                                 advise=advise,
                                 change_request=change, analysis=render.doc(analysis), children=children, unit_id=me,
                                 contract=render.contract(view.contract) + settled_text(view.history, me))
        extra = part_budgets(plan, tree, view.history, view.budget.available,
                             {k: c.budget for k, c in view.child_contracts.items()})
        out: list = [ev.AnalysisRecorded(**base(me), analysis=analysis.model_copy(
            update={"affected_unit_ids": sorted(analysis.affected_unit_ids)}))]
        contracts = dict(view.child_contracts)
        for i, r in enumerate(plan.routes):
            kid = (r.new_child.usable().model_copy(update={"acceptance": [
                a if a.serves else a.model_copy(update={"serves": asked}) for a in titled(r.new_child.acceptance)]})
                   if r.new_child is not None else None)
            route = ChangeRoute(at_unit_id=me, to_existing_child=r.to_existing_child, new_child=kid,
                                reason=r.reason)
            if r.to_existing_child:
                if r.to_existing_child in contracts:
                    contracts[r.to_existing_child] = changed_contract(view.history, contracts[r.to_existing_child],
                                                                      r.reason, r.acceptance, asked)
                    out.append(ev.ContractSigned(**base(r.to_existing_child), contract=contracts[r.to_existing_child]))
                job = allocation.job_estimate(view.history, r.to_existing_child)
                if job is not None and (part := _estimate(r)) is not None:  # its whole job now has this part in it
                    out.append(ev.EstimateRecorded(
                        **base(r.to_existing_child), by_unit_id=me, by_role=Role.S3, reason=r.reason,
                        revises=ev.last_estimate(view.history, r.to_existing_child), estimate=job.model_copy(update={
                            k: getattr(job, k) + getattr(part, k) for k in ("minimum", "expected", "high")})))
                if i in extra:
                    current = unit_budget(view.history, r.to_existing_child)
                    out.append(ev.BudgetAllocated(**base(r.to_existing_child), from_unit_id=me, amount=extra[i],
                                                  reserve=current.reserve))
            out.append(ev.ChangeRouted(**base(None), change_request_id=cid, route=route))
        return out


def _new_in(contract: Contract, before: Contract) -> list[str]:
    return [c.id for c in contract.acceptance if c not in before.acceptance]


def asked_by(history, unit_id: str, reached) -> list[str]:
    """The criteria that the changes in `reached` added to this unit's contract or rewrote (each is signed just before
    its route)."""
    signed = [e for e in history if isinstance(e, ev.ContractSigned) and e.contract.unit_id == unit_id]
    out: list[str] = []
    for r in reached:
        before = [e.contract for e in signed if e.seq < r.seq]
        out += _new_in(before[-1], before[-2]) if len(before) > 1 else []
    return list(dict.fromkeys(out))


def changed_contract(history, contract: Contract, change: str, criteria: list[AcceptanceCriterion] = (),
                     asked: list[str] = ()) -> Contract:
    """The contract with a change in it: S3's new or rewritten criteria, or one that asks for the change as it was
    worded. It is what the unit works to and is audited by from now on. A rewritten criterion keeps what it served."""
    old = {c.id: c.serves for c in contract.acceptance}
    if not criteria:
        n = 1 + sum(i.startswith("change-") for i in old)
        criteria = [AcceptanceCriterion(id=f"change-{n}", title=f"The change is made: {render.first_sentence(change, 12)}",
                                        description=f"This change is made: {change}")]
    new = {c.id: c.model_copy(update={"serves": list(dict.fromkeys([*old.get(c.id, []), *(c.serves or asked)]))})
           for c in titled(criteria)}
    rev = sum(isinstance(e, ev.ContractSigned) and e.contract.unit_id == contract.unit_id for e in history)
    note = "Changed while it was in force. Where the change contradicts something older in this contract, the change wins."
    return contract.model_copy(update={
        "id": f"{contract.id.split('~')[0]}~r{rev}",
        "acceptance": [new.get(c.id, c) for c in contract.acceptance] + [c for i, c in new.items() if i not in old],
        "notes": contract.notes if note in contract.notes else f"{contract.notes}\n{note}".strip()})


def _usable(b: BudgetBundle | None) -> bool:
    return b is not None and b.cost_usd > 1e-9 and b.turns > 0  # a unit's own seconds never stop it


def _needs_budget(tree: Tree, history, uid: str) -> bool:
    """An Accepted or Final unit returned its leftover to its parent; any unit with nothing left can't work."""
    rec = tree.units.get(uid)
    if rec is not None and rec.state in (UnitState.ACCEPTED, UnitState.FINAL):
        return True
    return not _usable(unit_budget(history, uid).available)


def part_budgets(plan: ChangePlan, tree: Tree, history, available: BudgetBundle,
                 contract_budgets: dict[str, BudgetBundle]) -> dict[int, BudgetBundle]:
    """What each route to an existing unit adds to its budget: what its part is expected to take, or less when this unit
    can't give all parts that much (`allocate`; the new units' parts count too). A unit whose leftover went back can't
    work without: with no estimate it gets an even share, at most what its contract had."""
    needs = {i: est and Need(est.minimum, est.expected, est.high) for i, r in enumerate(plan.routes)
             if (est := _estimate(r)) or r.new_child or _needs_budget(tree, history, r.to_existing_child)}
    out = {}
    for i, grant in allocation.allocate(available.money(), None, needs, fallback=0).grants.items():
        r = plan.routes[i]
        if r.new_child is not None:
            continue  # the engine grants it when it makes the unit
        cap = contract_budgets.get(r.to_existing_child, available) if needs[i] is None else needs[i].expected
        out[i] = BudgetBundle(cost_usd=min(grant.cost_usd, cap.cost_usd), turns=min(grant.turns, cap.turns),
                              seconds=min(available.seconds, cap.seconds))  # time is shared, not divided
    return out


def _estimate(r: RouteStep) -> ResourceEstimate | None:
    est = r.new_child.estimate if r.new_child is not None else r.estimate
    return est if est is not None and not est.problems() else None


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
        if event.reason == ev.DELIVERED_UNFINISHED:
            return []  # the human ended it: nothing to explain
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
