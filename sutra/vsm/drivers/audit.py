"""S3* (Audit, Q7, Q28, Q30): independent checks of a unit's deliverable against its contract.

Runs on the unit that submitted. Sutra checks what code can check first (submitted paths exist;
at the root, the deliverable manifest), then S3* checks every acceptance criterion with its tools
or, when a criterion has no check, by judgement. On a pass the lifecycle moves on (Delivered; its
children Accepted; at the root everything Final, the manifest recorded and the run report written).
A failure is routed by the unit's S3 (ReworkDriver).
"""

from __future__ import annotations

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
from sutra.vsm.manifest import read_manifest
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

        sutra_checks: list[str] = []
        missing = [p for p in event.paths if not (workspace / p).exists()]
        if missing:
            sutra_checks.append("Submitted paths that don't exist: " + ", ".join(missing))
        manifest, manifest_problems = (read_manifest(workspace) if level == "root" else (None, []))
        if level == "root":
            sutra_checks.append("Deliverable manifest: " + ("; ".join(manifest_problems) or "present and valid"))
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
            children=children, sutra_checks="\n".join(f"- {c}" for c in sutra_checks) or "- nothing yet",
        )
        results = list(result.results)
        if level == "root" and manifest_problems:
            evidence = ("Sutra checked output/deliverable.json and found:\n"
                        + "\n".join(f"  - {p}" for p in manifest_problems)
                        + "\n  Fix the file to match the manifest schema and example in your turn message.")
            results = [r for r in results if r.criterion_id != MANIFEST_CRITERION.id]
            results.append(CriterionResult(criterion_id=MANIFEST_CRITERION.id, passed=False, evidence=evidence))
        passed = all(r.passed for r in results)
        result = result.model_copy(update={"unit_id": me, "level": level, "results": results, "passed": passed,
                                           "rework_for": [] if passed else result.rework_for})
        out: list = [ev.AuditCompleted(**self.base(view, me), result=result)]
        if not passed:
            return out
        base = basefn(view.project.id, self.now)
        out += passed_events(tree, me, base)
        if level == "root":
            if manifest is not None:
                out.append(ev.DeliverableManifestWritten(**base(me), manifest=manifest))
            path = write_run_report(workspace, [*view.history, *out])
            out.append(ev.RunReportWritten(**base(None), path=path))
        return out
