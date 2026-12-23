"""Documents exchanged between roles: identity, contracts, splits, audits, interfaces,
policy layers, follow-ups and the deliverable manifest.

Each LLM decision is produced through `--json-schema` (docs/cli-facts.md) using the
JSON schema of one of these models, so agents return these shapes directly.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from sutra.core.domain import BudgetBundle, Model, UnitId

NOT_ASKED = {"not_asked": True}  # marks a field in the log that no model is asked for
ASKED = {"asked": True}  # marks a field a model must give, though old logs lack it


# ---------------------------------------------------------------- identity (Q26)
class Tascoi(Model):
    transformation: str = Field(description="What is transformed into what")
    actors: list[str]
    suppliers: list[str]
    customers: list[str]
    owners: list[str]
    interveners: list[str]


class UserUnit(Model):
    """One unit as the user named it (intake redesign, decisions 7 and 9)."""

    title: str = Field(description="The unit's name as the user gave it (or a short name for the part they described)")
    goal: str = Field(default="", description="One line: what this unit does, if the user said")


class UserStructure(Model):
    """How the user said the work must be divided, extracted from the goal, the intake answers, the notes and the
    edit notes. Binding on S3 (decision 7). Empty (stated=false) when the user said nothing about it."""

    stated: bool = Field(default=False, description="True only if the user said how to divide the work")
    split: bool = Field(default=True, description="False when the user wants one unit to do it all itself")
    count: int = Field(default=0, description="How many units the user asked for at the top level, 0 if not said")
    units: list[UserUnit] = Field(default_factory=list, description="The top-level units the user named, in order")
    sub_splits: dict[str, list[UserUnit]] = Field(
        default_factory=dict, description="Deeper levels: a top-level unit's title -> the units it must split into")
    quote: str = Field(default="", description="The user's own words about the structure")


class IdentityStatement(Model):
    tascoi: Tascoi
    statement: str = Field(description="One paragraph: transforms X into Y for Z within limits W")
    summary: str = Field(default="", description="One short sentence (at most 20 words) a person reads first")
    user_structure: UserStructure | None = Field(
        default=None, description="How the user said to divide the work, if they did (binding on S3)")


class IntakeQuestion(Model):
    question: str = Field(description="One short sentence, at most 25 words")
    why: str = Field(description="One sentence: why the answer changes the design")
    options: list[str] = Field(default_factory=list, max_length=4,
                               description="0-4 short choices, at most 8 words each")
    default: str = Field(default="", description="What Sutra assumes if the user skips: one of the options, or a "
                         "short assumption")


class IntakeQuestions(Model):
    """Root S5's clarifying questions (0-5, Q55)."""

    questions: list[IntakeQuestion] = Field(max_length=5)


# ---------------------------------------------------------------- S4 analysis
class ComplexityDriver(StrEnum):
    """v0.1's four names for an axis, still in old projects. An axis has an open name now (see `Axis`)."""

    TECHNOLOGY = "technology"
    GEOGRAPHY = "geography"
    MARKET = "market"
    TIME = "time"


class Activity(Model):
    name: str
    description: str


class Axis(Model):
    """Something that changes who should do the work, or how, as you move along it."""

    name: str = Field(description="One or two plain words, e.g. skill, audience, country")
    evidence: str = Field(default="", description="One short line: what in this work differs along it")


class Fit(Model):
    chance: int = Field(ge=0, le=100, description="Percent (0 to 100): how likely one worker does the whole job well, "
                                                  "alone")
    reason: str = Field(description="One plain line a person reads: which skill, context size, tool or variety decides it")


class LimitKind(StrEnum):
    """What stops one worker. Only the first three can be a reason to split."""

    TOO_MUCH_WORK = "too_much_work"
    TOO_MUCH_AT_ONCE = "too_much_at_once"  # more must be in view together than one worker can hold
    TOO_SLOW = "too_slow"  # against a deadline or a wish for speed the user stated
    MISSING_INFORMATION = "missing_information"
    MISSING_TOOL = "missing_tool"  # or access
    WRONG_REQUIREMENT = "wrong_requirement"  # contradictory, or it can't be met or checked as it stands
    SHORT_BUDGET = "short_budget"
    REPEATED_FAILURE = "repeated_failure"  # the same fault returns although it was worked on
    LOST_THREAD = "lost_thread"  # memory full of history, or wrong assumptions piled up


SPLITTABLE = frozenset({LimitKind.TOO_MUCH_WORK, LimitKind.TOO_MUCH_AT_ONCE, LimitKind.TOO_SLOW})


class Limit(Model):
    """What stops one worker from doing a job well. Difficulty, the number of requirements and how many of them are tied
    together are no limits by themselves."""

    kind: LimitKind
    evidence: str = Field(description="What in this job, or in the work so far, shows it: facts someone else can check, "
                          "never a feeling or the budget")
    threatens: list[str] = Field(default_factory=list, description="Ids of the criteria it puts at risk; before there "
                                 "are ids, the requirement in a few words")


class Remedy(StrEnum):
    """What to do about a limit, the simplest first."""

    GO_ON = "go_on"  # nothing stops one worker
    GUIDE = "guide"  # look something up, or try another approach
    FRESH_WORKER = "fresh_worker"  # a new session goes on from a handover note
    BUDGET = "budget"
    REVIEW_CONTRACT = "review_contract"
    ASK_USER = "ask_user"
    SPLIT = "split"


class ReuseChoice(Model):
    """S4's decision on one library item it was shown (sutra/library). The rest is filled in by Sutra."""

    item_id: str = Field(description="The item's id, as listed under 'What we already have'")
    use: Literal["use", "adapt", "ignore"] = Field(description="use it as it is, adapt it, or ignore it")
    why: str = Field(description="One sentence")
    kind: str = Field(default="", description="Set by Sutra; leave empty")
    title: str = Field(default="", description="Set by Sutra; leave empty")
    from_project: str = Field(default="", description="Set by Sutra; leave empty")
    path: str = Field(default="", description="Set by Sutra; leave empty")  # its page under inputs/library/
    facts: str = Field(default="", description="Set by Sutra; leave empty")


class S4Analysis(Model):
    """Activities, the axes the work differs along and how well one worker fits it, or the impact of a change."""

    activities: list[Activity]
    axes: list[Axis] = Field(default_factory=list, description="The one that matters most here first")
    fit: Fit | None = None  # a measure of difficulty for the log; it decides nothing
    limits: list[Limit] = Field(default_factory=list, description="What stops one worker from doing the job well. Empty "
                                "when nothing does: the normal case")
    remedy: Remedy | None = Field(default=None, description="The simplest thing that deals with the limits; go_on when "
                                  "there are none")
    alone: ResourceEstimate | None = Field(default=None, description="What one worker needs for the whole job, or for "
                                           "what is left of it, also when you advise a split")
    notes: str = ""
    affected_unit_ids: list[UnitId] = Field(
        default_factory=list, description="For change requests: units whose work the change touches"
    )
    reuse: list[ReuseChoice] = Field(default_factory=list, description="Only when the turn lists 'What we already "
                                     "have': one entry per item. Otherwise empty")

    @model_validator(mode="before")
    @classmethod
    def _v1_drivers(cls, data):
        """v0.1 projects recorded `drivers`, a list of names."""
        if isinstance(data, dict) and "drivers" in data:
            data = dict(data)
            old = data.pop("drivers") or []
            data.setdefault("axes", [{"name": str(d)} for d in old])
        return data


# ---------------------------------------------------------------- policy (Q11)
class PolicyLayerKind(StrEnum):
    ORGANISATION = "organisation"
    GOAL_BRIEF = "goal_brief"
    CHILD_IDENTITY = "child_identity"


class Policy(Model):
    """A policy layer. A child's policy may only narrow its parent's (see `narrows`)."""

    kind: PolicyLayerKind
    rules: list[str] = Field(default_factory=list, description="Free-text rules to follow")
    forbidden: list[str] = Field(default_factory=list, description="Things that must not be done")
    allowed_connectors: list[str] = Field(
        default_factory=list, description="MCP server names leaf units may use (docs/cli-facts.md)"
    )
    outbound_requires_approval: bool = True
    scope: str = ""

    def narrows(self, parent: Policy) -> bool:
        """True if this policy grants nothing the parent doesn't.

        Structural check only: connectors must be a subset, every parent prohibition must
        be kept, and outbound approval can't be switched off if the parent requires it.
        Semantic narrowing of free-text rules is checked by S5 when it writes the child identity.
        """
        if not set(self.allowed_connectors) <= set(parent.allowed_connectors):
            return False
        if not set(parent.forbidden) <= set(self.forbidden):
            return False
        if parent.outbound_requires_approval and not self.outbound_requires_approval:
            return False
        return True


# ---------------------------------------------------------------- estimates
class CostDriver(StrEnum):
    VOLUME = "volume"
    REASONING = "reasoning"
    RESEARCH = "research"
    EXECUTION = "execution"  # and iteration
    VERIFICATION = "verification"
    COORDINATION = "coordination"  # and handoff


class EstimateBasis(StrEnum):
    """What an estimate rests on, best first."""

    PAST_OUTCOMES = "past_outcomes"
    OBSERVED_RATES = "observed_rates"
    BREAKDOWN = "breakdown"
    FALLBACK = "fallback"


class EstimatedActivity(Model):
    driver: CostDriver
    work: str = Field(description="At most 10 words")


class ResourceEstimate(Model):
    """What a unit's whole job needs, what is already spent included (own_work: what the unit still has to do itself),
    whatever there is to spend. Code works out what remains. It is never changed to match a budget."""

    minimum: BudgetBundle
    expected: BudgetBundle
    high: BudgetBundle
    activities: list[EstimatedActivity] = Field(description="The few that drive the cost")
    assumptions: str = Field(default="", description="One line")
    uncertainty: str = Field(default="", description="One line: what could move it from expected to high")
    basis: EstimateBasis = Field(description="Comparable past work, rates seen in this run, your breakdown of the "
                                 "activities, or only a fallback guess")
    evidence: str = Field(default="", description="One line")
    shared_risks: list[str] = Field(default_factory=list, description="Short names of risks other units share; the "
                                    "same name in each of them")

    def problems(self) -> list[str]:
        """What makes it unusable; empty when it can be used."""
        out = []
        for name, unit in (("cost_usd", "dollars"), ("turns", "turns"), ("seconds", "seconds")):
            low, mid, high = (getattr(b, name) for b in (self.minimum, self.expected, self.high))
            if low <= 0:
                out.append(f"no work takes 0 {unit}")
            if not low <= mid <= high:
                out.append(f"{unit} must go minimum <= expected <= high, not {low}, {mid}, {high}")
        if any(0 < b.seconds < b.turns for b in (self.minimum, self.expected, self.high)):
            out.append("a turn takes longer than a second: are the seconds minutes?")
        return out


# ---------------------------------------------------------------- contracts (Q7, Q8)
class AcceptanceCriterion(Model):
    id: str
    title: str = Field(default="", description="What a person reads first: at most 12 words")
    description: str
    check: str = Field(
        default="",
        description="How S3* can check it with tools (a command, a file to inspect, a source to fetch). "
        "Empty means an LLM judgement.",
    )
    serves: list[str] = Field(default_factory=list, description="Ids of the criteria of the unit above that this one "
                              "helps to meet. Empty for a project's own criteria")


class InterfaceSpec(Model):
    """An artifact one operational unit provides through S2 (Q37a). Consumers never see the provider."""

    id: str
    name: str
    description: str
    path: str = Field(
        description="Where it will be published, relative to the workspace: <parent unit folder>/_interfaces/<id>/<file>. "
        "Never inside the provider's folder (ADR 0002)."
    )
    shape: dict = Field(default_factory=dict, description="Optional JSON schema the artifact must satisfy")
    provider: str = Field(description="Unit id (or a ProposedChild key inside a proposal)")
    consumers: list[str] = Field(default_factory=list, description="Unit ids (or ProposedChild keys inside a proposal)")


class Contract(Model):
    """Agreement between a parent's S3 and a child unit (Q8, Q41)."""

    id: str
    unit_id: UnitId
    goal: str
    reader: str = Field(default="", description="Who reads or uses the result, and what they need from it")
    acceptance: list[AcceptanceCriterion]
    budget: BudgetBundle
    provides: list[str] = Field(default_factory=list, description="InterfaceSpec ids this unit must publish")
    consumes: list[str] = Field(default_factory=list, description="InterfaceSpec ids delivered to this unit")
    inputs: list[str] = Field(default_factory=list, description="Files the user attached that this unit works from "
                              "(workspace paths under inputs/), as its parent's S3 assigned them")
    notes: str = ""


class ContractDraft(Model):
    """S4's contract for work one unit does alone; root S3 signs it without a call of its own."""

    goal: str = Field(description="One sentence")
    reader: str = Field(default="", description="Who reads or uses the result, and what they need from it")
    acceptance: list[AcceptanceCriterion] = Field(min_length=1)
    estimate: ResourceEstimate | None = Field(default=None, json_schema_extra=ASKED, description="The whole job")


# ---------------------------------------------------------------- splits (Q8, Q25)
FALLBACK_BUDGET = BudgetBundle(cost_usd=1.0, turns=50, seconds=300)  # for a unit nobody gave a usable number for


class ProposedChild(Model):
    key: str = Field(default="", description="Proposal-local id (required whenever the proposal declares interfaces), e.g. 'backend'. In a proposal, InterfaceSpec.provider/consumers "
                     "hold these keys; the engine rewrites them to unit ids when the split is applied.")
    title: str
    goal: str
    reader: str = Field(default="", description="Who reads or uses the result, and what they need from it. Never "
                        "another unit's name")
    acceptance: list[AcceptanceCriterion]
    estimate: ResourceEstimate | None = Field(default=None, json_schema_extra=ASKED, description="What this unit's work "
                                              "needs")
    no_estimate: str = Field(default="", json_schema_extra=NOT_ASKED, description="Why Sutra dropped its estimate")
    budget: BudgetBundle = Field(json_schema_extra=NOT_ASKED)  # what it is given; its estimate's expected at first
    provides: list[str] = Field(default_factory=list)
    consumes: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list, description="Workspace paths (under inputs/) of the attached files "
                              "this child needs; copied into its contract")

    @model_validator(mode="before")
    @classmethod
    def _expected_is_the_budget(cls, data):
        if not isinstance(data, dict) or data.get("budget") is not None:
            return data
        e = data.get("estimate")
        expected = e.get("expected") if isinstance(e, dict) else e.expected if e is not None else None
        return {**data, "budget": expected or BudgetBundle.zero()}

    def estimate_problems(self) -> list[str]:
        """A child with only a budget is an old answer, not a mistake."""
        if self.estimate is not None:
            return self.estimate.problems()
        return ["none was given"] if self.budget == BudgetBundle.zero() else []

    def usable(self) -> ProposedChild:
        """This child without an unusable estimate, and why. It keeps the budget it came with; money or turns nobody
        gave a number for are the fallback's."""
        problems = self.estimate_problems()
        if not problems:
            return self
        given = {k: getattr(self.budget, k) or getattr(FALLBACK_BUDGET, k) for k in BudgetBundle.model_fields}
        return self.model_copy(update={"estimate": None, "no_estimate": "; ".join(problems),
                                       "budget": BudgetBundle(**given)})


class SplitProposal(Model):
    """A unit's request to unfold into child units, judged by its parent's S3.

    The root's first structure (Q26) is also expressed as a SplitProposal made by root S3.
    """

    unit_id: UnitId
    reason: str
    driver: str = Field(description="The axis the work is split along, one or two plain words, e.g. skill, country")
    order: str = Field(default="", description="One line: which units start at once, and which wait for what")
    limit: Limit | None = Field(default=None, description="What stops one worker: the reason to split at all")
    settled: str = Field(default="", description="The decisions several parts share, made now and written out (the exact "
                         "names, formats, rules, choices), not that they were made: this text goes into every part's "
                         "contract. Empty when they share nothing")
    children: list[ProposedChild] = Field(min_length=2)
    interfaces: list[InterfaceSpec] = Field(default_factory=list)
    keep_completed_work: str = Field(default="", description="For mid-work splits: what is already done")
    kept: list[str] = Field(default_factory=list, description="Ids of the splitting unit's own criteria that no child "
                            "serves: it meets them itself, with finished work or when it joins the parts")
    join: str = Field(default="", description="One line: how the parts become the whole, and how the whole is tested")
    own_work: ResourceEstimate | None = Field(default=None, json_schema_extra=ASKED, description="What the "
                                              "splitting unit still has to do itself from now on")
    no_own_work: str = Field(default="", json_schema_extra=NOT_ASKED, description="Why Sutra dropped own_work")

    def _own_work_problems(self) -> list[str]:
        if self.own_work is not None:
            return self.own_work.problems()
        old = all(c.estimate is None and not c.no_estimate and not c.estimate_problems() for c in self.children)
        return [] if old or self.no_own_work else ["none was given"]

    def estimate_problems(self) -> list[str]:
        """What to send back once."""
        return [*(f"\"{c.title}\", estimate: {p}" for c in self.children for p in c.estimate_problems()),
                *(f"own_work: {p}" for p in self._own_work_problems())]

    def usable(self) -> SplitProposal:
        """The plan without its unusable estimates, and why each was dropped."""
        own = self._own_work_problems()
        return self.model_copy(update={"children": [c.usable() for c in self.children]} | (
            {"own_work": None, "no_own_work": "; ".join(own)} if own else {}))

    def not_estimated(self) -> list[str]:
        """What to say about each estimate that was dropped or is missing."""
        return [f"no usable estimate for {who}: {why}" for who, why in (
            *((f'"{c.title}"', c.no_estimate) for c in self.children), ("own_work", self.no_own_work)) if why]

    def handed_on(self) -> str:
        """What the plan settled, for the contract of whoever does the work: each part, or the one worker instead."""
        return f"Already decided while planning, keep to it:\n{self.settled.strip()}" if self.settled.strip() else ""

    def need(self, places: int | None = None) -> BudgetBundle:
        """What the plan takes, the only way to total one: money and turns summed over the children; time as their
        `schedule` on `places` calls at once (None: no limit, so the longest chain of children that wait for each
        other's interfaces), then the splitting unit's own work, which mostly waits for them."""
        kids = self.children
        index = {name: i for i, c in enumerate(kids) for name in (c.title, f"child:{c.title}")}
        index |= {c.key: i for i, c in enumerate(kids) if c.key}  # a key wins over another child's title
        after: dict[int, set[int]] = {}  # child -> the children it waits for
        for spec in self.interfaces:
            p = index.get(spec.provider)
            for name in spec.consumers:
                if (c := index.get(name)) is not None and p is not None and c != p:
                    after.setdefault(c, set()).add(p)
        own = self.own_work.expected.seconds if self.own_work else 0
        return BudgetBundle(cost_usd=sum(c.budget.cost_usd for c in kids), turns=sum(c.budget.turns for c in kids),
                            seconds=schedule([c.budget.seconds for c in kids], after, places) + own)


def schedule(seconds: list[int], after: dict[int, set[int]], places: int | None = None) -> int:
    """How long jobs take on `places` places (None: no limit), each starting once the jobs it waits for (`after`) are
    done; when places are short, the longest remaining chain goes first, then the listed order. A plan, not a promise.
    A wait that would close a cycle is ignored (`check_proposal` reports it)."""
    waits: dict[int, set[int]] = {i: set() for i in range(len(seconds))}

    def upstream(i: int) -> set[int]:
        found, stack = {i}, [i]
        while stack:
            new = waits[stack.pop()] - found
            found |= new
            stack += new
        return found

    for i, before in sorted(after.items()):
        for p in sorted(before):
            if i not in upstream(p):
                waits[i].add(p)
    chain: dict[int, int] = {}  # a job and the longest chain that waits for it

    def remaining(i: int) -> int:
        if i not in chain:
            chain[i] = seconds[i] + max((remaining(j) for j in waits if i in waits[j]), default=0)
        return chain[i]

    todo, done, now = sorted(waits, key=lambda i: (-remaining(i), i)), set(), 0
    running: dict[int, int] = {}  # job -> when it ends
    while todo or running:
        free = len(todo) if places is None else places - len(running)
        for i in [i for i in todo if waits[i] <= done][:free]:
            todo.remove(i)
            running[i] = now + seconds[i]
        now = min(running.values())
        for i in [i for i, end in running.items() if end == now]:
            del running[i]
            done.add(i)
    return now


class RubricFactor(StrEnum):
    """v0.1's split rubric. Old projects still show their scores; new verdicts follow the fit."""

    COMPLEXITY = "complexity"
    INDEPENDENCE = "independence"
    ENVIRONMENT_DIFFERENCE = "environment_difference"
    DECISION_FREQUENCY = "decision_frequency"
    SPECIALISATION = "specialisation"
    PARALLELISM = "parallelism"
    COORDINATION_OVERHEAD = "coordination_overhead"
    BUDGET_FIT = "budget_fit"


class Verdict(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    COUNTER = "counter"


class SplitWeighing(Model):
    """A split looked at again once its plan exists: is what the plan leaves open still worth dividing?"""

    divide: bool = Field(description="False when settling what the parts share already did most of the job, or when "
                         "what the split buys isn't worth what it adds")
    left: str = Field(description="One line: what is still to be done once the shared decisions are made, and how much of "
                      "the job that is")
    buys: str = Field(default="", description="One line: what the user gets for what the split costs more")
    reason: str = Field(description="One plain line a person reads")
    # set by Sutra, from the plan itself
    alone: BudgetBundle | None = Field(default=None, json_schema_extra=NOT_ASKED)
    divided: BudgetBundle | None = Field(default=None, json_schema_extra=NOT_ASKED)
    extra_calls: int = Field(default=0, json_schema_extra=NOT_ASKED)  # management calls the split adds


class FactorScore(Model):
    factor: RubricFactor
    score: int = Field(ge=1, le=5, description="5 strongly favours splitting")
    note: str


class RubricVerdict(Model):
    """S3's judgement of a split proposal (Q25). Logged in full for future learning."""

    verdict: Verdict
    reason: str = Field(description="A short explanation in plain words; in a reject also what the unit does instead")
    again: bool = Field(default=False, description="Only in a reject: the split is right but its plan isn't. The unit corrects "
                        "the plan as the reason says and proposes again")
    # Not asked of S3 (`structured.schema_of` leaves them out): Sutra copies S4's view in; only v0.1 has scores, only
    # logs from before Sutra worked out every grant itself have a top_up, and only logs from before `again` a counter.
    counter: SplitProposal | None = Field(default=None, json_schema_extra=NOT_ASKED)
    top_up: BudgetBundle | None = Field(default=None, json_schema_extra=NOT_ASKED)
    fit: Fit | None = Field(default=None, json_schema_extra=NOT_ASKED)
    axis: str = Field(default="", json_schema_extra=NOT_ASKED)
    scores: list[FactorScore] = Field(default_factory=list, json_schema_extra=NOT_ASKED)


# ---------------------------------------------------------------- coordination (Q37)
class BoardDecision(Model):
    id: str
    text: str
    tag: str = Field(default="decision", description="'decision' posts get the automatic conflict check")
    posted_by: UnitId = Field(description="Kept for S2 and the UI; never shown to sibling units")


class Conflict(Model):
    id: str
    description: str
    unit_ids: list[UnitId]
    proposed_fix: str = ""
    needs_contract_change: bool = False


# ---------------------------------------------------------------- a role splitting its own decision
class JobPart(Model):
    title: str = Field(description="At most 5 words; a person reads it")
    brief: str = Field(description="What this part does, and what it must know that the inputs it covers don't say")
    covers: list[str] = Field(default_factory=list, description="Ids from the list of what parts can cover")


class JobSplit(Model):
    """A role's answer when one decision is too much to do well in one go: its own job in parts."""

    axis: str = Field(description="One or two plain words: what the job differs along, e.g. area, kind of check")
    reason: str = Field(description="One plain line a person reads: why one go isn't good enough")
    parts: list[JobPart]


# ---------------------------------------------------------------- audit (Q7, Q28, Q32)
class CriterionResult(Model):
    criterion_id: str
    passed: bool
    evidence: str
    how: Literal["ran", "read", "not_possible"] | None = Field(
        default=None, json_schema_extra=ASKED, description="How you checked it: ran = you ran or opened the thing itself "
        "and saw it work; read = you judged it from the files; not_possible = the check needs something you don't have "
        "(evidence says what), so it isn't passed")
    accepted: bool = Field(default=False, json_schema_extra=NOT_ASKED, description="The user accepted it without a check")
    rests_on: list[UnitId] = Field(default_factory=list, description="Only in a focused check, for a criterion you didn't "
                                   "check yourself: the operational units whose own check it rests on")

    @property
    def status(self) -> Literal["passed", "failed", "unverified", "accepted"]:
        if self.how == "not_possible":
            return "accepted" if self.accepted else "unverified"
        return "passed" if self.passed else "failed"


class CopyStep(Model):
    """One line of an integration's copy list: Sutra's own code copies the files, byte for byte."""

    source: str = Field(description="A file, a folder (its contents) or a glob, relative to your folder, e.g. "
                        "\"u-brief/output/\" or \"u-model/output/*.csv\"")
    to: str = Field(default="output/", description="Where it goes, inside output/. End it with / for a folder; a path "
                    "without / at the end renames a single file")


class AuditResult(Model):
    unit_id: UnitId
    level: str = Field(description="'unit' (own S3*) or 'parent' (parent's S3*) or 'root'")
    passed: bool
    results: list[CriterionResult]
    summary: str
    headline: str = Field(default="", description="Set by Sutra: '✓ 6/6' or '✗ failed: <criterion title>'")
    rework_for: list[UnitId] = Field(
        default_factory=list, description="On failure at a parent level: which direct children own the problem"
    )
    plan_fault: str = Field(default="", description="On failure, only when the work follows what was planned or agreed "
                            "(the contract, the split, a shared agreement, a decision) and that itself is wrong: what it "
                            "says, and what the original requirement or the user says instead")
    could_be_better: list[str] = Field(
        default_factory=list, description="Up to three changes that would most improve the result for its reader, the "
        "most valuable first, even when it passes. Each is one line the user could send as a request"
    )


# ---------------------------------------------------------------- follow-ups (Q57, Q58, Q62)
class FollowUpKind(StrEnum):
    QUESTION = "question"
    CHANGE_REQUEST = "change_request"


class FollowUpClassification(Model):
    kind: FollowUpKind
    reason: str
    identity_change: bool = Field(default=False, description="True if the change alters what the product is")


class ChangeRoute(Model):
    """One routing step of a change request (Q64): to an existing child or a new one."""

    at_unit_id: UnitId
    to_existing_child: UnitId | None = None
    new_child: ProposedChild | None = None
    reason: str


# ---------------------------------------------------------------- deliverables (Q45, Q50-52)
class DeliverableType(StrEnum):
    WEB_APP = "web_app"
    STATIC_SITE = "static_site"
    SCRIPT = "script"
    DOCUMENT = "document"
    DATA = "data"
    OTHER = "other"


class DeliverableItem(Model):
    name: str
    type: DeliverableType
    entry_point: str = Field(description="Path relative to the root unit's folder, starting with output/ (after publish, the same path resolves relative to the workspace)")
    run_command: str = ""
    setup_steps: list[str] = Field(default_factory=list)
    serve_command: str = Field(default="", description="For web apps: how to start it locally")
    description: str = ""


class DeliverableManifest(Model):
    """Written by the root to output/deliverable.json and audited by root S3*."""

    items: list[DeliverableItem]
    summary: str


# ---------------------------------------------------------------- failure (Q63)
class SuggestedFix(Model):
    title: str
    change_request: str = Field(description="The change request text the user can send as-is")


class FailureAnalysis(Model):
    failed_unit_ids: list[UnitId]
    cause: str = Field(description="One short sentence (about 20 words at most) a person reads first")
    details: str = Field(default="", description="Optional: a few Markdown bullets with what the log shows")
    completed_unit_ids: list[UnitId]
    suggestions: list[SuggestedFix]


# ---------------------------------------------------------------- design approval (docs/intake-redesign.md)
class UnitEdit(Model):
    title: str
    goal: str = Field(default="", description="The unit's one-line goal")


class StructureEdit(Model):
    """The user's edited structure at the design approval (decision 8)."""

    split: bool = Field(description="False: the root does the work itself")
    units: list[UnitEdit] = Field(default_factory=list, description="The child units when split is true")


class QuickFixKind(StrEnum):
    RAISE_BUDGET = "raise_budget"
    USE_UNITS = "use_units"
    SUTRA_DECIDES = "sutra_decides"


class QuickFix(Model):
    kind: QuickFixKind
    label: str = Field(description="Short, e.g. 'Raise the budget to $8'")
    budget: BudgetBundle | None = Field(default=None, description="raise_budget: the new project total")
    units: int | None = Field(default=None, description="use_units: how many units")


class DesignWarning(Model):
    """A user structure that can't be done as stated (decision 11), with its quick fixes."""

    code: str = Field(description="too_few_units | too_deep | limit | differs | not_feasible | underfunded | time "
                      "(old: low_fit, scaled, budget_per_unit)")
    text: str
    fixes: list[QuickFix] = Field(default_factory=list)


# ---------------------------------------------------------------- attachments (docs/attachments.md)
class AttachmentKind(StrEnum):
    IMAGE = "image"
    PDF = "pdf"
    TEXT = "text"
    OFFICE = "office"


class AttachedFile(Model):
    """A file the user attached to a message, copied into the workspace's inputs/ (read-only to units)."""

    path: str = Field(description="Relative to the workspace, e.g. inputs/2026-12-18-101500/mockup.png")
    name: str
    kind: AttachmentKind
    converted: list[str] = Field(default_factory=list, description="Office files: the readable conversions' paths")
    annotated_of: str | None = Field(default=None, description="An annotated image: the original's path")
    note: str = Field(default="", description="A conversion problem; the original is still attached")


class MessageAttachments(Model):
    message_ref: str = Field(description="goal | intake | follow-up:<id> | approval:<id>")
    files: list[AttachedFile]
