"""What the intake does with a reused library item (the library itself: tests/library)."""

import pytest

from sutra.core import events as ev
from sutra.core.documents import AcceptanceCriterion, Activity, ComplexityDriver, ReuseChoice, S4Analysis
from sutra.core.domain import ProjectStatus
from sutra.vsm.decisions import FirstStructure
from sutra.vsm.drivers.intake import S3IntakeDriver

from vsm_helpers import FIXED_TS, ScriptedRunner, estimate, make_view, unit


@pytest.mark.parametrize("use, inputs", [("adapt", ["inputs/library/x/x.md"]), ("ignore", [])])
async def test_a_root_that_works_alone_gets_the_reused_items_as_inputs(use, inputs):
    analysis = S4Analysis(activities=[Activity(name="Convert", description="d")], drivers=[ComplexityDriver.TECHNOLOGY],
                          reuse=[ReuseChoice(item_id="lib-1", use=use, why="fits", title="Converter",
                                             path="inputs/library/x/x.md" if use != "ignore" else "")])
    r = ScriptedRunner().add("first structure", FirstStructure(
        split=False, estimate=estimate(), root_goal="g", root_acceptance=[AcceptanceCriterion(id="a1", description="It runs")]))
    event = ev.AnalysisRecorded(ts=FIXED_TS, project_id="p1", unit_id="u-root", analysis=analysis)
    view = make_view(unit("u-root", title="Root"), status=ProjectStatus.INTAKE)
    [*_, design] = await S3IntakeDriver(now=lambda: FIXED_TS).handle(event, view, r)
    assert design.structure is None and design.contract.inputs == inputs
    assert "Converter" in r.calls[0].turn.prompt  # S3 reads S4's decisions with the analysis
