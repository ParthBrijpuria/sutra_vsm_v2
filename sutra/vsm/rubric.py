"""Split proposals and the fixed rubric (Q8, Q25): normalising and checking what S3 and leaves return.

The LLM judges; this module makes sure what it returns is usable: every rubric factor scored
exactly once, a counter-proposal present exactly when the verdict is counter, child keys and
interfaces consistent, no dependency cycle, interface paths outside every child's folder
(ADR 0002) and budgets that fit what the splitting unit can carve.
"""

from __future__ import annotations

import posixpath
import re

from sutra.core.documents import (
    InterfaceSpec,
    Policy,
    PolicyLayerKind,
    ProposedChild,
    RubricFactor,
    RubricVerdict,
    SplitProposal,
    Verdict,
)
from sutra.core.domain import BudgetBundle
from sutra.vsm.s2.coordinator import neutral_interface_path
from sutra.vsm.s2.graph import CycleError, DependencyGraph


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "child"


def normalise_proposal(proposal: SplitProposal, unit_id: str, unit_path: str) -> SplitProposal:
    """Deterministic clean-up, applied before checking:
    - `unit_id` is the splitting unit's (never trust the model with it);
    - every child gets a unique key (from its title when missing);
    - interface paths are moved under `<unit_path>/_interfaces/<id>/` (keeping the file name);
    - each child's provides/consumes are made consistent with the interfaces' provider/consumers.
    """
    children: list[ProposedChild] = []
    used: set[str] = set()
    for c in proposal.children:
        key = slug(c.key) if c.key else slug(c.title)
        base, n = key, 1
        while key in used:
            n += 1
            key = f"{base}-{n}"
        used.add(key)
        children.append(c.model_copy(update={"key": key}))
    original_keys = {c.key: n.key for c, n in zip(proposal.children, children, strict=True) if c.key}
    by_title: dict[str, str] = {}
    for c, n in zip(proposal.children, children, strict=True):
        by_title.setdefault(slug(c.title), n.key)  # a duplicated title refers to its first child

    def resolve(ref: str) -> str:
        ref = ref.removeprefix("child:").strip()
        return original_keys.get(ref) or by_title.get(slug(ref)) or ref

    interfaces: list[InterfaceSpec] = []
    for spec in proposal.interfaces:
        filename = posixpath.basename(spec.path.replace("\\", "/")) or "artifact"
        interfaces.append(spec.model_copy(update={
            "provider": resolve(spec.provider),
            "consumers": [resolve(c) for c in spec.consumers],
            "path": neutral_interface_path(unit_path, spec.id, filename),
        }))
    provides = {c.key: sorted({s.id for s in interfaces if s.provider == c.key}) for c in children}
    consumes = {c.key: sorted({s.id for s in interfaces if c.key in s.consumers}) for c in children}
    children = [c.model_copy(update={"provides": provides[c.key], "consumes": consumes[c.key]}) for c in children]
    return proposal.model_copy(update={"unit_id": unit_id, "children": children, "interfaces": interfaces})


def check_proposal(proposal: SplitProposal, available: BudgetBundle | None = None) -> list[str]:
    """Problems with a (normalised) proposal; empty means usable."""
    problems: list[str] = []
    keys = [c.key for c in proposal.children]
    if len(proposal.children) < 2:
        problems.append("a split needs at least two child units")
    if len(set(keys)) != len(keys):
        problems.append("child keys must be unique")
    for c in proposal.children:
        if not c.acceptance:
            problems.append(f"child {c.key!r} has no acceptance criteria")
    ids = [s.id for s in proposal.interfaces]
    if len(set(ids)) != len(ids):
        problems.append("interface ids must be unique")
    graph = DependencyGraph()
    for k in keys:
        graph.add_unit(k)
    for s in proposal.interfaces:
        refs = [s.provider, *s.consumers]
        unknown = [r for r in refs if r not in keys]
        if unknown:
            problems.append(f"interface {s.id!r} names unknown child keys {unknown}")
            continue
        if not s.consumers:
            problems.append(f"interface {s.id!r} has no consumers")
        try:
            graph.add_interface(s.id, s.provider, list(s.consumers))
        except CycleError as e:
            problems.append(str(e))
    if available is not None:
        total = BudgetBundle.zero()
        for c in proposal.children:
            total = total + c.budget
        if not total.fits_within(available):
            problems.append(f"requested budgets ({total.cost_usd:.2f} USD, {total.turns} turns, {total.seconds} s) "
                            f"exceed what can be carved ({available.cost_usd:.2f} USD, {available.turns} turns, "
                            f"{available.seconds} s)")
    return problems


def check_verdict(verdict: RubricVerdict, available: BudgetBundle | None = None) -> list[str]:
    problems: list[str] = []
    scored = [s.factor for s in verdict.scores]
    missing = [f.value for f in RubricFactor if f not in scored]
    if missing:
        problems.append(f"rubric factors not scored: {missing}")
    dupes = sorted({f.value for f in scored if scored.count(f) > 1})
    if dupes:
        problems.append(f"rubric factors scored more than once: {dupes}")
    if not verdict.reason.strip():
        problems.append("the verdict needs a written reason")
    if verdict.verdict == Verdict.COUNTER:
        if verdict.counter is None:
            problems.append("a counter verdict must include the full counter-proposal")
        else:
            problems += [f"counter-proposal: {p}" for p in check_proposal(verdict.counter, available)]
    elif verdict.counter is not None:
        problems.append("only a counter verdict may include a counter-proposal")
    return problems


def mean_score(verdict: RubricVerdict) -> float:
    return sum(s.score for s in verdict.scores) / len(verdict.scores) if verdict.scores else 0.0


# ---------------------------------------------------------------- child identity (Q11)
def enforce_narrowing(proposed: Policy, parent: Policy, scope: str) -> Policy:
    """Make S5's child identity narrow the parent's, whatever S5 returned.

    Keeps every parent rule and prohibition (then S5's additions), keeps only connectors the
    parent allows, never switches outbound approval off when the parent has it on."""

    def merged(first: list[str], extra: list[str]) -> list[str]:
        return first + [x for x in extra if x not in first]

    policy = Policy(
        kind=PolicyLayerKind.CHILD_IDENTITY,
        rules=merged(list(parent.rules), proposed.rules),
        forbidden=merged(list(parent.forbidden), proposed.forbidden),
        allowed_connectors=[c for c in proposed.allowed_connectors if c in parent.allowed_connectors],
        outbound_requires_approval=proposed.outbound_requires_approval or parent.outbound_requires_approval,
        scope=proposed.scope.strip() or scope,
    )
    assert policy.narrows(parent)
    return policy
