"""Facts about a project, read from its event log: for answering questions (Q57), failure
analysis (Q63) and the run report (Q45). Everything here is derived from events only."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from sutra.core import events as ev
from sutra.core.documents import IdentityStatement, SplitProposal
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitKind
from sutra.vsm.history import Tree


@dataclass
class Facts:
    goal: str = ""
    status: ProjectStatus = ProjectStatus.INTAKE
    status_reason: str = ""
    identity: IdentityStatement | None = None
    tree: Tree = field(default_factory=Tree)
    first_structure: SplitProposal | None = None  # how the root was divided at the start, with the design
    splits: list[tuple[ev.SplitProposed, ev.SplitDecided | None]] = field(default_factory=list)
    decisions: dict[str, list[tuple[str, str, str]]] = field(default_factory=lambda: defaultdict(list))
    replaced: set[str] = field(default_factory=set)
    conflicts: list[tuple[ev.ConflictRaised, ev.ConflictResolved | None]] = field(default_factory=list)
    audits: list[ev.AuditCompleted] = field(default_factory=list)
    reworks: list[ev.ReworkRouted] = field(default_factory=list)
    deliveries: dict[str, ev.DeliverableSubmitted] = field(default_factory=dict)
    signals: list[ev.AlgedonicSignalRaised] = field(default_factory=list)
    spent: dict[str, BudgetBundle] = field(default_factory=lambda: defaultdict(BudgetBundle.zero))
    allocated: dict[str, BudgetBundle] = field(default_factory=lambda: defaultdict(BudgetBundle.zero))
    change_requests: dict[str, dict] = field(default_factory=dict)
    questions: list[tuple[str, str]] = field(default_factory=list)
    manifest: ev.DeliverableManifestWritten | None = None
    errors: list[str] = field(default_factory=list)

    def title(self, unit_id: str | None) -> str:
        if unit_id and unit_id in self.tree.units:
            return f"{self.tree.units[unit_id].title} [{unit_id}]"
        return unit_id or "project"


def collect(history: Iterable[ev.EventBase]) -> Facts:
    f = Facts()
    pending_splits: dict[str, int] = {}
    open_conflicts: dict[str, int] = {}
    follow_ups: dict[str, str] = {}
    designed: SplitProposal | None = None
    for e in history:
        f.tree.apply(e)
        match e:
            case ev.ProjectCreated():
                f.goal = e.goal
            case ev.ProjectStatusChanged():
                f.status, f.status_reason = e.status, e.reason
            case ev.IdentityProposed():
                f.identity = e.identity
            case ev.DesignProposed() | ev.StructureWritten():  # the user's own structure replaces the design's
                designed = e.structure
            case ev.UnitKindChanged(kind=UnitKind.VIABLE) if e.unit_id == f.tree.root_id and designed is not None and (
                    not f.splits):
                f.first_structure, designed = designed, None
            case ev.SplitProposed():
                pending_splits[e.unit_id] = len(f.splits)
                f.splits.append((e, None))
            case ev.SplitDecided() if e.unit_id in pending_splits:
                i = pending_splits.pop(e.unit_id)
                f.splits[i] = (f.splits[i][0], e)
            case ev.BoardDecisionPosted():
                f.decisions[e.board_of].append((e.decision.id, e.decision.text, e.decision.tag))
            case ev.ConflictRaised():
                open_conflicts[e.conflict.id] = len(f.conflicts)
                f.conflicts.append((e, None))
            case ev.ConflictResolved() if e.conflict_id in open_conflicts:
                i = open_conflicts[e.conflict_id]
                f.conflicts[i] = (f.conflicts[i][0], e)
                f.replaced.update(e.replaces)
                if not e.escalated_to_s3:
                    open_conflicts.pop(e.conflict_id)
            case ev.AuditCompleted():
                f.audits.append(e)
            case ev.ReworkRouted():
                f.reworks.append(e)
            case ev.DeliverableSubmitted() if e.unit_id:
                f.deliveries[e.unit_id] = e
            case ev.AlgedonicSignalRaised():
                f.signals.append(e)
            case ev.BudgetConsumed() if e.unit_id:
                f.spent[e.unit_id] = f.spent[e.unit_id] + e.amount
            case ev.BudgetAllocated() if e.unit_id:
                f.allocated[e.unit_id] = f.allocated[e.unit_id] + e.amount
            case ev.ReserveDrawn() if e.unit_id:
                f.allocated[e.unit_id] = f.allocated[e.unit_id] + e.amount
            case ev.BudgetToppedUp() if e.unit_id:
                f.allocated[e.unit_id] = f.allocated[e.unit_id] + e.amount
            case ev.FollowUpReceived():
                follow_ups[e.follow_up_id] = e.text
            case ev.QuestionAnswered():
                f.questions.append((follow_ups.get(e.follow_up_id, ""), e.answer))
            case ev.ChangeRequestQueued():
                f.change_requests[e.change_request_id] = {"text": e.text, "status": "queued", "routes": []}
            case ev.ChangeRequestEdited() if e.change_request_id in f.change_requests:
                f.change_requests[e.change_request_id]["text"] = e.text
            case ev.ChangeRequestWithdrawn() if e.change_request_id in f.change_requests:
                f.change_requests[e.change_request_id]["status"] = "withdrawn"
            case ev.ChangeRequestStarted() if e.change_request_id in f.change_requests:
                f.change_requests[e.change_request_id]["status"] = "running"
            case ev.ChangeRouted() if e.change_request_id in f.change_requests:
                f.change_requests[e.change_request_id]["routes"].append(e.route)
            case ev.ChangeRequestCompleted() if e.change_request_id in f.change_requests:
                f.change_requests[e.change_request_id]["status"] = "completed"
            case ev.DeliverableManifestWritten():
                f.manifest = e
            case ev.AgentCallFinished(ok=False):
                f.errors.append(f"{f.title(e.unit_id)} {e.role.value}: {e.error}")
            case _:
                pass
    return f


def _money(b: BudgetBundle) -> str:
    return f"${b.cost_usd:.2f} / {b.turns} turns"


def tree_lines(f: Facts) -> list[str]:
    lines: list[str] = []

    def walk(uid: str, indent: int) -> None:
        u = f.tree.units[uid]
        ticks = " ".join(f"{'✓' if ok else '✗'}{lvl.value}" for lvl, ok in u.checks.items())
        lines.append(f"{'  ' * indent}- {u.title} [{u.id}] {u.kind.value}, {u.state.value}"
                     f"{' ' + ticks if ticks else ''}: {u.goal or '(no contract)'}"
                     f" (spent {_money(f.spent[uid])} of {_money(f.allocated[uid])})")
        for c in sorted(f.tree.children(uid), key=lambda r: r.id):
            walk(c.id, indent + 1)

    if f.tree.root_id:
        walk(f.tree.root_id, 0)
    return lines


def project_summary(history: Iterable[ev.EventBase], *, max_items: int = 15) -> str:
    """Compact text for prompts (follow-up answers, failure analysis)."""
    f = collect(history)
    out = [f"Goal: {f.goal}", f"Status: {f.status.value}" + (f" ({f.status_reason})" if f.status_reason else "")]
    if f.identity:
        out.append(f"Identity: {f.identity.statement}")
    out.append("Organisation:\n" + ("\n".join(tree_lines(f)) or "(no units)"))
    decisions = [f"- {txt} (on {f.title(board)}{', replaced' if did in f.replaced else ''})"
                 for board, items in f.decisions.items() for did, txt, _ in items]
    if decisions:
        out.append("Decisions:\n" + "\n".join(decisions[-max_items:]))
    if f.first_structure:
        out.append(f"First structure: {', '.join(c.title for c in f.first_structure.children)} "
                   f"({f.first_structure.reason})")
    if f.splits:
        out.append("Splits:\n" + "\n".join(
            f"- {f.title(p.unit_id)} proposed {len(p.proposal.children)} units ({p.proposal.reason}): "
            + (f"{'sent back' if d.verdict.again else d.verdict.verdict.value}: {d.verdict.reason}" if d else "pending")
            for p, d in f.splits[-max_items:]))
    if f.conflicts:
        out.append("Conflicts:\n" + "\n".join(
            f"- {r.conflict.description}: " + (r2.resolution if r2 else "open") for r, r2 in f.conflicts[-max_items:]))
    failed = [a for a in f.audits if not a.result.passed]
    if failed:
        out.append("Failed audits:\n" + "\n".join(f"- {f.title(a.result.unit_id)}: {a.result.summary}"
                                                  for a in failed[-max_items:]))
    if f.reworks:
        out.append("Rework:\n" + "\n".join(f"- {f.title(r.from_unit_id)} -> {f.title(r.to_unit_id)}: {r.reason}"
                                           for r in f.reworks[-max_items:]))
    if f.deliveries:
        out.append("Latest deliverables:\n" + "\n".join(
            f"- {f.title(uid)}: {d.summary}" + (f" ({', '.join(d.paths)})" if d.paths else "")
            for uid, d in f.deliveries.items()))
    if f.signals:
        out.append("Algedonic signals:\n" + "\n".join(f"- {f.title(s.unit_id)} {s.trigger.value}: {s.detail}"
                                                      for s in f.signals[-max_items:]))
    if f.change_requests:
        out.append("Change requests:\n" + "\n".join(f"- [{cid}] {c['status']}: {c['text']}"
                                                    for cid, c in f.change_requests.items()))
    if f.errors:
        out.append("Failed agent calls:\n" + "\n".join(f"- {x}" for x in f.errors[-max_items:]))
    return "\n\n".join(out)
