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
from sutra.vsm.history import Tree
from sutra.vsm.lifecycle import audit_level, basefn, passed_events
from sutra.vsm.manifest import fingerprint, publish_output, read_manifest, resolve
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
        key = hashlib.sha256((files + view.contract.model_dump_json(include={"acceptance"})).encode()).hexdigest()[:12]

        # Reuse a failed audit for the same files under the same contract: at a leaf whatever failed; at a viable
        # unit only a code check (its children's rework can matter even when the integrated files look the same).
        reused = self._unchanged(view, me, key, judged=not view.children)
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
            children=children, sutra_checks=sutra_checks,
        )
        results = list(result.results)
        if root and manifest_problems:
            evidence = ("Sutra checked the deliverable manifest and found:\n"
                        + "\n".join(f"  - {p}" for p in manifest_problems)
                        + "\n  Fix the file to match the manifest schema and example in your turn message.")
            results = [r for r in results if r.criterion_id != MANIFEST_CRITERION.id]
            results.append(CriterionResult(criterion_id=MANIFEST_CRITERION.id, passed=False, evidence=evidence))
        passed = all(r.passed for r in results) and not code
        summary = (f"{CODE_FAILED}: " + "; ".join(code) + "\n" + result.summary) if code else result.summary
        if not passed:
            summary += f"\n{SEEN} {key}"
        result = result.model_copy(update={"unit_id": me, "level": level, "results": results, "passed": passed,
                                           "summary": summary, "rework_for": [] if passed else result.rework_for})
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
    def _unchanged(view: UnitView, me: str, key: str, judged: bool) -> AuditResult | None:
        """Waste guard: the same files under the same contract as the unit's last audit, which failed (a code
        check or a judged criterion): reuse that result instead of another audit. Repeated failures of one
        criterion then go to the parent's contract review (ReworkDriver)."""
        last = next((e.result for e in reversed(view.history)
                     if isinstance(e, ev.AuditCompleted) and e.result.unit_id == me), None)
        if last is None or last.passed or not (judged or last.summary.removeprefix(UNCHANGED).startswith(CODE_FAILED)):
            return None
        m = _SEEN.search(last.summary)
        if m is None or m.group(1) != key:
            return None
        core = last.summary[:m.start()].rstrip().removeprefix(UNCHANGED)
        return last.model_copy(update={"summary": f"{UNCHANGED}{core}\n{SEEN} {key}"})


CODE_FAILED = "Sutra's code checks failed"
UNCHANGED = "Resubmitted unchanged (same files, same contract), so the last audit stands: "
SEEN = "Sutra audited files and contract"
_SEEN = re.compile(re.escape(SEEN) + r" ([0-9a-f]{12})\s*$")
