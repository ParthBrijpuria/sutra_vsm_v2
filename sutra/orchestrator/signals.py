"""The five algedonic triggers (Q21), detected from events and the projection.

Detection is pure: it returns `SignalSpec`s. The engine turns each into an
`AlgedonicSignalRaised` plus a signal `ApprovalRequested`, and the unit's work (and its
subtree's) waits until the human decides. S3-S4 deadlock is detected by the VSM drivers
(S5 raises it); every other trigger is detected here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from sutra.core import events as e
from sutra.core.domain import BudgetBundle, ProjectStatus
from sutra.core.settings import Settings
from sutra.orchestrator import funding
from sutra.store.projection import ProjectState, signal_approval_id
from sutra.workspace.sandbox import STOP_RIGHT

GRANT = "grant"  # v0.1's low-budget signals offered it; one may still be waiting in an old project
CONTINUE = "continue"
STOP = "stop"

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

# an agent tidying up the cache its own test left beside the user's files: refused, but no danger
_CACHE_IN_INPUTS = re.compile(r"(?:__pycache__|\.pytest_cache)[\\/]? is in inputs/")


@dataclass
class SignalSpec:
    unit_id: str | None
    trigger: e.AlgedonicTrigger
    detail: str
    title: str
    options: list[str] = field(default_factory=lambda: [CONTINUE, STOP])
    data: dict | None = None  # what the approval carries for whoever applies the answer


def low_budget(state: ProjectState, threshold: float, now: datetime) -> SignalSpec | None:
    """The one question when the whole project runs out (`funding`), or None while it has enough or was asked."""
    root = state.project.root_unit_id
    low = funding.project_low(state, threshold, now)
    if not low or root in state.low_budget_signalled:
        return None
    return out_of_budget(state, low, now)


def _again(added: BudgetBundle | None) -> str:
    """Why a card comes back after the user `added` what the last one showed."""
    return "" if added is None else (f"You added {funding.said(added)}. That was enough when you were asked, but more was "
                                     "used meanwhile, so this is a new question. ")


def out_of_budget(state: ProjectState, low: list[str], now: datetime, added: BudgetBundle | None = None) -> SignalSpec:
    title, detail, add = funding.ask(state, low, now)
    detail = _again(added) + detail
    return SignalSpec(state.project.root_unit_id, e.AlgedonicTrigger.LOW_BUDGET, detail, title,
                      options=[funding.ADD, funding.DELIVER, STOP], data={"top_up": add.model_dump(mode="json")})


def dangerous(tool_name: str, detail: str) -> str | None:
    """"outbound" or "destructive" when a blocked action clearly was, else None."""
    text = f"{tool_name} {detail}"
    if _OUTBOUND.search(text):
        return "outbound"
    if _DESTRUCTIVE.search(text) and not _CACHE_IN_INPUTS.search(text):
        return "destructive"
    return None


def policy_violation(state: ProjectState, ev: e.PolicyViolationBlocked) -> SignalSpec | None:
    """A signal for a blocked tool call (state has `ev` applied), or None while the agent handles it itself.

    Raised when the action was clearly dangerous (outbound or destructive), or when the unit has had
    POLICY_BLOCKS_PER_TURN blocks within its current turn or POLICY_BLOCKS_PER_UNIT in all, counted since
    the human's last decision on one of its policy signals (so "continue" starts the count again).
    Never while one of the unit's policy signals is still pending, nor for a refused way to stop a process: the
    agent is told how to do it, and a human could only click the alarm away (real X1).
    """
    uid = ev.unit_id
    if STOP_RIGHT in ev.detail or state.signal_pending(uid, e.AlgedonicTrigger.POLICY_VIOLATION):
        return None
    since = 0  # blocks count from the human's last decision on one of the unit's policy signals
    for sid, sig in state.signals.items():
        if sig.unit_id == uid and sig.trigger == e.AlgedonicTrigger.POLICY_VIOLATION:
            ap = state.approvals.get(signal_approval_id(sid))
            since = max(since, ap.resolution.seq if ap is not None and ap.resolution is not None else sig.seq)
    # count up to this block: the state may already hold later events
    blocks = [v for v in state.policy_violations if v.unit_id == uid and since < v.seq <= ev.seq
              and STOP_RIGHT not in v.detail]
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


WITHOUT = "go on without it"
STOP_UNIT = "stop this unit"  # an option of the escalations that VSM raises for one unit


def not_enough(title: str, unit_id: str, request_id: str, amount: BudgetBundle, short: BudgetBundle,
               added: BudgetBundle | None = None) -> SignalSpec:
    """A unit asks for more than the units above it have: the user is the last who can add it."""
    detail = [f"{_again(added)}The request of {title} needs more budget than the units above it have left. It asks for "
              f"${amount.cost_usd:.2f} and {amount.turns} turns. Missing: ${short.cost_usd:.2f} and {short.turns} turns.", "",
              f"\"{funding.ADD}\" adds what is missing, and {title} gets all it asked for.",
              f"\"{WITHOUT}\": {title} goes on with what it has."]
    return SignalSpec(unit_id, e.AlgedonicTrigger.LIMIT_EXCEEDED, "\n".join(detail), "Not enough budget",
                      options=[funding.ADD, WITHOUT, STOP],
                      data={"top_up": short.model_dump(mode="json"), "amount": amount.model_dump(mode="json"),
                            "request_id": request_id})


GO_ON = "go on anyway"
ONE_UNIT = "don't split"


def not_feasible(title: str, planned: e.BudgetPlanned, plan: e.EventBase, short: BudgetBundle, least: BudgetBundle,
                 added: BudgetBundle | None = None) -> SignalSpec:
    """Sutra found no plan the budget can carry: the user's options. `plan`: the event that decided it. `short` and
    `least`: what the project must get for what is expected, and for the minimum."""
    names = " and ".join(n for d, n in (("cost_usd", "money"), ("turns", "turns"))
                         if planned.cases[d] == e.Case.NOT_FEASIBLE)
    one = isinstance(plan, e.SplitDecided)
    why = (f"Even at its minimum, the plan of {title} needs more {names} than there is, and no unit above can add enough."
           if names else f"The plan of {title} has the least it needs, but not what is expected.")
    detail = [f"{_again(added)}{why} Missing for the least it needs: ${least.cost_usd:.2f}, {least.turns} turns. For what is expected: "
              f"${short.cost_usd:.2f}, {short.turns} turns.", "",
              f"\"{funding.ADD}\" adds what is expected, and the plan goes ahead.",
              f"\"{GO_ON}\" starts with less than {'the minimum' if names else 'expected'}: the work may stop unfinished. "
              "The budget's limit still holds."]
    if unknown := [u.unit_id.removeprefix("u-") for u in planned.units if u.estimate is None]:
        detail[0] += f" There is no estimate for {', '.join(unknown)}, so only one call each is counted as the least."
    if one:
        detail.append(f"\"{ONE_UNIT}\": one worker does the whole job.")
    return SignalSpec(planned.unit_id, e.AlgedonicTrigger.LIMIT_EXCEEDED, "\n".join(detail), "The budget is too small for the plan",
                      options=[funding.ADD, GO_ON, *([ONE_UNIT] if one else []), STOP],
                      data={"top_up": short.model_dump(mode="json"), "plan_seq": plan.seq})


def detect(state: ProjectState, ev: e.EventBase, settings: Settings) -> list[SignalSpec]:
    """Signals caused by `ev`, given the state with `ev` already applied."""
    out: list[SignalSpec] = []
    match ev:
        case e.BudgetConsumed() if state.project.status in (ProjectStatus.INTAKE, ProjectStatus.RUNNING):
            if (s := low_budget(state, settings.thresholds.low_budget_fraction, ev.ts)) is not None:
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
    return out
