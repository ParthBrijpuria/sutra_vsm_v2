"""S3 (Control) after work comes back: integration (Q28), rework routed one level down (Q31, Q32)
and decisions on conflicts S2 escalated (Q37c).

- A child became Delivered, or the user stopped one, and no other child is still at work: integrate their work, then
  submit the integrated deliverable to this unit's S3* (IntegrationCompleted + DeliverableSubmitted).
- This unit's audit failed: a leaf unit reworks itself (ReworkRouted to itself), unless the same
  criterion failed twice in a row, when its parent's S3 reviews the contract (`review.py`); a viable unit's S3
  picks the direct children that own the problem (S4 advises after two failures in a row) or fixes
  the integration itself.
- What this unit's audit couldn't check, when nothing else failed, isn't reworked: the parent's S3 reviews the contract,
  and without a parent (or after its reviews) the user decides (`hold.ask_unchecked`).
- A rework arrived from the parent at a viable unit: route it one level further down the same way.
- What fails only because the user stopped the unit that did it goes back to the user (`hold.ask_without`).
- S2 escalated a conflict: S3 rules, and the ruling is posted to the board. A ruling, S2's or S3's, is also told to the
  units that have already worked: a unit that is done would never look at the board again.
"""

from __future__ import annotations

import re
from pathlib import Path

from sutra.core import events as ev
from sutra.core.documents import BoardDecision, CopyStep, S4Analysis
from sutra.core.domain import ProjectStatus, Role, UnitKind, UnitState
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import render
from sutra.vsm.assemble import Assembled, assemble, plain_manifest, top_level, write_manifest
from sutra.vsm.decisions import IntegrationReport, ReworkPlan, Ruling
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.audit import CODE_FAILED, is_repeat, unverified
from sutra.vsm.drivers.hold import amend_or_hold, ask_unchecked, ask_without, is_question
from sutra.vsm.drivers.review import (
    MAX_REVIEWS, REWORK_CONFLICT, repeated_criterion, request_review, reviews_of, rework_conflict,
)
from sutra.vsm.drivers.s2 import RESOLUTION_TAG
from sutra.vsm.history import Tree
from sutra.vsm.lifecycle import DONE_STATES, basefn, missing, ready_to_integrate, rework_events
from sutra.vsm.manifest import MANIFEST_PATH, OUTPUT_DIR, digest, files_in, manifest_help, read_manifest
from sutra.vsm.requirements import joining, trace

S4_ADVICE_AFTER = 2  # Q38: S4 wakes after two audit failures
ADVICE = "audit failures advice"


def earlier_advice(history, me: str) -> str | None:
    """S4's advice given since the unit's last fresh audit (one not reused unchanged), if any: the same failures get
    the same advice, so S4 isn't asked again (real s3 run 2: three S4 calls, 18 turns, on one unchanged failure)."""
    fresh = max((e.seq for e in history if isinstance(e, ev.AuditCompleted) and e.result.unit_id == me
                 and not e.result.passed and not is_repeat(e)), default=None)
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
    failed = [f"- [{r.criterion_id}] " + ("(couldn't be checked; not a fault to fix) " if r.status == "unverified" else "")
              + r.evidence for r in sorted(result.results, key=lambda r: r.status == "unverified") if not r.passed]
    return result.summary + ("\n" + "\n".join(failed) if failed else "") + (
        "\nThe fault is in what was planned or agreed, not in how it was followed. Whoever decided it must correct it: "
        + result.plan_fault if result.plan_fault else "")


class IntegrationDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("unit_state_changed", "project_cancelled")

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.ProjectCancelled) or (
                isinstance(event, ev.UnitStateChanged) and event.state == UnitState.DELIVERED):
            return _parent(event, state)
        return None

    async def handle(self, event, view: UnitView, runner: UnitRunner, notes: str = "") -> list:
        if view.project.status != ProjectStatus.RUNNING or view.unit.kind != UnitKind.VIABLE:
            return []
        tree = Tree.from_history(view.history)
        if not notes and not ready_to_integrate(tree, view.unit.id):
            return []
        return await integrate(self, view, runner, notes)


def asked_questions(history, me: str) -> list[ev.ApprovalRequested]:
    """The questions this unit asked the human (request_approval) since it last submitted or got a new unit below."""
    since = max((e.seq for e in history if (isinstance(e, ev.DeliverableSubmitted) and e.unit_id == me)
                 or (isinstance(e, ev.UnitCreated) and e.parent_id == me)), default=0)
    return [e for e in history if isinstance(e, ev.ApprovalRequested) and e.unit_id == me and e.seq > since
            and is_question(e)]


def _answers(history, asked) -> dict[str, ev.ApprovalResolved]:
    ids = {q.approval_id for q in asked}
    return {e.approval_id: e for e in history if isinstance(e, ev.ApprovalResolved) and e.approval_id in ids}


def _copied_text(done: Assembled, steps: list[CopyStep]) -> str:
    if done.problems:
        return ("Sutra copied nothing yet, because:\n" + "\n".join(f"- {p}" for p in done.problems)
                + "\nAnswer `copies` with the whole list of what goes where." if not done.sources else
                "Sutra copied the units' files, with these open points:\n" + "\n".join(f"- {p}" for p in done.problems))
    names = sorted(done.sources)
    shown = "\n".join(f"- {done.sources[t]} -> {t}" for t in names[:60])
    more = f"\n- and {len(names) - 60} more" if len(names) > 60 else ""
    return (f"Sutra already copied {len(names)} files, byte for byte ("
            + "; ".join(f"{s.source} -> {s.to}" for s in steps) + f"):\n{shown}{more}")


def _first_line(text: str) -> str:
    return render.first_sentence(text, 30) if text.strip() else ""


class Assembly:
    """One integration's files: what Sutra copies by code, and whether anything is left for S3 to write."""

    def __init__(self, view: UnitView) -> None:
        self.view = view
        self.root = view.parent_id is None
        self.workspace = Path(view.project.workspace)
        self.folder = self.workspace / view.unit.path
        me = view.unit.id
        self.last = next((e for e in reversed(view.history) if isinstance(e, ev.IntegrationCompleted)
                          and e.unit_id == me), None)
        self.folders = {c.id: c.path.removeprefix(view.unit.path.rstrip("/") + "/") for c in view.children}
        steps = list(self.last.copies) if self.last else []  # S3's own layout, if it made one, stays in force
        steps += [CopyStep(source=f"{f}/output/") for f in self.folders.values()
                  if not any(s.source.strip("./").startswith(f + "/") for s in steps)]
        self.before = dict(self.last.copied) if self.last else {}
        self.copy(steps)

    def copy(self, steps: list[CopyStep]) -> list[str]:
        """Carry out a copy list (again); returns what went wrong. The same list twice changes nothing."""
        self.steps = steps
        self.done = assemble(self.folder, self.view.unit.path, steps, self.before, root=self.root)
        self.before = self.done.copied
        return self.done.problems

    def _outside(self) -> list[str]:
        """Delivered files that aren't in a unit's output/, so the side-by-side layout misses them."""
        return [f"{c.title} also delivered {p}" for c in self.view.children
                for p in (self.view.child_deliveries[c.id].paths if c.id in self.view.child_deliveries else [])
                if not any(x in (p.replace("\\", "/") + "/") for x in ("output/", "_interfaces/"))]

    def left_to_write(self) -> str:
        """Why S3 is needed, or "" when the units' files simply lie next to each other and nothing is missing."""
        if self.done.problems:
            return "the files clash"
        if not self.last and (outside := self._outside()):
            return "; ".join(outside)
        if not self.last and any(isinstance(e, ev.InterfaceRegistered) and e.unit_id == self.view.unit.id
                                 for e in self.view.history):
            return "the parts are built to work together"
        named = {m.group(0).rstrip(".") for c in (self.view.contract.acceptance if self.view.contract else [])
                 for m in _NAMED_OUTPUT.finditer(f"{c.description} {c.check}")}
        missing = sorted(n for n in named if n != MANIFEST_PATH and not (self.folder / n).exists())
        if missing:
            return f"the contract names files nobody delivered: {', '.join(missing)}"
        written = [p for p in files_in(self.folder / OUTPUT_DIR)
                   if p.relative_to(self.folder).as_posix() not in self.done.copied]
        if self.last and written and self.last.copied.keys() != self.done.copied.keys():
            return "the units now deliver other files than the ones this level's own files were written for"
        return self._manifest() if self.root else ""

    def _manifest(self) -> str:
        path = self.folder / MANIFEST_PATH
        if not path.is_file() or digest(path) == self.before.get(MANIFEST_PATH):  # missing, or Sutra's own
            v = self.view
            parts = [(c.title, _first_line(v.child_deliveries[c.id].summary) if c.id in v.child_deliveries else "",
                      sorted(t for t, s in self.done.sources.items() if s.startswith(self.folders[c.id] + "/")))
                     for c in v.children]
            made = plain_manifest(v.contract.goal if v.contract else v.project.goal, parts)
            if made is None:
                return "the manifest must say how to run the result"
            write_manifest(self.folder, made, self.done.copied)
        return "; ".join(read_manifest(self.workspace, self.view.unit.path)[1])


# A file a criterion asks for by name, e.g. "output/index.html" (not units/root/output/..., not output/ alone)
_NAMED_OUTPUT = re.compile(r"(?<![\w/.*-])output/(?:[\w.-]+/)*[\w-]+\.[A-Za-z0-9]+")


async def integrate(driver: BaseDriver, view: UnitView, runner: UnitRunner, notes: str = "") -> list:
    """Join the operational units' work. Sutra copies their files; S3 is asked only when something is left to decide
    or write. Submits nothing while a question S3 asked the human is open: the answer wakes `HoldDriver`."""
    me = view.unit.id
    questions = asked_questions(view.history, me)
    answers = _answers(view.history, questions)
    if len(answers) < len(questions):
        return []
    work = Assembly(view)
    routed = next((e for e in reversed(view.history) if isinstance(e, ev.ReworkRouted) and e.from_unit_id == me
                   and e.fix_here and e.seq > (work.last.seq if work.last else 0)), None)
    gone = ", ".join(k.title for k in missing(Tree.from_history(view.history), me))
    said = [notes, f"The user stopped {gone}, so that work is missing; files it left are unfinished and unchecked. Put "
                   "together what the others delivered, don't make up what is missing, and say in your summary what it is."
                   if gone else "",
            f"Fix this at your level while you assemble:\n{routed.fix_here}" if routed else ""]
    for q in questions:
        a = answers[q.approval_id]
        said.append(f"You asked the human: {q.title}\nThe answer: {a.choice or ('yes' if a.approved else 'no')}"
                    + (f". {a.note}" if a.note.strip() else ""))
    notes = "\n\n".join(x for x in said if x)
    if not notes and not work.left_to_write():
        parts = "; ".join(f"{c.title}: {_first_line(view.child_deliveries[c.id].summary)}" for c in view.children
                          if c.id in view.child_deliveries)
        return _submitted(driver, view, work, f"The operational units' {len(work.done.sources)} files, put together by "
                                              f"Sutra byte for byte. {parts}", [])

    deliveries = "\n".join(
        f"- {c.title} [{c.id}], folder {work.folders[c.id]}/ (goal: "
        f"{view.child_contracts[c.id].goal if c.id in view.child_contracts else '?'}): "
        + (f"{view.child_deliveries[c.id].summary} ({', '.join(view.child_deliveries[c.id].paths)})"
           if c.id in view.child_deliveries else "(nothing submitted)")
        for c in view.children)

    def advise(r: IntegrationReport) -> list[str]:
        """Copy what S3 listed and say what is wrong, once. The manifest too, at the root (real s4 rerun s34d: the
        root's integrate held back output/ and the manifest three times "because r2 is blocked", so every root audit
        failed on the missing manifest instead of on r2)."""
        if not work.folder.is_dir():
            return []
        problems = work.copy(list(r.copies)) if r.copies else []
        missing = read_manifest(work.workspace, view.unit.path)[1] if work.root else []
        return [f"copies: {p}" for p in problems] + [f"deliverable manifest: {p}" for p in missing] + ([
            "assemble output/ and write the manifest from what the operational units delivered, even with a criterion "
            "still unmet (say which in your summary): the audit judges the criteria and routes the rework"]
            if missing else [])

    report = await driver.decide(runner, view, "integrate", IntegrationReport, role=Role.S3, purpose="integrate",
                                 advise=advise, whole=True,  # it writes one output folder: parts would disturb it
                                 contract=render.contract(view.contract) + joining(view.history, me),
                                 deliveries=deliveries or "(none)", copied=_copied_text(work.done, work.steps),
                                 unit_path=view.unit.path,
                                 notes=notes + ("\n\n" + manifest_help(work.folder) if work.root else ""))
    left = work.copy(list(report.copies)) if report.copies else []
    now = getattr(runner, "view", None)  # the turn may have asked the human something: look at the log as it is now
    if now is not None:
        history = now().history
        questions = asked_questions(history, me)
        if len(_answers(history, questions)) < len(questions):
            return []
    return _submitted(driver, view, work, report.summary + (f"\nNot copied: {'; '.join(left)}" if left else ""),
                      report.paths)


def _submitted(driver: BaseDriver, view: UnitView, work: Assembly, summary: str, paths: list[str]) -> list:
    base = driver.base(view, view.unit.id)
    clean = not work.done.problems or bool(work.done.sources)
    return [ev.IntegrationCompleted(**base, summary=summary, copies=work.steps if clean else [],
                                    copied=work.done.copied),
            ev.DeliverableSubmitted(**driver.base(view, view.unit.id), summary=summary,
                                    paths=paths or top_level(work.folder))]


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
                if unchecked := unverified(result):
                    if view.parent_id is None or reviews_of(view.history, me) >= MAX_REVIEWS:
                        return ask_unchecked(self, view, result, unchecked)
                    return request_review(self, view, f"Its auditor couldn't check [{', '.join(unchecked)}]; everything "
                                                      f"else passed, so rework can't help. Latest audit: {text}",
                                          "repeated_failure", criterion_id=unchecked[0])
                stopped = {u.id: u.title for u in tree.children(me) if u.stopped}
                if stopped and CODE_FAILED not in result.summary:
                    failed = {r.criterion_id for r in result.results if not r.passed}
                    theirs = {r.criterion.id for r in trace(view.history, me)
                              if r.parts and all(u in stopped for u, _ in r.parts)}
                    if set(result.rework_for) <= stopped.keys() if result.rework_for else failed <= theirs:
                        return ask_without(self, view, list(stopped.values()), text)
                conflict = (rework_conflict(view.history, event)
                            if view.parent_id is not None and not is_repeat(event) else None)
                if conflict is not None:  # its own criterion fails its parent's request: the parent decides, now
                    cid, asked = conflict
                    return request_review(self, view, f"{REWORK_CONFLICT}: its audit failed [{cid}] because of the "
                                                      f"change your rework asked for (event {asked.seq}: "
                                                      f"{asked.reason}). The criterion predates that request; the "
                                                      f"unit's last submission has the change. Latest audit: {text}",
                                          "repeated_failure", criterion_id=cid)
                if is_repeat(event):  # failed again on identical work: never loop
                    if view.parent_id is None:  # no parent to renegotiate with: amend (human-approved) or hold
                        return await amend_or_hold(self, view, runner, result)
                    if view.children:
                        stuck = next((r.criterion_id for r in result.results if not r.passed), "")
                        return request_review(self, view, f"Its integrated deliverable failed again on identical "
                                                          f"work. Latest audit: {text}", "repeated_failure",
                                              criterion_id=stuck)
                if (result.plan_fault and not view.children and view.parent_id is not None
                        and reviews_of(view.history, me) < MAX_REVIEWS):  # a worker can't correct what its parent decided
                    return request_review(self, view, f"Its work follows what was agreed, and that is wrong. Latest audit: {text}",
                                          "repeated_failure",
                                          criterion_id=next((r.criterion_id for r in result.results if not r.passed), ""))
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
        kids = {c.id for c in view.children if not tree.units[c.id].stopped}
        hint = [u for u in hint if u in kids]
        children = "\n".join(
            f"- {c.id}: {c.title}; the user stopped it: nothing can be sent to it" if c.id not in kids else
            f"- {c.id}: {c.title}; goal: {view.child_contracts[c.id].goal if c.id in view.child_contracts else '?'}; "
            f"delivered: {view.child_deliveries[c.id].summary if c.id in view.child_deliveries else '(nothing)'}"
            for c in view.children)
        hint_text = f"\nS3* suggests these operational units own the problem: {', '.join(hint)}" if hint else ""

        def check(p: ReworkPlan) -> list[str]:
            problems = [f"unknown operational unit {a.unit_id!r}" for a in p.assignments if a.unit_id not in kids]
            if not p.assignments and not p.fix_here:
                problems.append("assign the rework to at least one operational unit, or fix it here")
            return problems

        def advise(p: ReworkPlan) -> list[str]:
            if not hint or p.assignments:
                return []
            return [f"the auditor found the fault in the work of {', '.join(hint)}, and assembling the same files again "
                    "can't fix that: assign the rework there. Keep fix_here alone only if the fault is in how this "
                    "level put the files together"]

        # self-contained (audit, children, advice are in the prompt): a one-off session, not the growing S3 one
        plan = await self.decide(runner, view, "route_rework", ReworkPlan, purpose="route rework", check=check,
                                 advise=advise, ephemeral=True, audit=problem + hint_text, children=children, advice=advice)
        for a in plan.assignments:  # one short line first (decision 12), then the instruction
            reason = f"{a.title.strip()}\n\n{a.reason}" if a.title.strip() else a.reason
            if plan.agreed.strip():  # the same words to each, so that the parts fit
                reason += f"\n\nAgreed for everyone whose work this touches: {plan.agreed.strip()}"
            out += rework_events(tree, me, a.unit_id, reason, base, plan.agreed.strip())
        if plan.assignments and plan.fix_here:  # this level's own part waits until the units have delivered again
            i = next(i for i, e in enumerate(out) if isinstance(e, ev.ReworkRouted))
            out[i] = out[i].model_copy(update={"fix_here": plan.fix_here_reason or problem})
        if not plan.assignments and plan.fix_here:
            out += await integrate(self, view, runner, notes="Fix this problem found by the audit:\n"
                                   + (plan.fix_here_reason or problem))
        return out


class ConflictDecisionDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("conflict_resolved",)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if (not isinstance(event, ev.ConflictResolved) or event.unit_id != view.unit.id
                or view.project.status != ProjectStatus.RUNNING):
            return []
        raised = next((e for e in view.history if isinstance(e, ev.ConflictRaised)
                       and e.conflict.id == event.conflict_id), None)
        if raised is None:
            return []
        cf = raised.conflict
        if not event.escalated_to_s3:
            return self._tell(view, raised, event.resolution)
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

    def _tell(self, view: UnitView, raised: ev.ConflictRaised, ruling: str) -> list:
        """The ruling, to the units it concerns that have worked already; the others read it on the board when they start.
        An agent that raises a conflict can't name the other side, so then it concerns every unit here. One that has
        submitted works again, and so do the units above it, so that nothing is joined before it has looked."""
        me, named = view.unit.id, raised.conflict.unit_ids
        tree = Tree.from_history(view.history)
        here = {me, *(c.id for c in tree.children(me) if not c.stopped)}
        concerned = here & set(named) if raised.detected_by == "auto_check" else here - {me} | here & set(named)
        worked = {e.unit_id for e in view.history if isinstance(e, ev.AgentCallStarted) and e.role == Role.LEAF}
        told = sorted(u for u in concerned & worked if tree.units[u].kind == UnitKind.LEAF)
        text = (f"A conflict was settled. {raised.conflict.description}\nThe ruling, which everyone follows: {ruling}\n"
                "If your files already fit it, change nothing and report \"submitted\". If they don't, update them and "
                "submit again.")
        out: list = [ev.UnitStateChanged(**self.base(view, u), state=UnitState.WORKING, reason="A conflict was settled")
                     for u in told if tree.units[u].last_submitted_seq]
        if told:
            out.append(ev.S2MessagePosted(**self.base(view, me), topic="ruling", text=text, delivered_to=told))
        for u in sorted(set(named) & here - {me}):  # a unit with units of its own passes it on to them
            if tree.children(u):
                out += rework_events(tree, me, u, text, basefn(view.project.id, self.now))
        above = [u for u in tree.ancestry(me) if tree.units[u].state in DONE_STATES and u not in told] if out else []
        return [ev.UnitStateChanged(**self.base(view, u), state=UnitState.WORKING, reason="A conflict was settled below it")
                for u in above] + out
