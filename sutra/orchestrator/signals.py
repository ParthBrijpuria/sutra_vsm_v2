"""The five algedonic triggers (Q21), detected from events and the projection.

Detection is pure: it returns `SignalSpec`s. The engine turns each into an
`AlgedonicSignalRaised` plus a signal `ApprovalRequested`, and the unit's work (and its
subtree's) waits until the human decides. S3-S4 deadlock is detected by the VSM drivers
(S5 raises it); every other trigger is detected here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta

from sutra.core import events as e
from sutra.core.domain import BudgetBundle
from sutra.core.settings import Settings
from sutra.orchestrator import ledger
from sutra.store.projection import ProjectState, signal_approval_id

GRANT = "grant"
DENY = "deny"
CONTINUE = "continue"
STOP = "stop"
GRANT_REASON = "signal approved"  # the reason on a ReserveDrawn that a granted low-budget signal causes
REPEAT_WINDOW = timedelta(minutes=30)  # a low-budget ask within this long of a grant to the unit is a repeat

# A blocked tool call is first fed back to the agent as the tool's error; most are honest mistakes or
# sandbox false positives the agent works around. The human is asked only when a unit keeps hitting the
# sandbox (counted since the human last decided on one of its policy signals), or when the blocked
# action was clearly dangerous (outbound or destructive).
POLICY_BLOCKS_PER_TURN = 3
POLICY_BLOCKS_PER_UNIT = 5
_WORD = r"(?<![\w/\\.:-])(?:{})(?![\w/\\.-])"  # a command word, not part of a path or a longer name
_OUTBOUND = re.compile(
    r"network path|\b(?:https?|ftp|ssh)://|\bgit\s+push\b|\b(?:npm|pip|twine|cargo)\s+publish\b|"
    + _WORD.format("curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|scp|sftp|ssh|rsync|ftp|netcat|nc|telnet|"
                   "Send-MailMessage|sendmail"), re.IGNORECASE)
_DESTRUCTIVE = re.compile(
    r"\breg\s+delete\b|\bgit\s+(?:reset\s+--hard|clean\s+-\w*f)|\bdd\s+if=|"
    + _WORD.format("rm|rmdir|rd|del|erase|shred|mkfs|format|diskpart|Remove-Item|Clear-Content|Clear-Disk|"
                   "Format-Volume"), re.IGNORECASE)


@dataclass
class SignalSpec:
    unit_id: str | None
    trigger: e.AlgedonicTrigger
    detail: str
    title: str
    options: list[str] = field(default_factory=lambda: [CONTINUE, STOP])
    veto_dispatch: bool = False  # don't wake the drivers for the triggering event


def low_budget(state: ProjectState, unit_id: str, settings: Settings, reason: str = "") -> SignalSpec | None:
    if unit_id in state.low_budget_signalled or unit_id not in state.budgets or unit_id not in state.units:
        return None
    low = ledger.low_budget(state, unit_id, settings.thresholds.low_budget_fraction)
    if not reason and low is None:
        return None
    unit = state.units[unit_id]
    can_grant = unit.parent_id is not None and not ledger.is_zero(state.budgets[unit.parent_id].reserve)
    detail = reason or _low_text(unit.title, low)
    if can_grant:
        detail += f". Grant more from {state.units[unit.parent_id].title}'s reserve?"
        options = [GRANT, DENY]
    elif unit.parent_id is None and (low is None or low.dimension != "cost") and (
            low is not None or "turns" in reason.lower() or "deadline" in reason.lower()):
        # the root, out of turns or time but not money (Q-E12): the human may give it more of both
        grant = root_top_up(state)
        detail += (f". Money is left: grant {grant.turns} more turns and {grant.seconds // 60} more minutes "
                   "(cost stays as set)?")
        # Out of turns or time (a reason), "continue" can't carry on without more: grant or stop only. The
        # engine treats a "continue" on such a signal as the grant (real p-d444fced: it failed the project).
        options = [GRANT, STOP] if reason else [GRANT, CONTINUE, STOP]
    else:
        options = [CONTINUE, STOP]
    if (context := repeat_context(state, unit_id)) is not None:
        # a unit burning through grants (often in rework) is what the human should see: stop comes first
        detail += f" {context}"
        options = [STOP, *(o for o in options if o != STOP)]
    return SignalSpec(unit_id=unit_id, trigger=e.AlgedonicTrigger.LOW_BUDGET, detail=detail,
                      title=f"{unit.title} is low on budget", options=options)


ROOT_TOP_UP_SHARE = 0.25  # a root grant adds this share of the root's first allocation's turns and seconds
ROOT_TOP_UP_REASON = "root low on turns or time: granted"
MIN_TOP_UP_SECONDS = 600


def root_top_up(state: ProjectState) -> BudgetBundle:
    """What a granted root low-budget signal adds: turns and seconds only, never cost (Q-E12)."""
    first = next((x.amount for x in state.history if isinstance(x, e.BudgetAllocated)
                  and x.unit_id == state.project.root_unit_id and x.from_unit_id is None), None)
    b = state.budgets[state.project.root_unit_id]
    base = first or b.allocated
    # A grant always leaves the root able to work: it also covers turns already overspent (a call that ran past
    # the pool), so the same signal never comes straight back. The deadline needs no such care: a grant extends
    # it from now when it has passed (projection._extend_deadline).
    overspent = max(0, b.spent.turns + b.delegated.turns - b.allocated.turns)
    return BudgetBundle(cost_usd=0.0, turns=overspent + max(1, int(base.turns * ROOT_TOP_UP_SHARE)),
                        seconds=max(MIN_TOP_UP_SECONDS, int(base.seconds * ROOT_TOP_UP_SHARE)))


def _low_text(title: str, low: ledger.Low | None) -> str:
    if low is None:
        return f"{title} is low on budget"
    if low.dimension == "cost":
        text = f"{title} has {low.fraction:.0%} of its cost budget left (${low.left:.2f} of ${low.pool:.2f})"
        return text + (f"; its biggest call cost ${low.peak:.2f}" if low.left < low.peak else "")
    text = f"{title} has {int(low.left)} of its {int(low.pool)} turns left ({low.fraction:.0%})"
    return text + (f"; its biggest call took {int(low.peak)} turns" if low.left < low.peak else "")


def _money(b: BudgetBundle) -> str:
    return f"${b.cost_usd:.2f} and {b.turns} turns"


def _ago(seconds: float) -> str:
    return f"{seconds / 60:.0f} min" if seconds >= 90 else f"{seconds:.0f} s"


def repeat_context(state: ProjectState, unit_id: str) -> str | None:
    """For a repeat low-budget ask (a grant to the unit in the last REPEAT_WINDOW): the grants so far and
    their total, the spend since the last one and over what time, and the rework count with the last
    failing criterion. None for a first ask."""
    if not state.history:
        return None
    now = state.history[-1].ts
    grants = [x for x in state.history
              if (isinstance(x, e.ReserveDrawn) and x.reason == GRANT_REASON
                  or isinstance(x, e.BudgetToppedUp) and x.reason == ROOT_TOP_UP_REASON) and x.unit_id == unit_id]
    if not grants or now - grants[-1].ts > REPEAT_WINDOW:
        return None
    last = grants[-1]
    total = sum((g.amount for g in grants), BudgetBundle.zero())
    spent = sum((x.amount for x in state.history
                 if isinstance(x, e.BudgetConsumed) and x.unit_id == unit_id and x.seq > last.seq),
                BudgetBundle.zero())
    parts = [f"Already granted {len(grants)} time{'s' if len(grants) > 1 else ''}, {_money(total)} in all.",
             f"Spent {_money(spent)} in the {_ago((now - last.ts).total_seconds())} since the last grant."]
    failed = [a.result for a in state.audits.get(unit_id, []) if not a.result.passed]
    if failed:
        crit = next((r for r in failed[-1].results if not r.passed), None)
        what = f"{crit.criterion_id}: {crit.evidence[:160]}" if crit else failed[-1].summary[:160]
        parts.append(f"Rework {len(failed)} time{'s' if len(failed) > 1 else ''}; last failing criterion {what}.")
    else:
        parts.append("No rework so far.")
    return " ".join(parts)


def dangerous(tool_name: str, detail: str) -> str | None:
    """"outbound" or "destructive" when a blocked action clearly was, else None."""
    text = f"{tool_name} {detail}"
    if _OUTBOUND.search(text):
        return "outbound"
    if _DESTRUCTIVE.search(text):
        return "destructive"
    return None


def policy_violation(state: ProjectState, ev: e.PolicyViolationBlocked) -> SignalSpec | None:
    """A signal for a blocked tool call (state has `ev` applied), or None while the agent handles it itself.

    Raised when the action was clearly dangerous (outbound or destructive), or when the unit has had
    POLICY_BLOCKS_PER_TURN blocks within its current turn or POLICY_BLOCKS_PER_UNIT in all, counted since
    the human's last decision on one of its policy signals (so "continue" starts the count again).
    Never while one of the unit's policy signals is still pending.
    """
    uid = ev.unit_id
    if state.signal_pending(uid, e.AlgedonicTrigger.POLICY_VIOLATION):
        return None
    since = 0  # blocks count from the human's last decision on one of the unit's policy signals
    for sid, sig in state.signals.items():
        if sig.unit_id == uid and sig.trigger == e.AlgedonicTrigger.POLICY_VIOLATION:
            ap = state.approvals.get(signal_approval_id(sid))
            since = max(since, ap.resolution.seq if ap is not None and ap.resolution is not None else sig.seq)
    # count up to this block: the state may already hold later events
    blocks = [v for v in state.policy_violations if v.unit_id == uid and since < v.seq <= ev.seq]
    turn_start = min((c.seq for c in state.calls_in_flight.values() if c.unit_id == uid and c.seq < ev.seq),
                     default=None)
    in_turn = [v for v in blocks if turn_start is not None and v.seq > turn_start] or blocks[-1:]
    title = state.units[uid].title if uid in state.units else "A unit"
    kind = dangerous(ev.tool_name, ev.detail)
    if kind is not None:
        why = f"a blocked {kind} action"
    elif len(in_turn) >= POLICY_BLOCKS_PER_TURN:
        why = f"{len(in_turn)} blocked tool calls in one turn"
    elif len(blocks) >= POLICY_BLOCKS_PER_UNIT:
        why = f"{len(blocks)} blocked tool calls"
    else:
        return None
    last = ev.detail if ev.detail.startswith(f"{ev.tool_name}:") else f"{ev.tool_name}: {ev.detail}"
    return SignalSpec(uid, e.AlgedonicTrigger.POLICY_VIOLATION, f"{why}; the last: {last}",
                      f"{title} keeps acting outside the policy" if kind is None
                      else f"{title} tried a {kind} action outside the policy")


def detect(state: ProjectState, ev: e.EventBase, settings: Settings) -> list[SignalSpec]:
    """Signals caused by `ev`, given the state with `ev` already applied."""
    out: list[SignalSpec] = []
    match ev:
        case e.BudgetConsumed(unit_id=uid) if uid:
            if (s := low_budget(state, uid, settings)) is not None:
                out.append(s)
        case e.ReserveDrawn(from_unit_id=parent) | e.BudgetAllocated(from_unit_id=parent) if parent:
            # giving budget to a child (a grant from the reserve, a carve) leaves the parent with less
            if (s := low_budget(state, parent, settings)) is not None:
                out.append(s)
        case e.PolicyViolationBlocked(unit_id=uid, tool_name=tool, detail=detail):
            if (s := policy_violation(state, ev)) is not None:
                out.append(s)
        case e.AuditCompleted(result=result) if not result.passed:
            n = state.audit_failures_in_row.get(result.unit_id, 0)
            if n == settings.thresholds.repeated_audit_failures and result.unit_id in state.units:
                title = state.units[result.unit_id].title
                out.append(SignalSpec(result.unit_id, e.AlgedonicTrigger.REPEATED_AUDIT_FAILURE,
                                      f"Audit failed {n} times in a row: {result.summary}",
                                      f"{title} keeps failing its audit"))
        case e.SplitProposed(unit_id=uid, proposal=proposal) if uid in state.units:
            unit = state.units[uid]
            if unit.depth + 1 > settings.max_depth:
                out.append(SignalSpec(uid, e.AlgedonicTrigger.LIMIT_EXCEEDED,
                                      f"Splitting {unit.title} would go below the depth cap of {settings.max_depth}",
                                      "A split would exceed the depth cap", veto_dispatch=True))
            else:
                total = sum((c.budget for c in proposal.children), BudgetBundle.zero())
                if not ledger.split_fits(state, uid, total):
                    out.append(SignalSpec(uid, e.AlgedonicTrigger.LIMIT_EXCEEDED,
                                          f"The split of {unit.title} needs more budget than it has left",
                                          "Not enough budget to split", veto_dispatch=True))
    return out
