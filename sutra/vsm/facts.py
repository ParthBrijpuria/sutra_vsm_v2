"""Sutra's own records about a unit, as plain facts for its auditor and its parent (real s3 run 2).

A Practice unit's criterion said "propose_split is called once, with exactly two children". The split had
happened (Sutra recorded it), but S3* can't read Sutra's records (`.sutra/` is off-limits), so it failed the
criterion five times as "could not verify". Criteria about Sutra actions are now rejected up front
(`rubric.process_criteria`); for one that slips through, the audit and the contract review get these facts
from the event log.
"""

from __future__ import annotations

from sutra.core import events as ev
from sutra.vsm.drivers.escalation import is_marker

NONE = "(no Sutra actions recorded for this unit)"


def _clip(text: str, n: int = 240) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def sutra_facts(history, unit_id: str) -> str:
    """What Sutra recorded about `unit_id`: splits proposed and decided (children, kept work), children created,
    interfaces registered and published, progress reported through report_progress."""
    titles = {e.unit_id: e.title for e in history if isinstance(e, ev.UnitCreated)}
    lines: list[str] = []
    proposals = [e for e in history if isinstance(e, ev.SplitProposed) and e.unit_id == unit_id]
    for n, e in enumerate(proposals, 1):
        p = e.proposal
        kids = ", ".join(c.title for c in p.children)
        kept = f"; kept as completed work: {_clip(p.keep_completed_work, 160)}" if p.keep_completed_work else ""
        lines.append(f"- propose_split call {n} of {len(proposals)} (event {e.seq}{', mid-work' if e.mid_work else ''}): "
                     f"{len(p.children)} children ({kids}){kept}. Justification: {_clip(p.reason)}")
    for e in history:
        if isinstance(e, ev.SplitDecided) and e.unit_id == unit_id:
            lines.append(f"- the split was judged by {titles.get(e.decided_by, e.decided_by)} (event {e.seq}): "
                         f"{e.verdict.verdict.value}")
    kids = [f"{e.title} [{e.unit_id}]" for e in history if isinstance(e, ev.UnitCreated) and e.parent_id == unit_id]
    if kids:
        lines.append(f"- child units created: {', '.join(kids)}")
    for e in history:
        if isinstance(e, ev.InterfaceRegistered) and (e.unit_id == unit_id or e.interface.provider == unit_id):
            i = e.interface
            lines.append(f"- interface {i.id!r} registered at {i.path} (provider {titles.get(i.provider, i.provider)})")
        elif isinstance(e, ev.InterfacePublished) and e.unit_id == unit_id:
            ok = "valid" if e.valid else "invalid: " + "; ".join(e.problems)
            lines.append(f"- interface {e.interface_id!r} published at {e.path} ({ok})")
    reports = [e for e in history if isinstance(e, ev.ProgressReported) and e.unit_id == unit_id and not is_marker(e)]
    for e in reports[-3:]:
        lines.append(f"- report_progress (event {e.seq}): {_clip(e.text, 160)}")
    if len(reports) > 3:
        lines.insert(len(lines) - 3, f"- report_progress was called {len(reports)} times; the last three:")
    return "\n".join(lines) or NONE


__all__ = ["NONE", "sutra_facts"]
