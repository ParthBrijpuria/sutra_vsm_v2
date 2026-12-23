"""The run report says why work was divided or not, and what was done about each limit a worker reported."""

from sutra.core import events as ev
from sutra.core.documents import Limit, LimitKind, Remedy, S4Analysis, SplitProposal, SplitWeighing
from sutra.vsm.report import run_report

from vsm_helpers import History, budget, unit

LIMIT = Limit(kind=LimitKind.TOO_SLOW, evidence="due on Friday", threatens=["c1"])


def test_each_decision_on_dividing_and_each_reported_limit_is_in_the_report():
    h = History()
    h.unit(unit("u-root", title="Root"))
    h.add(ev.AnalysisRecorded, "u-root", analysis=S4Analysis(activities=[], remedy=Remedy.GO_ON))
    proposal = SplitProposal.model_construct(unit_id="u-root", reason="r", driver="part", children=[], limit=LIMIT,
                                             settled="file names", order="", interfaces=[])
    h.events.append(ev.SplitProposed.model_construct(ts=h.events[0].ts, project_id="p1", unit_id="u-root",
                                                     seq=len(h.events) + 1, proposal=proposal, mid_work=True))
    h.add(ev.SplitWeighed, "u-root", decided_by="u-root", weighing=SplitWeighing(
        divide=False, left="little", reason="the plan did most of it", alone=budget(2, 50, 600),
        divided=budget(3, 80, 540), extra_calls=7))
    limit = Limit(kind=LimitKind.MISSING_TOOL, evidence="no browser here")
    for rid in ("r1", "r2"):
        h.add(ev.LimitReported, "u-root", report_id=rid, limit=limit, done="the page.", left="testing it.")
    h.add(ev.LimitDecided, "u-root", report_id="r1", remedy=Remedy.GUIDE, reason="node can test it", decided_by="sutra")
    md = run_report(h.events)
    dividing = md.split("## Decisions on dividing")[1].split("\n## ")[0]
    assert "nothing stops one worker" in dividing and "Simplest remedy: go on" in dividing
    assert "**too slow**: due on Friday (puts at risk: c1)" in dividing
    assert "**one worker**: the plan did most of it" in dividing
    assert "One worker: $2.00, 50 turns, 10 min. Divided: $3.00, 80 turns, 9 min, with 7 more management calls" in dividing
    assert "Already settled: file names" in dividing
    reported = md.split("## Reported limits")[1].split("\n## ")[0]
    assert "**missing tool**: no browser here" in reported
    assert "Decided by sutra: **guide**: node can test it" in reported and reported.count("Not decided") == 1


def test_the_analysis_of_a_proposal_names_the_worker_that_proposed():
    h = History()
    h.unit(unit("u-root", title="Root"))
    h.unit(unit("u-a", parent="u-root", depth=1, title="Quiz"))
    h.add(ev.AnalysisRecorded, "u-root", analysis=S4Analysis(activities=[], limits=[LIMIT], remedy=Remedy.SPLIT))
    h.add(ev.SplitWeighed, "u-a", decided_by="u-root", weighing=SplitWeighing(divide=True, left="", reason="worth it"))
    assert "- Quiz [u-a]: what stops one worker: **too slow**" in run_report(h.events)


def test_an_old_log_has_neither_section():
    h = History()
    h.unit(unit("u-root", title="Root"))
    h.add(ev.AnalysisRecorded, "u-root", analysis=S4Analysis(activities=[]))
    md = run_report(h.events)
    assert "Decisions on dividing" not in md and "Reported limits" not in md
