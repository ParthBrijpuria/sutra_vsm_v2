"""Steps, lanes and links of a run, built by code from the event log (docs/observer.md, "Steps").

A pure function of the events (and the unit tree they build): no I/O, deterministic ids, so captions key onto
steps across rebuilds. Steps are built once for the whole project; a canvas level then puts each step in a lane
(or hides it: events of ancestors and other branches don't show at a level).

- A **call step** is one agent call: its events are the unit's events from the call's start up to the next call
  on the unit (`store/calls.py`), minus the events that always stand on their own (below).
- A **code step** is an event (or a burst of events) outside any call window, or an event that must always be
  seen on its own: S2 coordination, signals, approvals, the user's messages, driver failures, rate limits,
  blocked policy actions, project status.
- **Trouble** is forced: red for a signal, a failed audit, a driver failure, a blocked policy action, the project
  failing; amber for rework, a retry (a failed call, DriverRetried), a rate limit, an approval asked. Trouble
  steps are always key.
- **Links** only where the log proves them; anything else is for captions and the ask agent.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from sutra.core import events as e
from sutra.core.domain import ProjectStatus, Role, UnitState
from sutra.observer.context import Flow, Lane, LaneCard, Link, Meter, Step
from sutra.store.calls import unit_calls
from sutra.store.projection import ProjectState

SYSTEM_LANES: tuple[tuple[str, str], ...] = (("s5", "S5"), ("s4", "S4"), ("s3", "S3"), ("s3*", "S3*"), ("s2", "S2"))
ROLE_LABEL = {Role.S5: "S5", Role.S4: "S4", Role.S3: "S3", Role.S3_STAR: "S3*", Role.S2: "S2", Role.LEAF: "Work"}

# Events that are a step of their own, even inside a call window.
S2_TYPES = {"unit_blocked", "unit_unblocked", "interface_published", "interface_registered", "conflict_raised",
            "conflict_resolved", "board_decision_posted", "s2_message_posted"}
YOU_TYPES = {"follow_up_received", "intake_answered", "design_decided", "change_request_queued",
             "change_request_edited", "change_request_withdrawn", "change_request_started", "change_request_completed",
             "approval_requested", "approval_resolved", "algedonic_signal_raised", "attachments_added",
             "project_status_changed", "project_paused", "project_resumed", "project_cancelled", "unit_held",
             "unit_released"}
OWN_STEP_TYPES = S2_TYPES | YOU_TYPES | {
    "unit_state_changed", "reserve_drawn", "budget_topped_up", "driver_failed", "driver_retried",
    "rate_limit_paused", "rate_limit_resumed", "policy_violation_blocked"}
MERGEABLE = {"unit_state_changed", "s2_message_posted", "interface_registered"}  # bursts on one unit merge
NOISE = {"budget_consumed", "agent_call_started", "agent_call_finished"}  # never a code step on their own
KEY_TYPES = {"split_proposed", "split_weighed", "split_decided", "limit_reported", "limit_decided",
             "structure_written", "design_proposed", "design_decided",
             "deliverable_submitted", "audit_completed", "integration_completed", "rework_routed",
             "change_request_queued", "change_request_started", "follow_up_received", "intake_answered",
             "project_status_changed", "run_report_written", "failure_analysed", "deliverable_manifest_written"}
DECISION_TYPES = {"split_weighed", "split_decided", "limit_decided", "rework_routed", "contract_signed", "audit_completed",
                  "board_decision_posted", "conflict_resolved", "design_proposed", "identity_proposed", "analysis_recorded",
                  "follow_up_classified", "change_routed", "contract_reviewed", "child_identity_written"}


# ---------------------------------------------------------------- compact events
def _short(value: Any, limit: int = 300) -> Any:
    if isinstance(value, str):
        return value if len(value) <= limit else value[: limit - 1] + "…"
    if isinstance(value, list):
        return [_short(v, limit) for v in value[:20]]
    if isinstance(value, dict):
        return {k: _short(v, limit) for k, v in list(value.items())[:30]}
    return value


def compact_event(ev: e.EventBase, limit: int = 300) -> dict[str, Any]:
    """The event as a small dict: type, seq, unit, time and its own fields with long text cut."""
    data = ev.model_dump(mode="json", exclude={"project_id"})
    return {k: _short(v, limit) for k, v in data.items() if v not in (None, "", [], {})}


# ---------------------------------------------------------------- titles and trouble
def _unit_title(state: ProjectState, uid: str | None) -> str:
    if uid is None:
        return "Project"
    u = state.units.get(uid)
    return u.title if u else uid


def event_title(state: ProjectState, ev: e.EventBase) -> str:
    t = _unit_title(state, ev.unit_id)
    match ev:
        case e.UnitBlocked(waiting_for=w):
            return f"S2 blocked {t} (waiting for {', '.join(w)})"
        case e.UnitUnblocked():
            return f"S2 unblocked {t}"
        case e.InterfacePublished(interface_id=i, valid=ok):
            return f"{t} published {i}" + ("" if ok else " (invalid)")
        case e.InterfaceRegistered(interface=spec):
            return f"S2 registered interface {spec.id}"
        case e.ConflictRaised(conflict=c):
            return f"Conflict raised: {_short(c.description, 80)}"
        case e.ConflictResolved():
            return "Conflict resolved"
        case e.BoardDecisionPosted(decision=d):
            return f"S2 board decision: {_short(getattr(d, 'text', '') or getattr(d, 'decision', '') or '', 80)}".rstrip(": ")
        case e.S2MessagePosted(topic=topic):
            return f"S2 message on {topic}"
        case e.AlgedonicSignalRaised(trigger=trigger):
            return f"Signal from {t}: {str(trigger).replace('_', ' ')}"
        case e.ApprovalRequested(title=title):
            return f"Approval asked: {title}"
        case e.ApprovalResolved(approved=ok, choice=choice):
            return f"You answered: {choice or ('approve' if ok else 'deny')}"
        case e.FollowUpReceived(text=text):
            return f"You: {_short(text, 80)}"
        case e.IntakeAnswered():
            return "You answered the intake questions"
        case e.DesignDecided(approved=ok, edit_notes=notes):
            return "You approved the design" if ok else ("You asked for a redesign" if notes else "You cancelled")
        case e.ChangeRequestQueued(position=n):
            return f"Change request queued (#{n})"
        case e.ChangeRequestStarted():
            return "Change request started"
        case e.ChangeRequestCompleted():
            return "Change request completed"
        case e.ChangeRequestEdited() | e.ChangeRequestWithdrawn():
            return "Change request " + ("edited" if isinstance(ev, e.ChangeRequestEdited) else "withdrawn")
        case e.AttachmentsAdded(files=files):
            return f"You attached {len(files)} file{'s' if len(files) != 1 else ''}"
        case e.ProjectStatusChanged(status=status, reason=reason):
            return f"Project {status.value}" + (f": {_short(reason, 80)}" if reason else "")
        case e.ProjectPaused() | e.ProjectResumed() | e.ProjectCancelled():
            what = {"project_paused": "paused", "project_resumed": "resumed", "project_cancelled": "cancelled"}[ev.type]
            return f"{t} {what}" if ev.unit_id else f"Project {what}"
        case e.UnitHeld(reason=reason):
            return f"{t} held: {_short(reason, 80)}"
        case e.UnitReleased(by=by):
            return f"{t} released ({by})"
        case e.UnitStateChanged(state=st):
            return f"{t} {st.value}"
        case e.ReserveDrawn(amount=a):
            return f"{t} drew ${a.cost_usd:.2f} from reserve"
        case e.BudgetToppedUp(amount=a):
            return f"Budget topped up: ${a.cost_usd:.2f}, {a.turns} turns"
        case e.DriverFailed(role=role, error=err):
            return f"{ROLE_LABEL.get(role, role)} failed: {_short(err, 80)}"
        case e.DriverRetried(role=role):
            return f"{ROLE_LABEL.get(role, role)} retried"
        case e.RateLimitPaused():
            return "Rate limited: paused"
        case e.RateLimitResumed():
            return "Rate limit over: resumed"
        case e.PolicyViolationBlocked(tool_name=tool):
            return f"Blocked {tool} in {t}"
        case e.UnitCreated(title=title):
            return f"{title} created"
        case e.ContractSigned():
            return f"Contract signed for {t}"
        case e.SplitProposed(proposal=p):
            return f"{t} proposed a split into {len(p.children)}"
        case e.SplitDecided(verdict=v):
            return f"Split of {t}: {'sent back to be corrected' if v.again else v.verdict.value}"
        case e.SplitWeighed(weighing=w):
            return f"Split of {t} compared with one worker: {'split' if w.divide else 'one worker'}"
        case e.LimitReported(limit=limit):
            return f"{t} reported a limit: {limit.kind.value.replace('_', ' ')}"
        case e.LimitDecided(remedy=remedy):
            return f"Limit of {t}: {remedy.value.replace('_', ' ')}"
        case e.StructureWritten(structure=p):
            return f"Structure written: {len(p.children)} units"
        case e.AuditCompleted(result=r):
            return f"Audit of {_unit_title(state, r.unit_id)} · {_audit_line(r)}"
        case e.ReworkRouted(to_unit_id=to):
            return f"Rework routed to {_unit_title(state, to)}"
        case e.RoleSplit(role=role, split=split):
            return f"{ROLE_LABEL.get(role, role)} split its {ev.purpose} into {len(split.parts)} parts, by {split.axis}"
        case e.DeliverableSubmitted():
            return f"{t} submitted its deliverable"
    return ev.type.replace("_", " ").capitalize()


def _audit_line(r) -> str:
    failed = [c for c in r.results if not c.passed]
    total = len(r.results)
    return f"{len(failed)} of {total} failed" if failed or not r.passed else f"{total} of {total} passed"


def event_trouble(ev: e.EventBase) -> str | None:
    match ev:
        case e.AlgedonicSignalRaised() | e.DriverFailed() | e.PolicyViolationBlocked():
            return "red"
        case e.AuditCompleted(result=r) if not r.passed or any(not c.passed for c in r.results):
            return "red"
        case e.ProjectStatusChanged(status=ProjectStatus.FAILED):
            return "red"
        case e.ReworkRouted() | e.DriverRetried() | e.RateLimitPaused() | e.ApprovalRequested():
            return "amber"
        case e.AgentCallFinished(ok=False):
            return "amber"
    return None


def _worst(a: str | None, b: str | None) -> str | None:
    order = {None: 0, "amber": 1, "red": 2}
    return a if order[a] >= order[b] else b


def _is_split_event(ev: e.EventBase) -> bool:
    match ev:
        case e.SplitProposed() | e.StructureWritten() | e.RoleSplit():
            return True
        case e.SplitDecided(verdict=v):
            return v.verdict.value in ("approve", "counter")
        case e.DesignProposed(structure=s):
            return s is not None
    return False


# ---------------------------------------------------------------- building the steps
def build_steps(state: ProjectState) -> list[Step]:
    """Every step of the project, ordered by first seq. No lanes yet (see `flow`)."""
    history = state.history
    by_seq = {ev.seq: ev for ev in history}
    owner: dict[int, str] = {}  # seq -> step_id
    steps: dict[str, Step] = {}
    call_seqs: dict[str, set[int]] = {}
    call_of_event: dict[int, str] = {}  # AgentCallStarted/Finished seq -> their call
    for ev in history:
        if isinstance(ev, (e.AgentCallStarted, e.AgentCallFinished)):
            call_of_event[ev.seq] = ev.call_id

    unit_ids = list(dict.fromkeys(ev.unit_id for ev in history if isinstance(ev, e.AgentCallStarted) and ev.unit_id))
    for uid in unit_ids:
        for c in unit_calls(state, uid):
            sid = f"call:{c.call_id}"
            seqs: list[int] = []
            trouble = "amber" if c.ok is False else None
            split = False
            for seq in range(c.started_seq, c.events_to_seq + 1):
                ev = by_seq.get(seq)
                if ev is None or ev.unit_id != uid or ev.type in OWN_STEP_TYPES:
                    continue
                if seq in call_of_event and call_of_event[seq] != c.call_id:
                    continue  # another call's start or finish (an any-time call running alongside)
                if seq in owner:
                    continue
                seqs.append(seq)
                owner[seq] = sid
                trouble = _worst(trouble, event_trouble(ev))
                split = split or _is_split_event(ev)
            label = ROLE_LABEL.get(c.role, str(c.role))
            title = f"{label} · {c.purpose or 'call'}" + (" (failed)" if c.ok is False else "")
            steps[sid] = Step(step_id=sid, kind="call", call_id=c.call_id, role=c.role.value, unit_id=uid,
                              seq_from=c.started_seq, seq_to=c.events_to_seq, ts_start=c.started_at,
                              ts_end=c.finished_at, title=title, trouble=trouble, is_split=split,
                              event_seqs=seqs, cost_usd=c.cost_usd or 0.0)
            call_seqs[sid] = set(seqs)

    # code steps: own-step events, and bursts of other events outside any call window
    current: Step | None = None
    current_kind = ""
    for ev in history:
        if ev.seq in owner:
            current = None  # a call's event ends a burst
            continue
        if ev.type in NOISE:
            continue
        own = ev.type in OWN_STEP_TYPES
        if own:
            group_key = ev.type if ev.type in MERGEABLE else ""
        else:
            group_key = "org"
        if (current is not None and group_key and current_kind == group_key
                and current.unit_id == ev.unit_id):
            current.event_seqs.append(ev.seq)
            current.seq_to = ev.seq
            current.ts_end = ev.ts
            current.trouble = _worst(current.trouble, event_trouble(ev))
            current.is_split = current.is_split or _is_split_event(ev)
            owner[ev.seq] = current.step_id
            continue
        sid = f"ev:{ev.seq}"
        role = ev.role.value if isinstance(ev, (e.DriverFailed, e.DriverRetried)) else None
        step = Step(step_id=sid, kind="code", role=role, unit_id=ev.unit_id, seq_from=ev.seq, seq_to=ev.seq,
                    ts_start=ev.ts, ts_end=ev.ts, title=event_title(state, ev), trouble=event_trouble(ev),
                    is_split=_is_split_event(ev), event_seqs=[ev.seq])
        steps[sid] = step
        owner[ev.seq] = sid
        current, current_kind = (step, group_key) if group_key else (None, "")

    for s in steps.values():
        events = [by_seq[q] for q in s.event_seqs]
        if s.trouble is not None or any(x.type in KEY_TYPES for x in events) or s.is_split:
            s.importance = "key"
        if s.kind == "code" and len(events) > 1:  # a burst: title it by its most telling event
            telling = next((x for x in events if x.type in KEY_TYPES or event_trouble(x)), events[0])
            s.title = event_title(state, telling) + (f" (+{len(events) - 1})" if len(events) > 1 else "")
    return sorted(steps.values(), key=lambda s: (s.seq_from, s.step_id))


# ---------------------------------------------------------------- lanes at a level
def _children(state: ProjectState, uid: str) -> list[str]:
    return [u.id for u in state.units.values() if u.parent_id == uid]


def _subtree_owner(state: ProjectState, uid: str | None, level: str) -> str | None:
    """The direct child of `level` whose subtree holds `uid`; `level` itself; or None (not below the level)."""
    while uid is not None:
        if uid == level:
            return level
        u = state.units.get(uid)
        if u is None:
            return None
        if u.parent_id == level:
            return uid
        uid = u.parent_id
    return None


def lane_of(state: ProjectState, step: Step, events: list[e.EventBase], level: str) -> str | None:
    root = state.project.root_unit_id if state.project else None
    uid = step.unit_id
    if uid is None:  # project-wide (status, rate limits): shown at the root level
        return "you" if level == root else None
    owner = _subtree_owner(state, uid, level)
    if owner is None:
        return None
    if owner != level:
        return f"unit:{owner}"
    if step.kind == "call":
        return "work" if step.role == Role.LEAF.value else step.role
    first = events[0] if events else None
    t = first.type if first else ""
    if t in S2_TYPES:
        return "s2"
    if t in YOU_TYPES:
        return "you"
    if step.role:
        return "work" if step.role == Role.LEAF.value else step.role
    if t in ("audit_completed",):
        return "s3*"
    if t in ("analysis_recorded",):
        return "s4"
    if t in ("identity_proposed", "intake_questions_asked", "project_created"):
        return "s5"
    if t in ("deliverable_submitted", "progress_reported", "limit_reported", "deliverable_manifest_written"):
        return "work"
    return "s3"


def flow(state: ProjectState, level: str | None = None, *, captions: Mapping[str, tuple[str, str]] | None = None,
         cards: Mapping[str, str] | None = None, steps: list[Step] | None = None, meter: Meter | None = None,
         captioned_through_seq: int = 0) -> Flow:
    """The lanes, steps and links at one canvas level. `captions`: step_id -> (importance, caption);
    `cards`: lane_key -> line."""
    root = state.project.root_unit_id if state.project else None
    level = level or root or ""
    if level not in state.units:
        raise KeyError(f"unknown unit {level}")
    captions = captions or {}
    cards = cards or {}
    all_steps = steps if steps is not None else build_steps(state)
    by_seq = {ev.seq: ev for ev in state.history}

    placed: list[Step] = []
    for s in all_steps:
        events = [by_seq[q] for q in s.event_seqs if q in by_seq]
        lane = lane_of(state, s, events, level)
        if lane is None:
            continue
        s = s.model_copy(update={"lane_id": lane})
        if s.step_id in captions:
            importance, caption = captions[s.step_id]
            s.caption = caption
            s.importance = "key" if s.trouble is not None or s.is_split else importance  # trouble is never hidden
        placed.append(s)

    kids = sorted(_children(state, level), key=lambda u: (state.units[u].depth, u))
    created = {ev.unit_id: ev.seq for ev in state.history if isinstance(ev, e.UnitCreated)}
    kids.sort(key=lambda u: created.get(u, 0))
    lanes = [Lane(lane_id="you", kind="you", title="You")]
    lanes += [Lane(lane_id=lid, kind="system", role=lid, title=title) for lid, title in SYSTEM_LANES]
    lanes += [Lane(lane_id=f"unit:{u}", kind="unit", unit_id=u, title=state.units[u].title) for u in kids]
    if not kids or any(s.lane_id == "work" for s in placed):
        lanes.append(Lane(lane_id="work", kind="work", unit_id=level, title="Work"))
    for lane in lanes:
        lane.card = LaneCard(line=cards.get(lane.key(level)), stats=lane_stats(state, level, lane, placed, by_seq))

    visible = {s.step_id for s in placed}
    links = [ln for ln in build_links(state, all_steps) if ln.from_step in visible and ln.to_step in visible]
    return Flow(level_unit_id=level, lanes=lanes, steps=placed, links=links, meter=meter or Meter(),
                captioned_through_seq=captioned_through_seq, last_seq=state.last_seq)


# ---------------------------------------------------------------- lane cards (code half)
def _subtree(state: ProjectState, uid: str) -> set[str]:
    out, todo = set(), [uid]
    while todo:
        u = todo.pop()
        out.add(u)
        todo += _children(state, u)
    return out


def lane_stats(state: ProjectState, level: str, lane: Lane, placed: list[Step],
               by_seq: Mapping[int, e.EventBase]) -> dict[str, Any]:
    mine = [s for s in placed if s.lane_id == lane.lane_id]
    if lane.kind in ("unit", "work"):
        uid = lane.unit_id or level
        units = _subtree(state, uid) if lane.kind == "unit" else {level}
        spent_cost, spent_turns = 0.0, 0
        files: set[str] = set()
        passed = failed = rework = 0
        for ev in state.history:
            if isinstance(ev, e.BudgetConsumed) and ev.unit_id in units and (lane.kind == "unit" or ev.role == Role.LEAF):
                spent_cost += ev.amount.cost_usd
                spent_turns += ev.amount.turns
            elif isinstance(ev, e.DeliverableSubmitted) and ev.unit_id == uid:
                files = set(ev.paths)  # the latest submission
            elif isinstance(ev, e.AuditCompleted) and ev.result.unit_id == uid:
                if ev.result.passed:
                    passed += 1
                else:
                    failed += 1
            elif isinstance(ev, e.ReworkRouted) and ev.to_unit_id == uid:
                rework += 1
        stats: dict[str, Any] = {"files_delivered": len(files), "cost_usd": round(spent_cost, 4),
                                 "turns": spent_turns, "audits_passed": passed, "audits_failed": failed,
                                 "rework": rework}
        if lane.kind == "unit":
            u = state.units.get(uid)
            stats["state"] = u.state.value if u and isinstance(u.state, UnitState) else None
            stats["split"] = len(_children(state, uid))
        return stats
    calls = [s for s in mine if s.kind == "call"]
    decisions = sum(1 for s in mine for q in s.event_seqs if q in by_seq and by_seq[q].type in DECISION_TYPES)
    stats = {"calls": len(calls), "cost_usd": round(sum(s.cost_usd for s in calls), 4), "decisions": decisions}
    if lane.kind == "you":
        stats = {"messages": sum(1 for s in mine for q in s.event_seqs if q in by_seq and by_seq[q].type in (
            "follow_up_received", "intake_answered", "design_decided", "attachments_added")),
            "approvals": sum(1 for s in mine for q in s.event_seqs if q in by_seq and by_seq[q].type == "approval_resolved")}
    return stats


# ---------------------------------------------------------------- links (proven by the log only)
def build_links(state: ProjectState, steps: Iterable[Step]) -> list[Link]:
    step_of: dict[int, str] = {}
    first_call: dict[str, list[tuple[int, str]]] = defaultdict(list)  # unit -> [(started seq, step)]
    for s in steps:
        for q in s.event_seqs:
            step_of[q] = s.step_id
        if s.kind == "call" and s.unit_id:
            first_call[s.unit_id].append((s.seq_from, s.step_id))
    for v in first_call.values():
        v.sort()

    out: list[Link] = []
    seen: set[tuple[str, str, str]] = set()

    def link(a_seq: int | None, b: str | None, kind: str, *, b_is_step: bool = False) -> None:
        if a_seq is None or b is None:
            return
        fa = step_of.get(a_seq)
        fb = b if b_is_step else step_of.get(int(b))
        if fa is None or fb is None or fa == fb or (fa, fb, kind) in seen:
            return
        seen.add((fa, fb, kind))
        out.append(Link(from_step=fa, to_step=fb, kind=kind))

    def next_call(uid: str | None, after: int) -> str | None:
        return next((sid for seq, sid in first_call.get(uid or "", []) if seq > after), None)

    history = state.history
    blocked_on: dict[str, list[str]] = {}  # unit -> interfaces it waits for
    published: dict[str, int] = {}  # interface id -> seq of its latest publish
    approvals: dict[str, int] = {}
    signals: dict[str, int] = {}
    proposals: dict[str, int] = {}
    limits: dict[str, int] = {}
    review_requests: dict[int, int] = {}
    chains: dict[tuple[str, str], int] = {}  # (id kind, id) -> seq of the latest event with it

    for ev in history:
        q = ev.seq
        match ev:
            case e.ReworkRouted(to_unit_id=to):
                link(q, next_call(to, q), "rework", b_is_step=True)
            case e.UnitBlocked(waiting_for=w):
                blocked_on[ev.unit_id or ""] = list(w)
            case e.InterfacePublished(interface_id=i):
                published[i] = q
            case e.UnitUnblocked():
                for i in blocked_on.pop(ev.unit_id or "", []):
                    if i in published:
                        link(published[i], str(q), "unblock")
            case e.ContractSigned():
                link(q, next_call(ev.unit_id, q), "contract", b_is_step=True)
            case e.ChildIdentityWritten():
                link(q, next_call(ev.unit_id, q), "identity", b_is_step=True)
            case e.SplitProposed():
                proposals[ev.unit_id or ""] = q
            case e.SplitDecided():
                if (p := proposals.pop(ev.unit_id or "", None)) is not None:
                    link(p, str(q), "split")
            case e.LimitReported(report_id=rid):
                limits[rid] = q
            case e.LimitDecided(report_id=rid):
                link(limits.get(rid), str(q), "limit")
            case e.AlgedonicSignalRaised(signal_id=sid):
                signals[sid] = q
            case e.ApprovalRequested(approval_id=aid, signal_id=sid):
                approvals[aid] = q
                sid = sid or (aid.removeprefix("ap-") if aid.startswith("ap-") else None)
                if sid in signals:
                    link(signals[sid], str(q), "signal")
            case e.ApprovalResolved(approval_id=aid):
                if aid in approvals:
                    link(approvals[aid], str(q), "approval")
            case e.ContractReviewRequested():
                review_requests[q] = q
            case e.ContractReviewed(request_seq=r):
                if r in review_requests:
                    link(r, str(q), "review")
            case e.DriverFailed(trigger_seq=t):
                link(t, str(q), "failure")
            case e.DriverRetried(failure_seq=f):
                link(f, str(q), "retry")
        for kind in ("follow_up_id", "change_request_id", "conflict_id"):
            value = getattr(ev, kind, None)
            if kind == "conflict_id" and isinstance(ev, e.ConflictRaised):
                value = ev.conflict.id
            if isinstance(value, str) and value:
                key = (kind, value)
                if key in chains:
                    link(chains[key], str(q), kind.removesuffix("_id").replace("_", "-"))
                chains[key] = q
    return out
