"""Applying a split: turning an approved proposal into child units (Q8, Q10, Q26, Q64).

Used for an approved (or countered) split, for the approved intake design (the root's first
structure is a SplitProposal) and for a change request routed to a new child. The engine
creates, for each proposed child: the unit, its budget carved from the parent with a reserve,
its contract, and the interfaces between the children, with proposal keys rewritten to unit
ids. The result still goes through the guards (depth cap, budget, policy narrowing).

Child identity: until S5 writes one, a child starts with its parent's policy narrowed to its
goal (which trivially narrows the parent's).
"""

from __future__ import annotations

import re
from datetime import datetime

from sutra.core import events as e
from sutra.core.documents import Contract, InterfaceSpec, Policy, PolicyLayerKind, ProposedChild, SplitProposal
from sutra.core.domain import BudgetBundle, UnitKind
from sutra.store.projection import ProjectState


def child_unit_id(key: str, taken: set[str]) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-") or "unit"
    uid, n = f"u-{slug}", 1
    while uid in taken:
        n += 1
        uid = f"u-{slug}-{n}"
    taken.add(uid)
    return uid


def child_policy(parent: Policy, goal: str) -> Policy:
    return parent.model_copy(update={"kind": PolicyLayerKind.CHILD_IDENTITY, "scope": goal}, deep=True)


def child_events(state: ProjectState, parent_id: str, children: list[ProposedChild], ts: datetime,
                 taken: set[str]) -> tuple[list[e.EventBase], dict[str, str]]:
    """UnitCreated + BudgetAllocated + ContractSigned per child. Returns the events and key -> unit id."""
    pid = state.project.id
    parent = state.units[parent_id]
    ids: dict[str, str] = {}
    out: list[e.EventBase] = []
    for child in children:
        uid = child_unit_id(child.key or child.title, taken)
        ids[child.key] = uid
        out.append(e.UnitCreated(ts=ts, project_id=pid, unit_id=uid, parent_id=parent_id, depth=parent.depth + 1,
                                 title=child.title, path=f"{parent.path}/{uid}",
                                 policy=child_policy(state.policies[parent_id], child.goal)))
        out.append(e.BudgetAllocated(ts=ts, project_id=pid, unit_id=uid, from_unit_id=parent_id, amount=child.budget,
                                     reserve=BudgetBundle.zero()))  # the guard sets the reserve
        out.append(e.ContractSigned(ts=ts, project_id=pid, unit_id=uid, contract=Contract(
            id=f"k-{uid}", unit_id=uid, goal=child.goal, acceptance=child.acceptance, budget=child.budget,
            provides=list(child.provides), consumes=list(child.consumes))))
    return out, ids


def split_events(state: ProjectState, proposal: SplitProposal, ts: datetime) -> list[e.EventBase]:
    parent_id = proposal.unit_id
    taken = set(state.units)
    out: list[e.EventBase] = []
    if state.units[parent_id].kind != UnitKind.VIABLE:
        out.append(e.UnitKindChanged(ts=ts, project_id=state.project.id, unit_id=parent_id, kind=UnitKind.VIABLE))
    created, ids = child_events(state, parent_id, list(proposal.children), ts, taken)
    out += created
    for spec in proposal.interfaces:
        out.append(e.InterfaceRegistered(ts=ts, project_id=state.project.id, unit_id=parent_id,
                                         interface=_rewrite(spec, ids)))
    return out


def _rewrite(spec: InterfaceSpec, ids: dict[str, str]) -> InterfaceSpec:
    return spec.model_copy(update={"provider": ids.get(spec.provider, spec.provider),
                                   "consumers": [ids.get(c, c) for c in spec.consumers]})
