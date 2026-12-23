"""S3* (Audit, Q7, Q28, Q30): independent checks of a unit's deliverable against its contract.

Runs on the unit that submitted. Sutra checks what code can check first (submitted paths exist;
at the root, the deliverable manifest), then S3* checks every acceptance criterion with its tools
or, when a criterion has no check, by judgement. On a pass the lifecycle moves on (Delivered; its
children Accepted; at the root everything Final, the manifest recorded and the run report written).
A failure is routed by the unit's S3 (ReworkDriver). A criterion nobody could check is never a pass: only the user
can accept it as it is (`hold.ask_unchecked`), and the result says so.
"""

from __future__ import annotations

import hashlib
from functools import partial
from itertools import zip_longest
from pathlib import Path

from sutra.core import events as ev
from sutra.core.changes import Changes
from sutra.core.documents import AuditResult, CriterionResult, JobSplit
from sutra.core.domain import ProjectStatus, Role, UnitState
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import render
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.hold import ACCEPT_UNCHECKED, unchecked_answer
from sutra.vsm.drivers.improve import improve_first
from sutra.vsm.facts import sutra_facts
from sutra.vsm.history import Tree
from sutra.vsm.lifecycle import DONE_STATES, audit_level, basefn, change_notices, passed_events, unread_notice
from sutra.vsm.manifest import MANIFEST_RULE, fingerprint, publish_output, read_manifest, resolve
from sutra.vsm.recursion import Job
from sutra.vsm.report import write_run_report
from sutra.vsm.requirements import MANIFEST_CRITERION, above_text, evidence_below, settled_text, to_sample
from sutra.vsm.situation import user_words


class AuditDriver(BaseDriver):
    role = Role.S3_STAR
    trigger_types = ("deliverable_submitted",)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if (not isinstance(event, ev.DeliverableSubmitted) or event.unit_id != view.unit.id
                or view.contract is None or view.project.status != ProjectStatus.RUNNING):
            return []
        view, improved = await improve_first(self, view, runner)
        me = view.unit.id
        tree = Tree.from_history(view.history)
        if tree.units[me].last_submitted_seq > event.seq:
            return improved  # submitted again since: that submission is audited, once
        if Changes(view.history).outdated(me, event.seq):
            return improved  # the next submission is audited
        level = audit_level(tree, me)
        workspace = Path(view.project.workspace)
        root = level == "root"

        # Code checks first: facts, not opinions. Paths are relative to the unit's folder (else the workspace).
        code: list[str] = []
        missing = [p for p in event.paths if resolve(workspace, view.unit.path, p) is None]
        if missing:
            code.append(f"submitted paths not found in the unit's folder ({workspace / view.unit.path}) or the "
                        "workspace: " + ", ".join(missing))
        manifest, manifest_problems = read_manifest(workspace, view.unit.path) if root else (None, [])
        code += [f"deliverable manifest: {p}" for p in manifest_problems]
        provided = [i.path for i in view.provides if i.path] if event.paths else []
        files = fingerprint(workspace, view.unit.path, [*event.paths, *provided], with_manifest=root)
        # "The same work": the same files under the same contract, made from the same inputs and, at a viable unit, no new
        # delivery from any of its children since (a child's changed work can matter even when the files look the same).
        below = ",".join(f"{c.id}:{_judged(view.history, c.id)}" for c in sorted(view.children, key=lambda c: c.id))
        inputs = [i.path for i in view.consumes if i.path]
        used = fingerprint(workspace, view.unit.path, inputs, with_manifest=False) if inputs else ""
        key = hashlib.sha256((files + view.contract.model_dump_json(include={"acceptance"}) + below + used).encode()
                             ).hexdigest()[:12]

        last = next((e for e in reversed(view.history) if isinstance(e, ev.AuditCompleted)
                     and e.result.unit_id == me), None)
        answer = unchecked_answer(view.history, me, event.seq) if last is not None and last.fingerprint == key else None
        # The auditor judges the summary too: the same files with another one are checked again, once. Not while
        # Sutra's own checks fail: no summary can mend those
        told = next((e.summary for e in reversed(view.history) if last is not None and isinstance(e, ev.DeliverableSubmitted)
                     and e.unit_id == me and e.seq < last.seq), event.summary)
        reworded = not code and event.summary.strip() != told.strip() and sum(
            isinstance(e, ev.AuditCompleted) and e.fingerprint == key and not e.repeated for e in view.history) < 2
        if answer is not None and answer.approved and answer.choice == ACCEPT_UNCHECKED:
            result = _accepted(view.contract, last.result)
            return self._passed(view, tree, manifest, [
                *improved, ev.AuditCompleted(**self.base(view, me), result=result, fingerprint=key)])
        if last is not None and last.fingerprint == key and answer is None:
            if event.seq < last.seq:
                return improved  # submitted before that audit ended: it already judged this work
            if not last.result.passed and not reworded:
                turn = next((e.seq for e in reversed(view.history) if isinstance(e, ev.AgentCallStarted)
                             and e.unit_id == me and e.role == Role.LEAF and e.seq < event.seq
                             and not view.children), None)  # once it has split, its worker's turns are over
                if turn is not None and turn < last.seq:
                    return improved  # from a turn that began before the failure was known: its rework comes next
                # the real s2 runs re-audited identical work five to nine times. A repeat isn't a new failure; it goes
                # to the parent's review, or at the root to the human (ReworkDriver)
                return [*improved, ev.AuditCompleted(**self.base(view, me), fingerprint=key, repeated=True, result=last.result
                        .model_copy(update={"summary": UNCHANGED + last.result.summary.removeprefix(UNCHANGED)}))]
            # nothing changed and nobody asked for a change
            if last.result.passed and not _asked_since(view.history, me, last.seq):
                if tree.units[me].state in DONE_STATES:
                    return improved
                return self._passed(view, tree, manifest, improved, reason="Nothing changed, so its last passed audit stands")
        if code:
            sutra_checks = ("FAILED. These are facts from Sutra's code checks; every criterion they concern fails, "
                            "and the audit can't pass while they stand:\n" + "\n".join(f"- {c}" for c in code))
        else:
            sutra_checks = "- every submitted path exists" + ("\n- the deliverable manifest is present and valid"
                                                               if root else "")
        kids = {c.id for c in view.children}
        samples = to_sample(view.history, me) if kids and view.settings.parent_check == "focused" else {}
        files_n, files_size = measure(workspace, view.unit.path, list(event.paths))

        def covering(ids: list[str]) -> dict:
            """`decide`'s arguments for an audit of these criteria: all of them, or a part's when S3* splits the audit."""
            criteria = [c for c in view.contract.acceptance if c.id in ids]
            sampled = {c.id: samples[c.id] for c in criteria if c.id in samples}

            def check(r: AuditResult) -> list[str]:
                seen = [x.criterion_id for x in r.results]
                problems = []
                if sorted(seen) != sorted(c.id for c in criteria):
                    problems.append(f"give exactly one result for each criterion: {[c.id for c in criteria]}")
                if any(u not in kids for u in r.rework_for):
                    problems.append(f"rework_for may only name these operational units: {sorted(kids) or 'none'}")
                rests = {x.criterion_id: set(x.rests_on) for x in r.results if x.passed}
                if own := [i for i, on in rests.items() if on - set(sampled.get(i, []))]:
                    problems.append(f"check {', '.join(own)} yourself: rests_on can't stand for "
                                    "it, or names a unit whose check doesn't serve it")
                if unseen := sorted({u for units in sampled.values() for u in units}
                                    - {u for i, units in sampled.items() for u in units if u not in rests.get(i, ())}):
                    problems.append(f"open the evidence of at least one criterion of each part yourself; none yet for {', '.join(unseen)}")
                return problems

            text = (render.contract(view.contract.model_copy(update={"acceptance": criteria}))
                    + settled_text(view.history, me) + above_text(view.history, me))
            below = _parts_note(evidence_below(view.history, me, [c.id for c in criteria]), [c.id for c in criteria],
                                sampled) if kids else ""
            return {"contract": text, "parts_checks": below, "check": check, "job": Job(
                items={c.id: f"{c.id}: {c.title}".rstrip(": ") for c in criteria}, size=len(text) + len(below) + files_size,
                facts=f"{len(criteria)} criteria; {files_n} files submitted, {files_size / 1000:,.0f} KB",
                narrow=covering, join=partial(join_audits, [c.id for c in criteria]))}

        children = "\n".join(f"- {c.id}: {c.title}; folder {c.path.removeprefix(view.unit.path.rstrip('/') + '/')}/" + (
            " (the user stopped it, so its work is missing; name it when a criterion fails because of that)"
            if tree.units[c.id].stopped else "") for c in view.children) or "(none: this is a leaf unit)"
        result = await self.decide(
            runner, view, "audit", AuditResult, purpose="audit", level=level, unit_id=me,
            **covering([c.id for c in view.contract.acceptance]), request=user_words(view),
            submission=event.summary + ("\nPaths: " + ", ".join(event.paths) if event.paths else "")
            + (f"\n\nThe user was asked about what couldn't be checked last time, and says: {answer.note.strip()}"
               if answer is not None and answer.note.strip() else ""),
            children=children, sutra_checks=sutra_checks, sutra_facts=sutra_facts(view.history, me),
            manifest_rule=_MANIFEST_NOTE if root else "",
        )
        # what couldn't be checked is never a pass, and only the user can accept it
        results = [r.model_copy(update={"passed": r.passed and r.how != "not_possible", "accepted": False,
                                          "rests_on": r.rests_on if r.passed else []})
                   for r in result.results]
        if root and manifest_problems:
            evidence = ("Sutra checked the deliverable manifest and found:\n"
                        + "\n".join(f"  - {p}" for p in manifest_problems)
                        + "\n  Fix the file to match the manifest schema and example in your turn message.")
            results = [r for r in results if r.criterion_id != MANIFEST_CRITERION.id]
            results.append(CriterionResult(criterion_id=MANIFEST_CRITERION.id, passed=False, evidence=evidence))
        passed = all(r.passed for r in results) and not code
        # the criteria first: a missing manifest mustn't mask the criterion that actually blocks (real s34d)
        summary = (result.summary.rstrip() + f"\n{CODE_FAILED}: " + "; ".join(code)) if code else result.summary
        result = result.model_copy(update={"unit_id": me, "level": level, "results": results, "passed": passed,
                                           "summary": summary, "rework_for": [] if passed else result.rework_for,
                                           "plan_fault": "" if passed else result.plan_fault.strip(),
                                           "could_be_better": result.could_be_better[:3],
                                           "headline": headline(view.contract, results, passed, code)})
        out: list = [*improved, ev.AuditCompleted(**self.base(view, me), result=result, fingerprint=key)]
        if not passed:
            return out
        now = getattr(runner, "view", None)
        if now is not None and Changes(now().history).outdated(me, event.seq):
            return [*improved, ev.ProgressReported(**self.base(view, me), text=ev.CHANGED_MEANWHILE)]
        out = self._passed(view, tree, manifest, out)
        if now is not None and unread_notice(now().history, me):  # it looks at its changed input first; its parent waits
            out.append(ev.UnitStateChanged(**self.base(view, me), state=UnitState.WORKING, reason="Its input changed during the check"))
        return out

    def _passed(self, view: UnitView, tree: Tree, manifest, out: list, reason: str = "") -> list:
        """What follows a passed audit: the lifecycle moves on; at the root the result is published and reported."""
        me, workspace = view.unit.id, Path(view.project.workspace)
        base = basefn(view.project.id, self.now)
        out += change_notices(view.history, tree, me, base)  # first, so the parent sees who is working again
        out += passed_events(tree, me, base, reason)
        if me == tree.root_id:
            publish_output(workspace, view.unit.path)  # the user-facing copy in <workspace>/output/
            if manifest is not None:
                out.append(ev.DeliverableManifestWritten(**base(me), manifest=manifest))
            path = write_run_report(workspace, [*view.history, *out], status=ProjectStatus.READY)
            out.append(ev.RunReportWritten(**base(None), path=path))
        return out


def _parts_note(evidence: str, criteria: list[str], sampled: dict[str, list[str]]) -> str:
    """The parts' checks for the auditor of the whole, and how much of them it repeats."""
    note = ("\nWhat the operational units' own auditors found, for each criterion of this unit. This is evidence and never a "
            "verdict: parts can pass while the whole fails, so this unit's own criteria above, in their own words, decide.\n"
            + evidence + "\n")
    if not sampled:
        return note + "Check every criterion yourself, also where the parts passed.\n"
    whole = [c for c in criteria if c not in sampled]
    return note + (
        "\nThis is a focused check. It takes the place of checking everything again:\n"
        + (f"- Check these completely yourself: {', '.join(whole)}.\n" if whole else "")
        + "- Check completely yourself, whatever criterion it falls under, everything that crosses the parts: how they fit "
        "together, shared names and formats, totals, links, and what this unit made or changed itself.\n"
        f"- For the others ({', '.join(sampled)}) choose a sample, with at least one criterion of each of "
        f"{', '.join(dict.fromkeys(u for units in sampled.values() for u in units))}, and open the original evidence (the "
        "files, the running thing), not the lines above. If you find a fault, look for the same kind of fault in "
        "everything that unit made.\n"
        "- Give every criterion a result. For one outside your sample, name in rests_on the units whose check it rests on, "
        "say in evidence which of their criteria, and answer ran in how, as they did. Leave rests_on empty for everything "
        "you checked yourself.\n")


def _judged(history, unit_id: str) -> str:
    """What identifies a unit's delivered work: what its last audit judged, or its submission if none has since."""
    done = next((e for e in reversed(history) if isinstance(e, (ev.DeliverableSubmitted, ev.AuditCompleted))
                 and (e.unit_id or e.result.unit_id) == unit_id), None)
    if isinstance(done, ev.AuditCompleted) and done.fingerprint:
        return done.fingerprint
    return str(max((e.seq for e in history if isinstance(e, ev.DeliverableSubmitted) and e.unit_id == unit_id),
                   default=0))


def _asked_since(history, me: str, seq: int) -> bool:
    """Was the unit asked to change something after event `seq`?"""
    return any(e.seq > seq and (isinstance(e, ev.ReworkRouted) and e.to_unit_id == me
                                or isinstance(e, ev.ChangeRouted) and me in (e.route.to_existing_child,
                                                                             e.route.at_unit_id))
               for e in history)


def unverified(result: AuditResult) -> list[str]:
    """The criteria nobody could check, when nothing else is wrong: rework can't help. [] when something really failed."""
    if CODE_FAILED in result.summary or any(r.status == "failed" for r in result.results):
        return []
    return [r.criterion_id for r in result.results if r.status == "unverified"]


def _accepted(contract, result: AuditResult) -> AuditResult:
    """The same audit after the user accepted what couldn't be checked."""
    titles = {c.id: c.title or c.description for c in contract.acceptance}
    results = [r.model_copy(update={"accepted": r.status == "unverified"}) for r in result.results]
    return result.model_copy(update={
        "results": results, "passed": True, "headline": headline(contract, results, True, []), "rework_for": [],
        "summary": "The user accepted without a check: " + "; ".join(titles.get(c, c) for c in unverified(result)) + "\n"
                   + result.summary.removeprefix(UNCHANGED)})


def is_repeat(event: ev.AuditCompleted) -> bool:
    """A failure repeated for identical work, not a real audit (the summary says so in logs of v0.1)."""
    return event.repeated or event.result.summary.startswith(UNCHANGED)



def measure(workspace: Path, unit_path: str, paths: list[str]) -> tuple[int, int]:
    """Number and bytes of the submitted files, for S3* to judge the size of the audit by."""
    found = [f for p in paths if (f := resolve(workspace, unit_path, p)) is not None]
    sizes = {x: x.stat().st_size for f in found for x in (f.rglob("*") if f.is_dir() else [f]) if x.is_file()}
    return len(sizes), sum(sizes.values())


def join_audits(criteria: list[str], split: JobSplit, audits: list[AuditResult]) -> AuditResult:
    """One audit from its parts. A criterion that several parts looked at passes only if it passed in each; when no part
    failed it but one couldn't check it, it is unverified."""
    by_id: dict[str, list[CriterionResult]] = {c: [] for c in criteria}
    for r in (r for a in audits for r in a.results):
        by_id[r.criterion_id].append(r)
    results = [CriterionResult(criterion_id=c, passed=all(r.status == "passed" for r in rs), how=_how(rs),
                               evidence="\n".join(r.evidence for r in rs),
                               rests_on=list(dict.fromkeys(u for r in rs for u in r.rests_on))) for c, rs in by_id.items()]
    failed = sum(not r.passed for r in results)
    lines = sorted(zip(audits, split.parts, strict=True), key=lambda x: all(r.status == "passed" for r in x[0].results))
    ideas = [i for group in zip_longest(*(a.could_be_better for a in audits)) for i in group if i]  # each part's best first
    word = "Fails" if any(r.status == "failed" for r in results) else "Couldn't check"
    return AuditResult(
        unit_id=audits[0].unit_id, level=audits[0].level, passed=not failed, results=results,
        summary=(f"{word} {failed} of {len(results)} criteria" if failed else f"Passes all {len(results)} criteria")
        + f" (checked in {len(audits)} parts, by {split.axis})\n" + "\n".join(f"- {p.title}: {a.summary}" for a, p in lines),
        rework_for=list(dict.fromkeys(u for a in audits for u in a.rework_for)), could_be_better=ideas[:3],
        plan_fault="\n".join(a.plan_fault.strip() for a in audits if a.plan_fault.strip()))


def _how(parts: list[CriterionResult]) -> str | None:
    """How a criterion was checked when several parts looked at it: the weakest way, of the parts that decide it."""
    ways = {r.how for r in parts if r.status == "failed"} or {r.how for r in parts}
    return next((w for w in ("not_possible", None, "read") if w in ways), "ran")


def headline(contract, results, passed: bool, code: list[str]) -> str:
    """What a person reads first (decision 12): "✓ 6/6", "✓ 5/6, 1 accepted unchecked", "✗ failed: <criterion title>" or,
    when nothing failed, "✗ couldn't be checked: <criterion title>"."""
    titles = {c.id: c.title or render.first_sentence(c.description, 12) for c in contract.acceptance}
    if passed:
        unchecked = sum(r.status == "accepted" for r in results)
        return f"✓ {len(results) - unchecked}/{len(results)}" + (f", {unchecked} accepted unchecked" if unchecked else "")

    def named(status: str) -> str:
        names = [titles.get(r.criterion_id, r.criterion_id) for r in results if r.status == status]
        return "; ".join(names[:2]) + (f" (+{len(names) - 2} more)" if len(names) > 2 else "")

    if failed := named("failed"):
        return "✗ failed: " + failed
    if code:
        return "✗ failed: " + render.first_sentence(code[0], 12)
    return "✗ couldn't be checked: " + unchecked if (unchecked := named("unverified")) else "✗ failed"


CODE_FAILED = "Sutra's code checks failed"
_MANIFEST_NOTE = (
    "\nThe deliverable manifest (this is the root audit): " + MANIFEST_RULE + " Sutra's checks above (the same as the "
    "check_manifest tool) are authoritative on the manifest's schema and path form: if they found no manifest "
    "problem, don't fail any criterion over its format, its fields or where its paths are relative to. Check that "
    "what it lists works: run the commands from the root unit's folder and open the entry points there. "
    "<workspace>/output/ not existing yet is expected.\n")
UNCHANGED = "Resubmitted unchanged (same files, same contract), so the last audit stands: "
