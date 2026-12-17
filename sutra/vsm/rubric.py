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
from sutra.vsm.manifest import MANIFEST_FIELDS
from sutra.vsm.s2.coordinator import neutral_interface_path
from sutra.vsm.s2.graph import CycleError, DependencyGraph


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "child"


def normalise_proposal(proposal: SplitProposal, unit_id: str, unit_path: str, *,
                       available: BudgetBundle | None = None, fixes: list[str] | None = None) -> SplitProposal:
    """Deterministic clean-up, applied before checking:
    - `unit_id` is the splitting unit's (never trust the model with it);
    - every child gets a unique key (from its title when missing);
    - interface paths are moved under `<unit_path>/_interfaces/<id>/` (keeping the file name);
    - each child's provides/consumes are made consistent with the interfaces' provider/consumers.
    Harmless structural slips are fixed here instead of costing a repair turn (real s8: two children's files for
    the parent modelled as interfaces with no consumers failed the whole first structure). Each fix is described
    in `fixes`, when given:
    - consumers that are the provider itself, repeated or unknown are dropped;
    - an interface left with no consumers is dropped: an output for the parent is the child's deliverable;
    - a repeated interface id gets a suffix;
    - with `available`, children's budgets that exceed it are scaled down to fit.
    Real contradictions (an unknown provider, a cycle, a child without criteria, fewer than two children) stay
    problems for `check_proposal`.
    """
    notes = fixes if fixes is not None else []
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

    keys = {c.key for c in children}
    interfaces: list[InterfaceSpec] = []
    ids: set[str] = set()
    for spec in proposal.interfaces:
        provider = resolve(spec.provider)
        consumers: list[str] = []
        for ref in spec.consumers:
            c = resolve(ref)
            if c == provider or c in consumers:
                continue
            if c not in keys:
                notes.append(f"interface {spec.id!r}: dropped consumer {ref!r}, which is not one of the children")
                continue
            consumers.append(c)
        if not consumers and provider in keys:
            notes.append(f"interface {spec.id!r} had no consumers among the children, so it was dropped: an output for "
                         f"the parent is the child's deliverable, not an interface")
            continue
        iid, n = spec.id, 1
        while iid in ids:
            n += 1
            iid = f"{spec.id}-{n}"
        if iid != spec.id:
            notes.append(f"a second interface {spec.id!r} was renamed {iid!r}")
        ids.add(iid)
        filename = posixpath.basename(spec.path.replace("\\", "/")) or "artifact"
        interfaces.append(spec.model_copy(update={
            "id": iid, "provider": provider, "consumers": consumers,
            "path": neutral_interface_path(unit_path, iid, filename),
        }))
    provides = {c.key: sorted({s.id for s in interfaces if s.provider == c.key}) for c in children}
    consumes = {c.key: sorted({s.id for s in interfaces if c.key in s.consumers}) for c in children}
    children = [c.model_copy(update={"provides": provides[c.key], "consumes": consumes[c.key]}) for c in children]
    if available is not None:
        children = _fit_budgets(children, available, notes)
    return proposal.model_copy(update={"unit_id": unit_id, "children": children, "interfaces": interfaces})


def _fit_budgets(children: list[ProposedChild], available: BudgetBundle, notes: list[str]) -> list[ProposedChild]:
    """Children asking for more than the unit can carve are scaled down so that, together, they leave the unit its
    own share (see `own_share_problems`)."""
    total = BudgetBundle.zero()
    for c in children:
        total = total + c.budget
    if total.fits_within(available):
        return children
    target = (available.cost_usd * (1 - OWN_SHARE),
              max(0, available.turns - max(OWN_MIN_TURNS, round(available.turns * OWN_SHARE))),
              available.seconds * (1 - OWN_SHARE))
    ratios = [a / t for a, t in zip(target, (total.cost_usd, total.turns, total.seconds), strict=True) if t > a]
    factor = min(ratios) * (1 - 1e-9)  # float sums must still fit
    out = [c.model_copy(update={"budget": BudgetBundle(cost_usd=c.budget.cost_usd * factor,
                                                       turns=int(c.budget.turns * factor),
                                                       seconds=int(c.budget.seconds * factor))}) for c in children]
    notes.append(f"the children's budgets ({total.cost_usd:.2f} USD, {total.turns} turns, {total.seconds} s) exceeded "
                 f"what this unit can carve, so each was scaled to {factor:.0%}, leaving this unit its own share")
    return out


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


OWN_SHARE = 0.15  # of what a splitting unit can carve, kept for its own S3/S4/S5 turns (integration, reviews)
OWN_MIN_TURNS = 25


def own_share_problems(proposal: SplitProposal, available: BudgetBundle) -> list[str]:
    """Advice: children's budgets that leave the splitting unit too little for its own work. The real s3 run 2 failed
    "Out of budget: Root (no turns left)" with $3 unspent: the children took 200 of the root's 221 turns, and the
    root's own identity, reviews and a 13-turn integration needed more."""
    total = BudgetBundle.zero()
    for c in proposal.children:
        total = total + c.budget
    want_turns = max(OWN_MIN_TURNS, round(available.turns * OWN_SHARE))
    left_turns, left_cost = available.turns - total.turns, available.cost_usd - total.cost_usd
    problems = []
    if left_turns < want_turns:
        problems.append(f"the children's budgets leave this unit {left_turns} turns for its own work (integrating, "
                        f"reviewing, routing rework); keep at least {want_turns}: lower the children's turns")
    if left_cost < available.cost_usd * OWN_SHARE:
        problems.append(f"the children's budgets leave this unit {left_cost:.2f} USD for its own work; keep at least "
                        f"{available.cost_usd * OWN_SHARE:.2f} USD")
    return problems


# ---------------------------------------------------------------- criteria a unit can check itself
# A unit's acceptance criteria must be checkable inside that unit, with its own files and tools (the s2
# real run: a frontend criterion needed a live browser run against the backend, which no frontend can do).
# Checks that need several units working together belong to the parent's own criteria.
_JOINT = [
    (re.compile(r"\blive\b", re.I), "needs a live run"),
    (re.compile(r"\bend[- ]to[- ]end\b", re.I), "is an end-to-end check"),
    (re.compile(r"\b(backend|frontend|server|api|service|database|db)\b[^.;]{0,40}?\b(running|up and running|started)\b",
                re.I), "needs {0} running"),
    (re.compile(r"\b(?:with|against) (?:a |the )?(?:running |live )?(backend|frontend|server|api|service)\b", re.I),
     "is checked against {0}"),
]


def _mentions(text: str, name: str) -> bool:
    words = [w for w in re.split(r"[^a-z0-9]+", name.lower()) if w]
    if not words or (len(words) == 1 and len(words[0]) < 3):
        return False
    return re.search(r"\b" + r"[\s_-]+".join(map(re.escape, words)) + r"\b", text.lower()) is not None


def joint_criteria(key: str, title: str, criteria, others: list[tuple[str, str]]) -> list[str]:
    """Criteria of unit `key` that look like checks it can't do alone: they name another unit (`others`
    are (key, title) of its siblings) or need something live or running. Advice, not a hard rule."""
    own = f"{key} {title}".lower()
    problems: list[str] = []
    for a in criteria:
        text = f"{a.description} {a.check}"
        why = ""
        for ok, otitle in others:
            if _mentions(text, ok) or (otitle and _mentions(text, otitle)):
                why = f"names another operational unit ({otitle or ok})"
                break
        if not why:
            for pattern, label in _JOINT:
                m = pattern.search(text)
                if m and not (m.groups() and m.group(1).lower() in own):
                    why = label.format(*(f"the {g.lower()}" for g in m.groups()))
                    break
        if why:
            problems.append(
                f"{key!r} criterion {a.id!r} {why}. A unit's acceptance criteria must be checkable inside that "
                "unit with its own files and tools. Rewrite it to check this unit's own work (for example against "
                "the interface contract), and put the joint check in the parent's own acceptance criteria.")
    return problems


def joint_criteria_in(proposal: SplitProposal) -> list[str]:
    kids = [(c.key, c.title) for c in proposal.children]
    return [p for c in proposal.children
            for p in joint_criteria(c.key, c.title, c.acceptance, [k for k in kids if k[0] != c.key])]


# ---------------------------------------------------------------- criteria about Sutra's own actions
# The real s3 run 2: "propose_split is called once, with exactly two children" failed five audits. The auditor
# sees the unit's files, not Sutra's records, and Sutra enforces how its tools are used anyway.
_SUTRA_TOOLS = ("propose_split|submit_deliverable|report_progress|publish_interface|post_to_s2|raise_conflict|"
                "raise_signal|check_manifest|request_approval|read_contract|resolve_conflict")
_PROCESS = [
    re.compile(rf"\b({_SUTRA_TOOLS})\b[^.;]{{0,30}}?\b(?:is|are|was|were|gets?|been)\s+(?:called|invoked|used|run)\b",
               re.I),
    re.compile(rf"\b(?:calls?|calling|invokes?|invoking|uses?|using|via|through)\s+(?:the\s+)?`?({_SUTRA_TOOLS})\b",
               re.I),
    re.compile(r"\b(reports?\s+(?:its\s+|the\s+)?progress(?:\s+to\s+sutra)?)\b(?!\s*(?:file|\.md|in\s|to\s+(?!sutra)))",
               re.I),
    re.compile(r"\b((?:sutra|the parent|parent s3)(?:'s)?\s+(?:records?|event log|logs?|approv\w*|decision))\b", re.I),
    # real s5: "the first POST ran only after the human approved that exact outbound action"; Sutra's permission
    # prompts enforce that, and no file shows it
    # ("human" only: "the user's permissions page" is an app feature, not a Sutra action)
    re.compile(r"\b((?:the\s+)?human(?:'s)?\s+(?:approv\w*|allow\w*|permi\w*|consent\w*)"
               r"|approv\w*\s+by\s+(?:the\s+)?(?:human|user)|human-approved)\b", re.I),
]


def process_criteria(key: str, criteria) -> list[str]:
    """Criteria that check a Sutra action (a tool call, a progress report, Sutra's records) instead of an outcome in
    the unit's files: no auditor can verify them. A hard rule where criteria are first written."""
    problems = []
    for a in criteria:
        text = f"{a.description} {a.check}"
        m = next((m for pattern in _PROCESS if (m := pattern.search(text))), None)
        if m:
            problems.append(
                f"{key!r} criterion {a.id!r} checks a Sutra action ({m.group(0)!r}), not an outcome. Auditors see "
                "only the unit's files, never Sutra's records, and Sutra itself enforces how its tools are used. "
                "Restate it as an outcome checkable in the unit's files (for example \"output/x.csv keeps its 30 rows "
                "after the split\" instead of \"propose_split is called\"), or drop it.")
    return problems


def process_criteria_in(proposal: SplitProposal) -> list[str]:
    return [p for c in proposal.children for p in process_criteria(c.key, c.acceptance)]


# ---------------------------------------------------------------- a child criterion against the parent's
# The real s4 rerun (s34d): the root's r2 required menu.html to link to about.html (the sibling's page), while the menu
# unit's m3 said "no link or src to external files". The menu auditor failed the link the root's rework asked for,
# the leaf removed it, and the loop burnt the root's turns. Where a parent criterion makes one child's file reference
# another child's file, no criterion of the first child may forbid references it doesn't name.
_FILE = re.compile(r"(?<![\w/.-])(?:[\w.-]+/)*([\w-]+(?:\.[\w-]+)*\.[a-z][a-z0-9]{0,4})\b", re.I)
_REFERENCE = re.compile(r"\b(?:links?|linked|linking|hrefs?|references?|referenced|imports?|imported|includes?|"
                        r"embeds?|navigat\w*|points? to|loads?)\b", re.I)
_FORBIDS = re.compile(
    r"\b(?:no|not|never|without|zero|forbid\w*|must ?n[o']t|does ?n[o']t|do ?n[o']t|free of)\b[^.;:]{0,60}?"
    r"\b(?:links?|hrefs?|references?|imports?|external (?:files?|resources?|dependenc\w+)|other files?)\b"
    r"|\bself[- ]contained\b|\bstand[- ]?alone\b", re.I)
_NOT_FILES = {"e.g", "i.e", "etc"}


def _files(text: str) -> set[str]:
    return {m.group(1).lower() for m in _FILE.finditer(text) if m.group(1).lower() not in _NOT_FILES}


def child_files(proposal: SplitProposal) -> dict[str, set[str]]:
    """The files each child produces, as named in its goal (a file named in two children's goals is no one's)."""
    named = {c.key: _files(c.goal) for c in proposal.children}
    shared = {f for k, fs in named.items() for f in fs if any(f in o for ok, o in named.items() if ok != k)}
    return {k: fs - shared for k, fs in named.items()}


def cross_reference_conflicts(parent_criteria, proposal: SplitProposal) -> list[str]:
    """Child criteria forbidding a reference (a link, an import) that a parent criterion requires from that child's
    file to a sibling's file: the child's auditor would fail exactly the change the parent's audit asks for. Advice
    (a repair turn, never a failed decision): the detection reads words, and a runtime conflict is still caught
    when the child's audit fails what its parent's rework asked for (`review.rework_conflict`)."""
    files = child_files(proposal)
    owner = {f: k for k, fs in files.items() for f in fs}
    problems: list[str] = []
    for pc in parent_criteria:
        text = f"{pc.description} {pc.check}"
        if not _REFERENCE.search(text):
            continue
        named = sorted({f for f in _files(text) if f in owner})
        for child in proposal.children:
            mine = [f for f in named if owner[f] == child.key]
            theirs = [f for f in named if owner[f] != child.key]
            if not mine or not theirs:
                continue
            for a in child.acceptance:
                own_text = f"{a.description} {a.check}"
                m = _FORBIDS.search(own_text)
                if m is None or any(f in own_text.lower() for f in theirs):
                    continue
                quote = m.group(0) if len(m.group(0)) <= 40 else "…" + m.group(0)[-39:]
                problems.append(
                    f"{child.key!r} criterion {a.id!r} forbids references ({quote!r}), but this unit's criterion "
                    f"{pc.id!r} needs {', '.join(mine)} to reference {', '.join(theirs)}, which a sibling produces. "
                    f"Its auditor would fail exactly the link this unit's audit asks for. Rewrite {a.id!r} so it "
                    f"allows that reference by name ({', '.join(theirs)} is a sibling's output in the same "
                    "deliverable, not an external file); keep the rest of what it forbids.")
    return problems


# ---------------------------------------------------------------- root criteria and the manifest schema
# The real s2 run: a root criterion demanded "serve_command `python server.py`, cwd units/root/output/app", but the
# manifest has no cwd field, so no manifest could pass it.
_MENTIONS_MANIFEST = re.compile(r"manifest|deliverable\.json|serve_command|run_command|entry_point|setup_steps", re.I)
_NO_SUCH_FIELD = re.compile(r"\b(cwd|workdir|working[_ ]dir(?:ectory)?|current[_ ]directory|working[_ ]folder)\b", re.I)
_FIELD = re.compile(r"`?\b([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\b`?(?=\s+field)|\bfield\s+`?([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`?",
                    re.I)


def manifest_field_problems(criteria) -> list[str]:
    """Root criteria that require manifest fields the schema doesn't have (a hard rule: no manifest could pass)."""
    problems = []
    for a in criteria:
        text = f"{a.description} {a.check}"
        if not _MENTIONS_MANIFEST.search(text):
            continue
        bad = {m.group(1).lower() for m in _NO_SUCH_FIELD.finditer(text)}
        bad |= {f for m in _FIELD.finditer(text) for f in m.groups() if f and f not in MANIFEST_FIELDS}
        if bad:
            problems.append(
                f"criterion {a.id!r} requires something the deliverable manifest can't express ({', '.join(sorted(bad))}). "
                f"The manifest has only these fields: {', '.join(sorted(MANIFEST_FIELDS))}; its commands run from the "
                "folder that contains output/. Rewrite the criterion in those terms.")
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


# ---------------------------------------------------------------- the user's structure (intake redesign, decision 7)
def _same_title(a: str, b: str) -> bool:
    x, y = slug(a), slug(b)
    return x == y or x in y or y in x


def user_structure_problems(us, split: bool, proposal: SplitProposal | None) -> list[str]:
    """Where S3's first structure departs from the structure the user stated (binding). Empty when the user stated
    none, or when it can't be done as stated (fewer than two units: that is a warning for the user, not S3's fault)."""
    if us is None or not us.stated:
        return []
    if not us.split:
        return [] if not split else ["the user asked for one unit doing the work itself: set split to false"]
    n = len(us.units) or us.count
    if n < 2:
        return []
    kids = proposal.children if (split and proposal is not None) else []
    problems = []
    if len(kids) != n:
        problems.append(f"the user asked for exactly {n} operational units; the structure has {len(kids)}. Use "
                        "exactly their structure (note any disagreement in the reason)")
    missing = [u.title for u in us.units if not any(_same_title(u.title, c.title) for c in kids)]
    if missing:
        problems.append("the user named these units; give children these titles: " + ", ".join(missing))
    return problems


def known_inputs(proposal: SplitProposal, known: set[str], notes: list[str] | None = None) -> SplitProposal:
    """Children's inputs limited to files the user actually attached (paths normalised to forward slashes)."""
    kids = []
    for c in proposal.children:
        keep = []
        for p in c.inputs:
            q = p.replace("\\", "/").strip().lstrip("./")
            if q in known and q not in keep:
                keep.append(q)
            elif notes is not None and q not in known:
                notes.append(f"{c.title}: dropped input {p!r}, which isn't an attached file")
        kids.append(c.model_copy(update={"inputs": keep}))
    return proposal.model_copy(update={"children": kids})


def titled(criteria) -> list:
    """Criteria with a short title for people (decision 5): the model's, else the description's first sentence."""
    from sutra.vsm.render import first_sentence
    return [c if c.title.strip() else c.model_copy(update={"title": first_sentence(c.description, 12)})
            for c in criteria]


def titled_proposal(proposal: SplitProposal) -> SplitProposal:
    return proposal.model_copy(update={"children": [c.model_copy(update={"acceptance": titled(c.acceptance)})
                                                    for c in proposal.children]})
