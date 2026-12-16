"""Real s8: root S3's first structure modelled each child's file for the root as an interface with no consumers
("poem-file", "facts-file"). The repair turn kept them, so the decision failed ("interface 'poem-file' has no
consumers; interface 'facts-file' has no consumers") and the project stalled. Harmless structural slips are now
fixed in code, with a note, and only real contradictions cost a repair turn."""

from sutra.core import events as ev
from sutra.core.documents import AcceptanceCriterion, InterfaceSpec, ProposedChild, S4Analysis, SplitProposal
from sutra.core.domain import BudgetBundle, ProjectStatus
from sutra.vsm.decisions import FirstStructure
from sutra.vsm.drivers.intake import S3IntakeDriver
from sutra.vsm.rubric import check_proposal, normalise_proposal

from vsm_helpers import FIXED_TS, ScriptedRunner, make_view, unit


def c(cid, text):
    return AcceptanceCriterion(id=cid, description=text, check="")


def kid(key, title, file):
    return ProposedChild(key=key, title=title, goal=f"Write output/{file}", acceptance=[c(f"{key}-1", f"{file} exists")],
                         budget=BudgetBundle(cost_usd=0.3, turns=30, seconds=600))


def out_iface(iid, provider, file, consumers=()):
    return InterfaceSpec(id=iid, name=iid, description=f"{file} for the root", path=f"output/{file}",
                         provider=provider, consumers=list(consumers))


S8 = SplitProposal(unit_id="?", reason="two independent files", driver="technology",
                   children=[kid("poem", "Poem", "poem.md"), kid("facts", "Facts", "facts.md")],
                   interfaces=[out_iface("poem-file", "poem", "poem.md"), out_iface("facts-file", "facts", "facts.md")])


def test_interfaces_with_no_consumers_are_dropped_with_a_note():
    fixes: list[str] = []
    p = normalise_proposal(S8, "u-root", "units/root", fixes=fixes)
    assert p.interfaces == [] and all(not k.provides and not k.consumes for k in p.children)
    assert check_proposal(p, BudgetBundle(cost_usd=1, turns=100, seconds=2400)) == []
    assert len(fixes) == 2 and "'poem-file' had no consumers" in fixes[0] and "child's deliverable" in fixes[0]


def test_other_harmless_slips_are_fixed_and_contradictions_stay():
    fixes: list[str] = []
    messy = SplitProposal(unit_id="?", reason="r", driver="technology",
                          children=[kid("a", "A", "a.md"), kid("b", "B", "b.md")],
                          interfaces=[out_iface("x", "a", "x.json", ["b", "b", "a", "root"]),
                                      out_iface("x", "b", "y.json", ["a"])])
    p = normalise_proposal(messy, "u-root", "units/root", fixes=fixes)
    assert [(i.id, i.provider, i.consumers) for i in p.interfaces] == [("x", "a", ["b"]), ("x-2", "b", ["a"])]
    assert p.interfaces[1].path == "units/root/_interfaces/x-2/y.json"
    assert any("dropped consumer 'root'" in f for f in fixes) and any("renamed 'x-2'" in f for f in fixes)
    assert any("cycle" in pr for pr in check_proposal(p))  # a real contradiction: a -> b -> a
    unknown = SplitProposal(unit_id="?", reason="r", driver="technology",
                            children=[kid("a", "A", "a.md"), kid("b", "B", "b.md")],
                            interfaces=[out_iface("z", "nobody", "z.json", ["a"])])
    assert "unknown child keys ['nobody']" in "\n".join(check_proposal(normalise_proposal(unknown, "u", "units/u")))


async def test_the_s8_first_structure_passes_without_a_repair_turn():
    fs = FirstStructure(root_goal="poem and facts", root_acceptance=[c("R1", "output/poem.md and output/facts.md exist")],
                        split=True, structure=S8)
    r = ScriptedRunner().add("first structure", fs)
    view = make_view(unit("u-root", title="Root"), status=ProjectStatus.INTAKE,
                     allocated=BudgetBundle(cost_usd=1.2, turns=120, seconds=2400))
    analysis = S4Analysis(activities=[], drivers=[], notes="two files")
    (out,) = await S3IntakeDriver(now=lambda: FIXED_TS).handle(
        ev.AnalysisRecorded(ts=FIXED_TS, project_id="p1", unit_id="u-root", analysis=analysis), view, r)
    assert r.purposes() == ["first structure"]
    assert isinstance(out, ev.DesignProposed) and out.structure.interfaces == []
    assert [k.key for k in out.structure.children] == ["poem", "facts"]
    assert out.analysis.notes.startswith("two files") and "'facts-file' had no consumers" in out.analysis.notes
