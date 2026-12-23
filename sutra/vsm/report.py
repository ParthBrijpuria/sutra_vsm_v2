"""The run report (Q45): how the organisation formed and performed, written by Sutra from the
event log to `output/run-report.md` when the root reaches Final (and when a project fails).

The status line is the project's outcome: at the root's passing audit the project is about to go Ready
(the engine moves it once the root is Final), so that audit writes "ready"; `ReportDriver` rewrites the
report whenever the project becomes Ready, and the failure analysis writes it with "failed" and the reason.

Every write is atomic (a temp file, then a rename), and an unchanged report isn't rewritten: real s3 run 3 read the
report just after Ready while `ReportDriver` was rewriting it in place (truncate, then write) and saw no status line.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterable
from pathlib import Path

from sutra.core import events as ev
from sutra.core.documents import Limit
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitKind
from sutra.vsm.costs import cost_lines
from sutra.vsm.render import first_sentence
from sutra.vsm.requirements import trace
from sutra.vsm.summary import Facts, collect, tree_lines

REPORT_PATH = "output/run-report.md"


def run_report(history: Iterable[ev.EventBase], status: ProjectStatus | None = None) -> str:
    history = list(history)
    f = collect(history)
    shown, reason = (status, "") if status is not None and status != f.status else (f.status, f.status_reason)
    md = ["# Run report", "", f"**Goal:** {f.goal}", "", f"**Status:** {shown.value}"
          + (f" ({reason})" if reason else ""), ""]
    if f.identity:
        t = f.identity.tascoi
        md += ["## Identity", "", f.identity.statement, "",
               f"- Transformation: {t.transformation}", f"- Actors: {', '.join(t.actors)}",
               f"- Suppliers: {', '.join(t.suppliers)}", f"- Customers: {', '.join(t.customers)}",
               f"- Owners: {', '.join(t.owners)}", f"- Interveners: {', '.join(t.interveners)}", ""]
    md += ["## Organisation", "", *tree_lines(f), ""]
    md += ["## Splits", ""]
    if not f.splits and not f.first_structure:
        md.append("No unit split.")
    if f.first_structure:
        s = f.first_structure
        md += [f"### {f.title(f.tree.root_id)} (first structure)",
               f"Divided into {', '.join(c.title for c in s.children)} because: {s.reason} (driver: {s.driver}).",
               "Approved by the user with the design.", ""]
    for p, d in f.splits:
        md.append(f"### {f.title(p.unit_id)}{' (while working)' if p.mid_work else ''}")
        md.append(f"Proposed {', '.join(c.title for c in p.proposal.children)} because: {p.proposal.reason} "
                  f"(axis: {p.proposal.driver}).")
        if d:
            md.append(f"Verdict: **{'sent back to be corrected' if d.verdict.again else d.verdict.verdict.value}**: {d.verdict.reason}")
            if d.verdict.fit:
                md.append(f"One worker alone: {d.verdict.fit.chance}% chance. {d.verdict.fit.reason}")
        md.append("")
    md += division_lines(f, history)
    md += limit_lines(f, history)
    md += ["## Conflicts", ""]
    if not f.conflicts:
        md.append("None.")
    for r, res in f.conflicts:
        how = (f"escalated to S3: {res.resolution}" if res and res.escalated_to_s3
               else (res.resolution if res else "unresolved"))
        md.append(f"- {r.conflict.description} ({r.detected_by}): {how}")
    md += ["", "## Audits and rework", ""]
    if not f.audits:
        md.append("No audits recorded.")
    for a in f.audits:
        md.append(f"- {f.title(a.result.unit_id)} ({a.result.level}): {'passed' if a.result.passed else 'FAILED'}"
                  f": {a.result.summary}" + (f" The fault is in the plan: {a.result.plan_fault}" if a.result.plan_fault else ""))
    for r in f.reworks:
        md.append(f"- Rework {f.title(r.from_unit_id)} -> {f.title(r.to_unit_id)}: {r.reason}")
    md += requirement_lines(f, history)
    total_spent = BudgetBundle.zero()
    for b in f.spent.values():
        total_spent = total_spent + b
    md += ["", "## Budget", "", f"Total spent: ${total_spent.cost_usd:.2f}, {total_spent.turns} turns.", ""]
    md += [f"- {f.title(uid)}: ${b.cost_usd:.2f}, {b.turns} turns" for uid, b in sorted(f.spent.items())]
    if table := cost_lines(history):
        md += ["", "### What it was spent on", "", *table]
    if f.signals:
        md += ["", "## Algedonic signals", ""]
        md += [f"- {f.title(s.unit_id)}: {s.trigger.value}: {s.detail}" for s in f.signals]
    if f.change_requests:
        md += ["", "## Change requests", ""]
        for cid, c in f.change_requests.items():
            md.append(f"- [{cid}] {c['status']}: {c['text']}")
            for route in c["routes"]:
                target = (f.title(route.to_existing_child) if route.to_existing_child
                          else f"new unit '{route.new_child.title}'" if route.new_child else "?")
                md.append(f"  - {f.title(route.at_unit_id)} -> {target}: {route.reason}")
    if f.manifest:
        md += ["", "## Deliverables", "", f.manifest.manifest.summary, ""]
        for item in f.manifest.manifest.items:
            how = item.serve_command or item.run_command or "open"
            md.append(f"- **{item.name}** ({item.type.value}): `{item.entry_point}` ({how})")
    final = next((a.result for a in reversed(f.audits) if a.result.level == "root"), None)
    if final is not None and final.could_be_better:
        md += ["", "## Could be better", "", "The auditor's ideas. Send any of them as a change request.", "",
               *(f"- {i}" for i in final.could_be_better)]
    return "\n".join(md).rstrip() + "\n"


def _limit(limit: Limit) -> str:
    risk = f" (puts at risk: {', '.join(limit.threatens)})" if limit.threatens else ""
    return f"**{limit.kind.value.replace('_', ' ')}**: {limit.evidence}{risk}"


def _amount(b: BudgetBundle | None) -> str:
    return f"${b.cost_usd:.2f}, {b.turns} turns, {round(b.seconds / 60)} min" if b else "not estimated"


def division_lines(f: Facts, history: list[ev.EventBase]) -> list[str]:
    """Every decision on dividing work: what stops one worker, the simplest remedy, and the split beside one worker."""
    out: list[str] = []
    settled: dict[str | None, str] = {}  # by unit, from its latest plan
    if f.first_structure:  # weighed before the design that shows it
        settled[f.first_structure.unit_id] = f.first_structure.settled
    for i, e in enumerate(history):
        # The analysis of a proposal is recorded on the unit that decides, right before its decision.
        about = next((n.unit_id for n in history[i + 1:i + 3] if isinstance(n, (ev.SplitWeighed, ev.SplitDecided))
                      and n.decided_by == e.unit_id), e.unit_id) if isinstance(e, ev.AnalysisRecorded) else e.unit_id
        who = f"- {f.title(about)}: "
        match e:
            case ev.AnalysisRecorded(analysis=a) if a.limits or a.remedy:
                out.append(who + ("what stops one worker: " + "; ".join(map(_limit, a.limits)) if a.limits
                                  else "nothing stops one worker"))
                if a.remedy:
                    out.append(f"  - Simplest remedy: {a.remedy.value.replace('_', ' ')}")
            case ev.SplitProposed(proposal=p):
                settled[e.unit_id] = p.settled
                if p.limit:
                    out.append(f"{who}proposed a split. What stops one worker: {_limit(p.limit)}")
            case ev.SplitWeighed(weighing=w):
                out += [f"{who}**{'divide' if w.divide else 'one worker'}**: {w.reason}",
                        f"  - One worker: {_amount(w.alone)}. Divided: {_amount(w.divided)}, "
                        f"with {w.extra_calls} more management calls",
                        *(f"  - {k}: {v}" for k, v in (("It buys", w.buys), ("Already settled", settled.get(e.unit_id)),
                                                       ("Left to do", w.left)) if v)]
    return ["## Decisions on dividing", "", *out, ""] if out else []


def limit_lines(f: Facts, history: list[ev.EventBase]) -> list[str]:
    """What workers said stops them, and what was done about each."""
    decided = {e.report_id: e for e in history if isinstance(e, ev.LimitDecided)}
    out: list[str] = []
    for e in history:
        if not isinstance(e, ev.LimitReported):
            continue
        d = decided.get(e.report_id)
        out += [f"- {f.title(e.unit_id)}: {_limit(e.limit)}", f"  - Done: {e.done} Left: {e.left}",
                *([f"  - Tried: {e.tried}"] if e.tried else []),
                f"  - Decided by {f.title(d.decided_by)}: **{d.remedy.value.replace('_', ' ')}**: {d.reason}" if d
                else "  - Not decided"]
    return ["## Reported limits", "", *out, ""] if out else []


def requirement_lines(f: Facts, history: list[ev.EventBase]) -> list[str]:
    """The criteria of every unit that split (or of the one unit there is): who answers for each and what the unit's
    own audit found."""
    units = list(f.tree.units.values())
    rows = [[f.title(u.id), r.criterion.title or first_sentence(r.criterion.description, 12), f.title(r.owner),
             ", ".join(dict.fromkeys(f.title(uid) for uid, _ in r.parts if uid != r.owner)),
             (r.result.status + (f" (by the check of {', '.join(map(f.title, r.result.rests_on))})" if r.result.rests_on else
                                 f" ({r.result.how.replace('_', ' ')})" if r.result.how else "")) if r.result else "not checked",
             first_sentence(r.result.evidence) if r.result else ""]
            for u in [u for u in units if u.kind == UnitKind.VIABLE] or units for r in trace(history, u.id)]
    return ["", "## Requirements", "", "| Unit | Requirement | Answers for it | Helps | Status | What the audit saw |",
            "|---|---|---|---|---|---|",
            *("| " + " | ".join(" ".join(x.split()).replace("|", "\\|") for x in row) + " |" for row in rows)] if rows else []


def write_run_report(workspace: str | Path, history: Iterable[ev.EventBase],
                     status: ProjectStatus | None = None) -> str:
    """Write the report and return its workspace-relative path. `status` overrides the log's status
    when the report is written just before the engine records it (the root's passing audit)."""
    path = Path(workspace) / REPORT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, run_report(history, status))
    return REPORT_PATH


def write_atomic(path: Path, text: str) -> None:
    """Readers see the old file or the new one, never a partial one. Skips an identical rewrite."""
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except (OSError, UnicodeDecodeError):
        pass
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    for _ in range(100):  # Windows refuses the rename while a reader has the file open: retry briefly
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.02)
    tmp.unlink(missing_ok=True)
    path.write_text(text, encoding="utf-8")  # a reader that never lets go: better a plain write than none

