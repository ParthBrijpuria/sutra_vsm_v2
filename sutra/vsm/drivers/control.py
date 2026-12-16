"""S3 (Control) after work comes back: integration (Q28), rework routed one level down (Q31, Q32)
and decisions on conflicts S2 escalated (Q37c).

- A child became Delivered and all children are Delivered or better: integrate their work, then
  submit the integrated deliverable to this unit's S3* (IntegrationCompleted + DeliverableSubmitted).
- This unit's audit failed: a leaf unit reworks itself (ReworkRouted to itself), unless the same
  criterion failed twice in a row, when its parent's S3 reviews the contract (`review.py`); a viable unit's S3
  picks the direct children that own the problem (S4 advises after two failures in a row) or fixes
  the integration itself.
- A rework arrived from the parent at a viable unit: route it one level further down the same way.
- S2 escalated a conflict: S3 rules, and the ruling is posted to the board.
"""

from __future__ import annotations

from pathlib import Path

from sutra.core import events as ev
from sutra.core.documents import BoardDecision, S4Analysis
from sutra.core.domain import ProjectStatus, Role, UnitKind, UnitState
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import render
from sutra.vsm.decisions import IntegrationReport, ReworkPlan, Ruling
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.audit import UNCHANGED
from sutra.vsm.drivers.hold import amend_or_hold
from sutra.vsm.drivers.review import REWORK_CONFLICT, repeated_criterion, request_review, rework_conflict
from sutra.vsm.drivers.s2 import RESOLUTION_TAG
from sutra.vsm.history import Tree
from sutra.vsm.lifecycle import basefn, ready_to_integrate, rework_events
from sutra.vsm.manifest import manifest_help, read_manifest

S4_ADVICE_AFTER = 2  # Q38: S4 wakes after two audit failures
ADVICE = "audit failures advice"


def earlier_advice(history, me: str) -> str | None:
    """S4's advice given since the unit's last fresh audit (one not reused unchanged), if any: the same failures get
    the same advice, so S4 isn't asked again (real s3 run 2: three S4 calls, 18 turns, on one unchanged failure)."""
    fresh = max((e.seq for e in history if isinstance(e, ev.AuditCompleted) and e.result.unit_id == me
                 and not e.result.passed and not e.result.summary.startswith(UNCHANGED)), default=None)
    if fresh is None:
        return None
    asked = next((e.seq for e in reversed(history) if isinstance(e, ev.AgentCallStarted) and e.unit_id == me
                  and e.seq > fresh and e.purpose == ADVICE), None)
    if asked is None:
        return None
    return next((e.analysis.notes or "(no notes)" for e in history if isinstance(e, ev.AnalysisRecorded)
                 and e.unit_id == me and e.seq > asked), None)


def _parent(event, state) -> str | None:
    unit = state.units.get(event.unit_id) if event.unit_id else None
    return unit.parent_id if unit else None


def _keep_parent_request(history, me: str) -> str:
    """For a unit reworking its own audit failure: the parent's rework it is still answering, so the fix doesn't
    undo it (real s4 rerun s34d: the menu leaf removed the link the root had asked for)."""
    passed = max((e.seq for e in history if isinstance(e, ev.AuditCompleted) and e.result.unit_id == me
                  and e.result.passed), default=0)
    asked = next((e for e in reversed(history) if isinstance(e, ev.ReworkRouted) and e.to_unit_id == me
                  and e.from_unit_id != me and e.seq > passed), None)
    if asked is None:
        return ""
    return ("\n\nYou are still answering your parent's rework; keep what it asked for while fixing this: "
            f"{asked.reason}")


def _failure_text(result) -> str:
    failed = [f"- [{r.criterion_id}] {r.evidence}" for r in result.results if not r.passed]
    return result.summary + ("\n" + "\n".join(failed) if failed else "")


class IntegrationDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("unit_state_changed",)

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.UnitStateChanged) and event.state == UnitState.DELIVERED:
            return _parent(event, state)
        return None

    async def handle(self, event, view: UnitView, runner: UnitRunner, notes: str = "") -> list:
        if view.project.status != ProjectStatus.RUNNING or view.unit.kind != UnitKind.VIABLE:
            return []
        tree = Tree.from_history(view.history)
        if not notes and not ready_to_integrate(tree, view.unit.id):
            return []
        return await integrate(self, view, runner, notes)


async def integrate(driver: BaseDriver, view: UnitView, runner: UnitRunner, notes: str = "") -> list:
    deliveries = "\n".join(
        f"- {c.title} [{c.id}] (goal: {view.child_contracts[c.id].goal if c.id in view.child_contracts else '?'}): "
        + (f"{view.child_deliveries[c.id].summary} ({', '.join(view.child_deliveries[c.id].paths)})"
           if c.id in view.child_deliveries else "(nothing submitted)")
        for c in view.children)
    workspace = Path(view.project.workspace)

    def advise(r: IntegrationReport) -> list[str]:
        """Nothing assembled (real s4 rerun s34d: the root's integrate held back output/ and the manifest three times
        "because r2 is blocked", so every root audit failed on the missing manifest instead of on r2)."""
        if view.parent_id is not None or not (workspace / view.unit.path).is_dir():
            return []
        missing = read_manifest(workspace, view.unit.path)[1]
        if not missing:
            return []
        return [f"deliverable manifest: {p}" for p in missing] + [
            "assemble output/ and write the manifest from what the operational units delivered, even with a criterion "
            "still unmet (say which in your summary): the audit judges the criteria and routes the rework"]

    report = await driver.decide(runner, view, "integrate", IntegrationReport, role=Role.S3, purpose="integrate",
                                 advise=advise,
                                 contract=render.contract(view.contract), deliveries=deliveries or "(none)",
                                 unit_path=view.unit.path,
                                 notes=(notes or "") + ("\n\n" + manifest_help(Path(view.project.workspace) / view.unit.path)
                                                       if view.parent_id is None else ""))
    base = driver.base(view, view.unit.id)
    return [ev.IntegrationCompleted(**base, summary=report.summary),
            ev.DeliverableSubmitted(**driver.base(view, view.unit.id), summary=report.summary, paths=report.paths)]


class ReworkDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("audit_completed", "rework_routed")

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.AuditCompleted):
            return None if event.result.passed else event.result.unit_id
        if isinstance(event, ev.ReworkRouted) and event.from_unit_id != event.to_unit_id:
            return event.to_unit_id
        return None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.project.status != ProjectStatus.RUNNING:
            return []
        me = view.unit.id
        tree = Tree.from_history(view.history)
        base = basefn(view.project.id, self.now)
        match event:
            case ev.AuditCompleted(result=result) if not result.passed and result.unit_id == me:
                text = _failure_text(result)
                conflict = (rework_conflict(view.history, event)
                            if view.parent_id is not None and not result.summary.startswith(UNCHANGED) else None)
                if conflict is not None:  # its own criterion fails its parent's request: the parent decides, now
                    cid, asked = conflict
                    return request_review(self, view, f"{REWORK_CONFLICT}: its audit failed [{cid}] because of the "
                                                      f"change your rework asked for (event {asked.seq}: "
                                                      f"{asked.reason}). The criterion predates that request; the "
                                                      f"unit's last submission has the change. Latest audit: {text}",
                                          "repeated_failure", criterion_id=cid)
                if result.summary.startswith(UNCHANGED):  # failed again on identical work: never loop
                    if view.parent_id is None:  # no parent to renegotiate with: amend (human-approved) or hold
                        return await amend_or_hold(self, view, runner, result)
                    if view.children:
                        stuck = next((r.criterion_id for r in result.results if not r.passed), "")
                        return request_review(self, view, f"Its integrated deliverable failed again on identical "
                                                          f"work. Latest audit: {text}", "repeated_failure",
                                              criterion_id=stuck)
                if not view.children:
                    stuck = repeated_criterion(view.history, me) if view.parent_id is not None else None
                    if stuck is not None:  # the same criterion failed twice: its parent reviews the contract
                        return request_review(self, view, f"Its audit failed criterion [{stuck}] twice in a row. "
                                                          f"Latest audit: {text}", "repeated_failure",
                                              criterion_id=stuck)
                    head = result.headline or "Fix the failed criteria"
                    return rework_events(tree, me, me, f"{head}\n\n{text}" + _keep_parent_request(view.history, me),
                                         base)
                return await self.route(view, runner, tree, text, hint=result.rework_for)
            case ev.ReworkRouted() if event.to_unit_id == me and event.from_unit_id != me and view.children:
                return await self.route(view, runner, tree, event.reason, hint=[])
        return []

    async def route(self, view: UnitView, runner: UnitRunner, tree: Tree, problem: str, hint: list[str]) -> list:
        me = view.unit.id
        base = basefn(view.project.id, self.now)
        out: list = []
        advice = "(none)"
        reused = earlier_advice(view.history, me) if view.audit_failures_in_row >= S4_ADVICE_AFTER else None
        if reused is not None:
            advice = reused
        elif view.audit_failures_in_row >= S4_ADVICE_AFTER:
            recent = [e.result for e in view.history if isinstance(e, ev.AuditCompleted) and e.result.unit_id == me]
            analysis = await self.decide(
                # self-contained (the recent audits are in the prompt): a one-off session, not the growing S4 one
                runner, view, "audit_failures", S4Analysis, role=Role.S4, purpose=ADVICE, ephemeral=True,
                failures=view.audit_failures_in_row, contract=render.contract(view.contract),
                audits="\n".join(f"- {r.summary}" for r in recent[-5:]) or "(none)")
            analysis = analysis.model_copy(update={"affected_unit_ids": []})
            out.append(ev.AnalysisRecorded(**base(me), analysis=analysis))
            advice = analysis.notes or "(no notes)"
        kids = {c.id for c in view.children}
        children = "\n".join(
            f"- {c.id}: {c.title}; goal: {view.child_contracts[c.id].goal if c.id in view.child_contracts else '?'}; "
            f"delivered: {view.child_deliveries[c.id].summary if c.id in view.child_deliveries else '(nothing)'}"
            for c in view.children)
        hint_text = f"\nS3* suggests these operational units own the problem: {', '.join(hint)}" if hint else ""

        def check(p: ReworkPlan) -> list[str]:
            problems = [f"unknown operational unit {a.unit_id!r}" for a in p.assignments if a.unit_id not in kids]
            if not p.assignments and not p.fix_here:
                problems.append("assign the rework to at least one operational unit, or fix it here")
            return problems

        # self-contained (audit, children, advice are in the prompt): a one-off session, not the growing S3 one
        plan = await self.decide(runner, view, "route_rework", ReworkPlan, purpose="route rework", check=check,
                                 ephemeral=True, audit=problem + hint_text, children=children, advice=advice)
        for a in plan.assignments:  # one short line first (decision 12), then the instruction
            reason = f"{a.title.strip()}\n\n{a.reason}" if a.title.strip() else a.reason
            out += rework_events(tree, me, a.unit_id, reason, base)
        if not plan.assignments and plan.fix_here:
            out += await integrate(self, view, runner, notes="Fix this problem found by the audit:\n"
                                   + (plan.fix_here_reason or problem))
        return out


class ConflictDecisionDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("conflict_resolved",)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if not (isinstance(event, ev.ConflictResolved) and event.escalated_to_s3 and event.unit_id == view.unit.id):
            return []
        raised = next((e for e in view.history if isinstance(e, ev.ConflictRaised)
                       and e.conflict.id == event.conflict_id), None)
        if raised is None:
            return []
        cf = raised.conflict
        contracts = "\n\n".join(f"{u}:\n{render.contract(view.child_contracts.get(u))}" for u in cf.unit_ids)
        decisions = {d.id for d in view.own_board}
        ruling = await self.decide(
            runner, view, "decide_conflict", Ruling, purpose="decide conflict",
            check=lambda r: [f"unknown decision ids {[d for d in r.replaces_decision_ids if d not in decisions]}"]
            if any(d not in decisions for d in r.replaces_decision_ids) else [],
            conflict=cf.description, proposed_fix=event.resolution or cf.proposed_fix or "(none)",
            contracts=contracts or "(none)")
        me = view.unit.id
        return [
            ev.ConflictResolved(**self.base(view, me), conflict_id=cf.id, resolution=ruling.decision,
                                escalated_to_s3=False, replaces=list(ruling.replaces_decision_ids)),
            ev.BoardDecisionPosted(**self.base(view, me), board_of=me, decision=BoardDecision(
                id=f"{cf.id}-s3", text=ruling.decision, tag=RESOLUTION_TAG, posted_by=me)),
        ]
