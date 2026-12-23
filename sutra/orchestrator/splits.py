"""Applying a split: turning an approved proposal into child units (Q8, Q10, Q26, Q64).

Used for an approved (or countered) split, for the approved intake design (the root's first
structure is a SplitProposal) and for a change request routed to a new child. The engine
creates, for each proposed child: the unit, its budget (`core/allocation.plan` says how much),
its contract, and the interfaces between the children, with proposal keys rewritten to unit
ids. The result still goes through the guards (depth cap, budget, policy narrowing).

The proposal is applied as a model or the propose_split tool wrote it, so the engine makes it
well-formed while applying it: each interface is published at `<parent folder>/_interfaces/<id>/
<file>` (ADR 0002; only the file name of the proposed path is kept), providers and consumers may name
a child by key, title or `child:<title>` and are rewritten to unit ids, and each child's contract
lists the interfaces it provides and consumes. Applying an already normalised proposal changes
nothing.

Child identity: until S5 writes one, a child starts with its parent's policy narrowed to its
goal (which trivially narrows the parent's).
"""

from __future__ import annotations

import posixpath
import re
from datetime import datetime

from sutra.core import events as e
from sutra.core.allocation import plan, why
from sutra.core.documents import (
    Contract, InterfaceSpec, Policy, PolicyLayerKind, ProposedChild, ResourceEstimate, SplitProposal,
)
from sutra.core.domain import BudgetBundle, Role, UnitKind, UnitState
from sutra.store.projection import ProjectState


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def child_unit_id(key: str, taken: set[str]) -> str:
    slug = _slug(key) or "unit"
    uid, n = f"u-{slug}", 1
    while uid in taken:
        n += 1
        uid = f"u-{slug}-{n}"
    taken.add(uid)
    return uid


def child_policy(parent: Policy, goal: str) -> Policy:
    return parent.model_copy(update={"kind": PolicyLayerKind.CHILD_IDENTITY, "scope": goal}, deep=True)


def plan_children(children: list[ProposedChild], taken: set[str]
                  ) -> tuple[list[tuple[ProposedChild, str]], dict[str, str]]:
    """Unit ids for the proposed children, and the map from every name a proposal may use for a
    child (key, title, their slugs) to its unit id. A key wins over another child's title."""
    planned = [(child, child_unit_id(child.key or child.title, taken)) for child in children]
    names: dict[str, str] = {}
    for child, uid in planned:
        for name in (child.title, _slug(child.title)):
            names.setdefault(name, uid)
    for child, uid in planned:
        if child.key:
            names[child.key] = uid
            names[_slug(child.key)] = uid
    return planned, names


def child_events(state: ProjectState, parent_id: str, children: list[ProposedChild], ts: datetime,
                 taken: set[str], interfaces: list[InterfaceSpec] | None = None,
                 planned: list[tuple[ProposedChild, str]] | None = None, *, by: tuple[str, Role], reason: str,
                 fallback: float, extra: BudgetBundle | None = None, own_work: ResourceEstimate | None = None,
                 notes: str = "",
                 ) -> tuple[list[e.EventBase], dict[str, str]]:
    """BudgetPlanned, then UnitCreated + EstimateRecorded (when it has one: `by` a unit's role, for `reason`) +
    BudgetAllocated + ContractSigned per child. Returns the events and the names map (see `plan_children`).
    `interfaces`, already naming unit ids, fill in each contract's provides and consumes. `extra`: what the parent gets
    for this first. Without its own estimate it keeps `fallback` of what it has. `notes` go into every contract."""
    pid = state.project.id
    parent = state.units[parent_id]
    names: dict[str, str] = {}
    if planned is None:
        planned, names = plan_children(children, taken)
    kids: dict[str, ProposedChild] = {}
    for child, uid in planned:
        provides, consumes = list(child.provides), list(child.consumes)
        for spec in interfaces or []:
            if spec.provider == uid and spec.id not in provides:
                provides.append(spec.id)
            if uid in spec.consumers and spec.id not in consumes:
                consumes.append(spec.id)
        kids[uid] = child.model_copy(update={"provides": provides, "consumes": consumes})
    grants = plan(state.history, parent_id, state.budgets[parent_id].remaining + (extra or BudgetBundle.zero()), kids,
                  own_work, fallback=fallback,
                  running=[k for k in state.children.get(parent_id, []) if state.units[k].state == UnitState.WORKING])
    out: list[e.EventBase] = [e.BudgetPlanned(
        ts=ts, project_id=pid, unit_id=parent_id, **grants.amounts,
        units=[e.PlannedUnit(unit_id=uid, estimate=c.estimate, grant=grants.grants[uid],
                             reason=why(c.estimate, grants.grants[uid])) for uid, c in kids.items()])]
    for uid, child in kids.items():
        budget = grants.grants[uid].model_copy(update={"seconds": child.budget.seconds})
        out.append(e.UnitCreated(ts=ts, project_id=pid, unit_id=uid, parent_id=parent_id, depth=parent.depth + 1,
                                 title=child.title, path=f"{parent.path}/{uid}",
                                 policy=child_policy(state.policies[parent_id], child.goal)))
        if child.estimate is not None:
            out.append(e.EstimateRecorded(ts=ts, project_id=pid, unit_id=uid, estimate=child.estimate, by_unit_id=by[0],
                                          by_role=by[1], reason=reason))
        out.append(e.BudgetAllocated(ts=ts, project_id=pid, unit_id=uid, from_unit_id=parent_id, amount=budget,
                                     reserve=BudgetBundle.zero()))
        out.append(e.ContractSigned(ts=ts, project_id=pid, unit_id=uid, contract=Contract(
            id=f"k-{uid}", unit_id=uid, goal=child.goal, reader=child.reader, acceptance=child.acceptance, budget=budget,
            provides=list(child.provides), consumes=list(child.consumes), inputs=list(child.inputs), notes=notes)))
    return out, names


def first_notes(state: ProjectState, unit_id: str) -> str:
    """What the plans above a unit settled, as its first contract has it. That holds for its own parts too."""
    return next((x.contract.notes for x in state.history if isinstance(x, e.ContractSigned) and x.unit_id == unit_id), "")


def split_events(state: ProjectState, proposal: SplitProposal, ts: datetime, by: tuple[str, Role] | None = None, *,
                 fallback: float, extra: BudgetBundle | None = None) -> list[e.EventBase]:
    """`by`: whose plan this is, when it isn't the splitting unit's own S3."""
    parent_id = proposal.unit_id
    by = by or (parent_id, Role.S3)
    taken = set(state.units)
    out: list[e.EventBase] = []
    if state.units[parent_id].kind != UnitKind.VIABLE:
        out.append(e.UnitKindChanged(ts=ts, project_id=state.project.id, unit_id=parent_id, kind=UnitKind.VIABLE))
    planned, names = plan_children(list(proposal.children), taken)
    parent_path = state.units[parent_id].path
    interfaces = [_rewrite(spec, names, parent_path) for spec in proposal.interfaces]
    created, _ = child_events(state, parent_id, list(proposal.children), ts, taken, interfaces, planned,
                              by=by, reason=proposal.reason, fallback=fallback, extra=extra,
                              own_work=proposal.own_work, notes="\n\n".join(filter(None, [first_notes(state, parent_id), proposal.handed_on()])))
    if proposal.own_work is not None:
        out.append(e.EstimateRecorded(ts=ts, project_id=state.project.id, unit_id=parent_id, estimate=proposal.own_work,
                                      own_work=True, by_unit_id=by[0], by_role=by[1], reason=proposal.reason,
                                      revises=e.last_estimate(state.history, parent_id)))
    out += created
    for spec in interfaces:
        out.append(e.InterfaceRegistered(ts=ts, project_id=state.project.id, unit_id=parent_id, interface=spec))
    return out


def _rewrite(spec: InterfaceSpec, ids: dict[str, str], parent_path: str) -> InterfaceSpec:
    def unit(ref: str) -> str:
        ref = ref.strip()
        bare = ref.removeprefix("child:").strip()
        return ids.get(ref) or ids.get(bare) or ids.get(_slug(bare)) or ref

    filename = posixpath.basename(spec.path.replace("\\", "/")) or "artifact"
    return spec.model_copy(update={"provider": unit(spec.provider), "consumers": [unit(c) for c in spec.consumers],
                                   "path": f"{parent_path}/_interfaces/{spec.id}/{filename}"})
