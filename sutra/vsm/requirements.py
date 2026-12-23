"""Requirements that can be traced: a child criterion names the criteria of the unit above that it helps to
meet (`serves`), and everything else here is derived from the log, never stored.

A unit's criterion that no child serves is the unit's own, so every criterion always has one unit that answers for it.
Ids only mean something inside one contract: two levels may both have an "r1".
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sutra.core import events as ev
from sutra.core.changes import DONE_STATES
from sutra.core.documents import AcceptanceCriterion, Contract, CriterionResult, SplitProposal, Verdict
from sutra.vsm.history import Tree
from sutra.vsm.render import criterion, first_sentence

# ---------------------------------------------------------------- the root contract's own requirements (Q45, Q50)
MANIFEST_CRITERION = AcceptanceCriterion(
    id="root-manifest",
    title="A valid deliverable manifest lists every output",
    description=(
        "output/deliverable.json in the root unit's folder (units/root) is a valid deliverable manifest listing every "
        "deliverable with its type, its entry point (relative to the root unit's folder, inside output/) and how to "
        "open, serve or run it, with complete setup steps"
    ),
    check="Sutra's manifest checks (the same as check_manifest) are authoritative on the schema and the path form; "
    "don't re-judge them. Check that every entry point exists under units/root/output/ and that every run or serve "
    "command works when run from the root unit's folder (the folder that contains output/)",
)
USAGE_CRITERION = AcceptanceCriterion(
    id="root-usage",
    title="Each deliverable opens or runs in one step",
    description="Each deliverable can be opened or run by the user in one step from the manifest, run from the folder "
    "that contains output/ (the root unit's folder; Sutra copies output/ to the workspace once the root passes), "
    "with no unstated prerequisites",
)
ROOT_REQUIREMENTS: tuple[AcceptanceCriterion, ...] = (MANIFEST_CRITERION, USAGE_CRITERION)
ALWAYS_KEPT = {c.id for c in ROOT_REQUIREMENTS}  # Sutra added them for the unit that has them


# ---------------------------------------------------------------- the check when a unit splits
def unknown_ids(criteria: list[AcceptanceCriterion], named: Iterable[str]) -> list[str]:
    """Advice: `serves` or `kept` names something that isn't a criterion of the unit above."""
    ids = [c.id for c in criteria]
    unknown = sorted(set(named) - set(ids) - ALWAYS_KEPT)
    return [f"serves and kept may only name criteria of the splitting unit ({', '.join(ids)}), not "
            + ", ".join(unknown)] if unknown else []


def coverage_problems(criteria: list[AcceptanceCriterion], proposal: SplitProposal) -> list[str]:
    """Advice: criteria of the splitting unit that nobody claims, and ids that aren't its own."""
    ids = [c.id for c in criteria]
    named = {s for c in proposal.children for a in c.acceptance for s in a.serves} | set(proposal.kept)
    problems = unknown_ids(criteria, named)
    if unclaimed := [i for i in ids if i not in named | ALWAYS_KEPT]:
        problems.append(f"no child's criterion serves {', '.join(unclaimed)}, and kept doesn't list them. Add each to serves "
                        "of the criteria that answer for it, or to kept if the splitting unit meets it itself")
    return problems


# ---------------------------------------------------------------- what the log says
def contracts(history: Iterable[ev.EventBase]) -> dict[str, Contract]:
    """Each unit's contract as last signed."""
    return {e.contract.unit_id: e.contract for e in history if isinstance(e, ev.ContractSigned)}


def above(history: Iterable[ev.EventBase], unit_id: str) -> list[AcceptanceCriterion]:
    """The criteria this unit's own ones serve, all the way up, as they read now. The nearest level comes first."""
    signed, units = contracts(history), Tree.from_history(history).units
    out: list[AcceptanceCriterion] = []
    served = signed[unit_id].acceptance if unit_id in signed else []
    while served and unit_id in units and (unit_id := units[unit_id].parent_id) in signed:
        ids = {s for c in served for s in c.serves}
        served = [c for c in signed[unit_id].acceptance if c.id in ids]
        out += served
    return out


def _agreed_since(history: Iterable[ev.EventBase], unit_ids: Iterable[str]) -> str:
    """What these units decided for all their parts after a check. It corrects what their plans settled, which every part
    still has in its contract."""
    said = dict.fromkeys(e.agreed for e in history if isinstance(e, ev.ReworkRouted) and e.from_unit_id in unit_ids and e.agreed)
    return ("\n\nAgreed since then, after a check. Where it differs from what was decided while planning, this holds, and "
            "the later of two:\n" + "\n".join(f"- {t}" for t in said)) if said else ""


def above_text(history: Iterable[ev.EventBase], unit_id: str) -> str:
    """`above` for a prompt, with what the units above agreed since, to go after the unit's contract; empty when there is
    nothing to add. Without ids: they are other contracts' and could be taken for this one's."""
    units, over, up = Tree.from_history(history).units, [], unit_id
    while up in units and (up := units[up].parent_id):
        over.append(up)
    agreed = _agreed_since(history, over)
    signed = contracts(history).get(unit_id)
    own = {criterion(c) for c in signed.acceptance} if signed else set()
    lines = dict.fromkeys(t for c in above(history, unit_id) if (t := criterion(c)) not in own)
    return agreed + (("\n\nThe full requirements this contract is a part of, in their original words. The criteria above say what this "
            "unit does for them and can't weaken them; the rest of them isn't its job:\n"
            + "\n".join(f"- {t}" for t in lines)) if lines else "")


def agreed_split(history: Iterable[ev.EventBase], unit_id: str) -> SplitProposal | None:
    """The split this unit works by, as it was approved or countered."""
    proposed = agreed = None
    for e in history:
        if getattr(e, "unit_id", None) != unit_id:
            continue
        match e:
            case ev.DesignProposed() | ev.StructureWritten():
                agreed = e.structure
            case ev.SplitProposed():
                proposed = e.proposal
            case ev.SplitDecided() if e.verdict.verdict != Verdict.REJECT:
                agreed = e.verdict.counter or proposed
    return agreed


def settled_text(history: Iterable[ev.EventBase], unit_id: str) -> str:
    """What this unit's split settled for all its parts, to go after its contract; each part has it in its own."""
    split = agreed_split(history, unit_id)
    text = split.handed_on() if split else ""
    return (f"\n\nFor all its parts:\n{text}" if text else "") + _agreed_since(history, [unit_id])


def joining(history: Iterable[ev.EventBase], unit_id: str) -> str:
    """For the turn that joins the parts, to go after the unit's contract: how it said it would, and what is left to it."""
    split = agreed_split(history, unit_id)
    alone = [r.criterion.id for r in trace(history, unit_id) if not r.parts]
    return settled_text(history, unit_id) + (f"\n\nHow the parts become the whole, as agreed at the split: {split.join}" if split and split.join else "") + (
        f"\n\nNo operational unit works on {', '.join(alone)}: this unit answers for them itself." if alone else "")


@dataclass
class Requirement:
    criterion: AcceptanceCriterion  # as it reads now
    owner: str  # the unit that answers for it
    parts: list[tuple[str, AcceptanceCriterion]]  # the children's criteria that serve it, with their unit
    result: CriterionResult | None  # from the unit's own latest audit; None if not checked in these words
    kept: bool = False  # the unit said it meets this itself, or Sutra added it for the unit


def trace(history: Iterable[ev.EventBase], unit_id: str) -> list[Requirement]:
    """For each criterion of a unit: who answers for it, who contributes, and what the unit's own audit found. One child
    that serves it alone answers for it; otherwise the unit does. A child's pass never counts as the unit's."""
    signed, split = contracts(history), agreed_split(history, unit_id)
    kept = ALWAYS_KEPT | set(split.kept if split else [])
    kids = Tree.from_history(history).children(unit_id)
    words: dict[str, str] = {}
    results: dict[str, CriterionResult] = {}
    for e in history:
        if isinstance(e, ev.ContractSigned) and e.contract.unit_id == unit_id:
            new = {c.id: criterion(c) for c in e.contract.acceptance}
            results = {i: r for i, r in results.items() if new.get(i) == words.get(i)}  # an old pass says nothing of new words
            words = new
        elif isinstance(e, ev.AuditCompleted) and e.result.unit_id == unit_id:
            results = {r.criterion_id: r for r in e.result.results}
    out = []
    for c in signed[unit_id].acceptance if unit_id in signed else []:
        parts = [(k.id, a) for k in kids if k.id in signed for a in signed[k.id].acceptance if c.id in a.serves]
        owners = {uid for uid, _ in parts}
        alone = len(owners) == 1 and c.id not in kept
        out.append(Requirement(c, owners.pop() if alone else unit_id, parts, results.get(c.id), c.id in kept))
    return out


@dataclass
class PartCheck:
    """One criterion of a unit below that serves a criterion of this unit, and what its own check says now."""

    unit_id: str
    criterion: AcceptanceCriterion
    result: CriterionResult | None  # None: no check of it counts now (never checked, reworded, or at work again since)

    @property
    def solid(self) -> bool:
        """It passes now, and its own unit's auditor ran it: not only read, nor resting on a check further down."""
        return self.result is not None and self.result.status == "passed" and self.result.how == "ran" and not self.result.rests_on


def part_checks(history: Iterable[ev.EventBase], unit_id: str) -> dict[str, list[PartCheck]]:
    """For each criterion of a unit: the checks of the parts that serve it."""
    units = Tree.from_history(history).units
    found = {k.id: {r.criterion.id: r.result for r in trace(history, k.id)} if k.state in DONE_STATES else {}
             for k in units.values() if k.parent_id == unit_id}
    return {r.criterion.id: [PartCheck(uid, a, found[uid].get(a.id)) for uid, a in r.parts] for r in trace(history, unit_id)}


def to_sample(history: Iterable[ev.EventBase], unit_id: str) -> dict[str, list[str]]:
    """The criteria a focused check may sample, with the units whose checks they can rest on: every part of it is solid and
    the unit doesn't keep it. All others are checked completely."""
    checks = part_checks(history, unit_id)
    return {r.criterion.id: list(dict.fromkeys(p.unit_id for p in checks[r.criterion.id])) for r in trace(history, unit_id)
            if r.parts and not r.kept and all(p.solid for p in checks[r.criterion.id])}


def evidence_below(history: Iterable[ev.EventBase], unit_id: str, criteria: Iterable[str]) -> str:
    """What the parts' own checks say about these criteria of a unit, for its auditor."""
    checks = part_checks(history, unit_id)

    def line(p: PartCheck) -> str:
        r = p.result
        said = "no check of it counts now" if r is None else r.status + (f" ({r.how.replace('_', ' ')})" if r.how else "") + (
            f", resting on the check of {', '.join(r.rests_on)}" if r.rests_on else "") + f": {first_sentence(r.evidence, 40)}"
        return f"  - {p.unit_id} [{p.criterion.id}] {criterion(p.criterion)}\n    {said}"

    return "\n".join("\n".join([f"- [{i}]" + ("" if checks[i] else " no operational unit serves it"), *map(line, checks[i])])
                     for i in criteria if i in checks)
