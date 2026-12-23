import random

import pytest

from sutra.core.documents import (
    AcceptanceCriterion, Fit, InterfaceSpec, Policy, PolicyLayerKind, ProposedChild, RubricFactor, RubricVerdict,
    S4Analysis, SplitProposal, Verdict,
)
from sutra.core.domain import BudgetBundle
from sutra.vsm.rubric import (
    check_proposal, check_verdict, enforce_narrowing, fit_problems, normalise_proposal, queue_problems,
)
from sutra.vsm.structured import schema_of

B = BudgetBundle(cost_usd=1, turns=50, seconds=600)
AC = [AcceptanceCriterion(id="c1", description="works")]


def child(title: str, key: str = "") -> ProposedChild:
    return ProposedChild(key=key, title=title, goal=f"{title} goal", acceptance=AC, budget=B)


def iface(iid: str, provider: str, consumers: list[str], path: str = "units/root/u-be/api.json") -> InterfaceSpec:
    return InterfaceSpec(id=iid, name=iid, description="d", path=path, provider=provider, consumers=consumers)


def proposal(children, interfaces=()) -> SplitProposal:
    return SplitProposal(unit_id="whatever", reason="r", driver="technology", children=list(children),
                         interfaces=list(interfaces))


def test_normalise_fills_keys_resolves_refs_and_moves_interface_paths():
    p = normalise_proposal(
        proposal([child("API & storage"), child("Settlement"), child("Settlement")],
                 [iface("i-settle", "child:Settlement", ["api-storage"])]),
        "u-be", "units/root/u-be",
    )
    assert p.unit_id == "u-be"
    assert [c.key for c in p.children] == ["api-storage", "settlement", "settlement-2"]
    spec = p.interfaces[0]
    assert spec.provider == "settlement" and spec.consumers == ["api-storage"]
    assert spec.path == "units/root/u-be/_interfaces/i-settle/api.json"
    assert p.children[1].provides == ["i-settle"] and p.children[0].consumes == ["i-settle"]
    assert check_proposal(p) == []


def test_explicit_keys_are_kept():
    p = normalise_proposal(proposal([child("A", "x"), child("B", "y")], [iface("i", "x", ["y"])]), "u", "units/u")
    assert [c.key for c in p.children] == ["x", "y"] and p.interfaces[0].provider == "x"


def test_check_proposal_finds_problems():
    p = normalise_proposal(proposal([child("A", "a"), child("B", "b")],
                                    [iface("i1", "a", ["b"]), iface("i2", "b", ["a"]), iface("i3", "zz", ["a"]),
                                     iface("i4", "a", [])]), "u", "units/u")
    problems = "\n".join(check_proposal(p))
    assert "cycle" in problems
    assert "unknown child keys ['zz']" in problems
    assert "no consumers" not in problems  # normalise drops it (an output for the parent isn't an interface)


def test_check_verdict():
    ok = RubricVerdict(verdict=Verdict.APPROVE, reason="pays off")
    assert check_verdict(ok) == []
    bad = RubricVerdict(verdict=Verdict.COUNTER, reason=" ")
    problems = "\n".join(check_verdict(bad))
    assert "written reason" in problems and "full counter-proposal" in problems
    stray = ok.model_copy(update={"counter": proposal([child("A"), child("B")])})
    assert "only a counter verdict" in check_verdict(stray)[0]


def test_a_v01_verdict_and_analysis_still_load_and_new_ones_arent_asked_for_scores():
    old = {"scores": [{"factor": f.value, "score": 4, "note": "n"} for f in RubricFactor], "verdict": "approve",
           "reason": "r", "counter": None}
    assert len(RubricVerdict.model_validate(old).scores) == 8
    asked = schema_of(RubricVerdict)["properties"]
    assert set(asked) == {"verdict", "reason", "counter"}
    analysis = S4Analysis.model_validate({"activities": [], "drivers": ["technology", "market"], "notes": ""})
    assert [a.name for a in analysis.axes] == ["technology", "market"] and analysis.fit is None


def test_the_fit_decides():
    low, high = Fit(chance=45, reason="six countries"), Fit(chance=80, reason="one page")
    assert "80%" in fit_problems(high, True)[0] and fit_problems(high, False) == []
    assert "(country)" in fit_problems(low, False, "country")[0] and fit_problems(low, True) == []
    assert fit_problems(None, True) == []  # no estimate (an old project)


def test_a_queue_of_units_is_questioned():
    def links(*pairs):
        return normalise_proposal(proposal([child(t, t) for t in "abc"], [
            iface(f"i{n}", p, list(c)) for n, (p, c) in enumerate(pairs)]), "u", "units/u")
    assert queue_problems(links(("a", "b"), ("b", "c")))  # a, then b, then c
    assert queue_problems(links(("a", "bc"))) == []  # shared work first, then two at once
    assert queue_problems(links()) == []


def test_enforce_narrowing_fixes_any_widening():
    parent = Policy(kind=PolicyLayerKind.CHILD_IDENTITY, rules=["r1"], forbidden=["Spend money", "Email anyone"],
                    allowed_connectors=["claude.ai Gmail"], outbound_requires_approval=True)
    widened = Policy(kind=PolicyLayerKind.ORGANISATION, rules=["focus on UI"], forbidden=[],
                     allowed_connectors=["claude.ai Gmail", "claude.ai Slack"], outbound_requires_approval=False)
    p = enforce_narrowing(widened, parent, scope="React UI")
    assert p.narrows(parent)
    assert p.kind == PolicyLayerKind.CHILD_IDENTITY and p.scope == "React UI"
    assert p.forbidden == ["Spend money", "Email anyone"] and p.rules == ["r1", "focus on UI"]
    assert p.allowed_connectors == ["claude.ai Gmail"] and p.outbound_requires_approval


@pytest.mark.parametrize("seed", range(50))
def test_enforce_narrowing_property(seed):
    rng = random.Random(seed)
    pool = ["a", "b", "c", "d", "e"]
    conns = ["g", "s", "n"]

    def rand_policy() -> Policy:
        return Policy(kind=PolicyLayerKind.CHILD_IDENTITY, rules=rng.sample(pool, rng.randint(0, 3)),
                      forbidden=rng.sample(pool, rng.randint(0, 3)), allowed_connectors=rng.sample(conns, rng.randint(0, 3)),
                      outbound_requires_approval=rng.random() < 0.5)

    parent, proposed = rand_policy(), rand_policy()
    child = enforce_narrowing(proposed, parent, "scope")
    assert child.narrows(parent)
    grandchild = enforce_narrowing(rand_policy(), child, "s2")
    assert grandchild.narrows(child) and grandchild.narrows(parent)
