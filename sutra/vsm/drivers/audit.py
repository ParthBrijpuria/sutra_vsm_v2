"""S3* (Audit, Q7, Q28, Q30): independent checks of a unit's deliverable against its contract.

Runs on the unit that submitted. Sutra checks what code can check first (submitted paths exist;
at the root, the deliverable manifest), then S3* checks every acceptance criterion with its tools
or, when a criterion has no check, by judgement. On a pass the lifecycle moves on (Delivered; its
children Accepted; at the root everything Final, the manifest recorded and the run report written).
A failure is routed by the unit's S3 (ReworkDriver).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from sutra.core import events as ev
from sutra.core.documents import AuditResult, CriterionResult
from sutra.core.domain import ProjectStatus, Role
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import render
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.intake import MANIFEST_CRITERION
from sutra.vsm.facts import sutra_facts
from sutra.vsm.history import Tree
from sutra.vsm.lifecycle import audit_level, basefn, passed_events
from sutra.vsm.manifest import MANIFEST_RULE, fingerprint, publish_output, read_manifest, resolve
from sutra.vsm.report import write_run_report


class AuditDriver(BaseDriver):
    role = Role.S3_STAR
    trigger_types = ("deliverable_submitted",)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if (not isinstance(event, ev.DeliverableSubmitted) or event.unit_id != view.unit.id
                or view.contract is None or view.project.status != ProjectStatus.RUNNING):
            return []
        tree = Tree.from_history(view.history)
        me = view.unit.id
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
        files = fingerprint(workspace, view.unit.path, list(event.paths), with_manifest=root)
        # "The same work": the same files under the same contract and, at a viable unit, no new delivery from any of
        # its children since (a child's rework can matter even when the integrated files look the same).
        kids = {c.id for c in view.children}
        latest = {e.unit_id: e.seq for e in view.history if isinstance(e, ev.DeliverableSubmitted) and e.unit_id in kids}
        below = ",".join(f"{k}:{v}" for k, v in sorted(latest.items()))
        key = hashlib.sha256((files + view.contract.model_dump_json(include={"acceptance"}) + below).encode()
                             ).hexdigest()[:12]

        reused = self._unchanged(view, me, key)
        if reused is not None:
            return [ev.AuditCompleted(**self.base(view, me), result=reused)]
        if code:
            sutra_checks = ("FAILED. These are facts from Sutra's code checks; every criterion they concern fails, "
                            "and the audit can't pass while they stand:\n" + "\n".join(f"- {c}" for c in code))
        else:
            sutra_checks = "- every submitted path exists" + ("\n- the deliverable manifest is present and valid"
                                                               if root else "")
        criteria = [c.id for c in view.contract.acceptance]
        kids = {c.id for c in view.children}

        def check(r: AuditResult) -> list[str]:
            seen = [x.criterion_id for x in r.results]
            problems = []
            if sorted(set(seen)) != sorted(criteria) or len(seen) != len(set(seen)):
                problems.append(f"give exactly one result for each criterion: {criteria}")
            stray = [u for u in r.rework_for if u not in kids]
            if stray:
                problems.append(f"rework_for may only name these operational units: {sorted(kids) or 'none'}")
            return problems

        children = "\n".join(f"- {c.id}: {c.title}" for c in view.children) or "(none: this is a leaf unit)"
        result = await self.decide(
            runner, view, "audit", AuditResult, purpose="audit", check=check, level=level, unit_id=me,
            contract=render.contract(view.contract),
            submission=event.summary + ("\nPaths: " + ", ".join(event.paths) if event.paths else ""),
            children=children, sutra_checks=sutra_checks, sutra_facts=sutra_facts(view.history, me),
            manifest_rule=_MANIFEST_NOTE if root else "",
        )
        results = list(result.results)
        if root and manifest_problems:
            evidence = ("Sutra checked the deliverable manifest and found:\n"
                        + "\n".join(f"  - {p}" for p in manifest_problems)
                        + "\n  Fix the file to match the manifest schema and example in your turn message.")
            results = [r for r in results if r.criterion_id != MANIFEST_CRITERION.id]
            results.append(CriterionResult(criterion_id=MANIFEST_CRITERION.id, passed=False, evidence=evidence))
        passed = all(r.passed for r in results) and not code
        # the criteria first: a missing manifest mustn't mask the criterion that actually blocks (real s34d)
        summary = (result.summary.rstrip() + f"\n{CODE_FAILED}: " + "; ".join(code)) if code else result.summary
        if not passed:
            summary += f"\n{SEEN} {key}"
        result = result.model_copy(update={"unit_id": me, "level": level, "results": results, "passed": passed,
                                           "summary": summary, "rework_for": [] if passed else result.rework_for,
                                           "headline": headline(view.contract, results, passed, code)})
        out: list = [ev.AuditCompleted(**self.base(view, me), result=result)]
        if not passed:
            return out
        base = basefn(view.project.id, self.now)
        out += passed_events(tree, me, base)
        if root:
            publish_output(workspace, view.unit.path)  # the user-facing copy in <workspace>/output/
            if manifest is not None:
                out.append(ev.DeliverableManifestWritten(**base(me), manifest=manifest))
            path = write_run_report(workspace, [*view.history, *out], status=ProjectStatus.READY)
            out.append(ev.RunReportWritten(**base(None), path=path))
        return out

    @staticmethod
    def _unchanged(view: UnitView, me: str, key: str) -> AuditResult | None:
        """Waste guard: the same work (see `key`) as the unit's last audit, which failed: reuse that result instead
        of another audit (the real s2 runs re-audited identical work five to nine times). Repeated failures then go
        to the parent's review, or at the root to the human (ReworkDriver)."""
        last = next((e.result for e in reversed(view.history)
                     if isinstance(e, ev.AuditCompleted) and e.result.unit_id == me), None)
        if last is None or last.passed:
            return None
        m = _SEEN.search(last.summary)
        if m is None or m.group(1) != key:
            return None
        core = last.summary[:m.start()].rstrip().removeprefix(UNCHANGED)
        return last.model_copy(update={"summary": f"{UNCHANGED}{core}\n{SEEN} {key}"})

def headline(contract, results, passed: bool, code: list[str]) -> str:
    """What a person reads first (decision 12): "✓ 6/6" or "✗ failed: <criterion title>"."""
    titles = {c.id: c.title or render.first_sentence(c.description, 12) for c in contract.acceptance}
    failed = [r.criterion_id for r in results if not r.passed]
    if passed:
        return f"✓ {len(results)}/{len(results)}"
    if failed:
        names = [titles.get(f, f) for f in failed]
        more = f" (+{len(names) - 2} more)" if len(names) > 2 else ""
        return "✗ failed: " + "; ".join(names[:2]) + more
    return "✗ failed: " + render.first_sentence(code[0], 12) if code else "✗ failed"


CODE_FAILED = "Sutra's code checks failed"
_MANIFEST_NOTE = (
    "\nThe deliverable manifest (this is the root audit): " + MANIFEST_RULE + " Sutra's checks above (the same as the "
    "check_manifest tool) are authoritative on the manifest's schema and path form: if they found no manifest "
    "problem, don't fail any criterion over its format, its fields or where its paths are relative to. Check that "
    "what it lists works: run the commands from the root unit's folder and open the entry points there. "
    "<workspace>/output/ not existing yet is expected.\n")
UNCHANGED = "Resubmitted unchanged (same files, same contract), so the last audit stands: "
SEEN = "Sutra audited files and contract"
_SEEN = re.compile(re.escape(SEEN) + r" ([0-9a-f]{12})\s*$")
