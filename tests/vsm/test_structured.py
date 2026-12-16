import json

from sutra.core.documents import RubricVerdict
from sutra.core.protocols import AgentResult
from sutra.vsm.decisions import ChangePlan, FirstStructure
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.structured import answer_of, json_in_text, schema_of

from vsm_helpers import ScriptedRunner, make_view, unit


def test_schema_is_self_contained_and_keeps_field_names():
    for model in (FirstStructure, RubricVerdict, ChangePlan):
        s = schema_of(model)
        text = json.dumps(s)
        assert "$ref" not in text and "$defs" not in text
        assert '"title": "' not in text.replace('"title": {', "")  # no pydantic title keywords left
    child = schema_of(FirstStructure)["properties"]["structure"]["anyOf"][0]["properties"]["children"]["items"]
    assert "title" in child["properties"] and "title" in child["required"]  # a field called title survives


def test_json_in_text_finds_fenced_then_bare_objects():
    assert json_in_text('Sure!\n```json\n{"a": 1}\n```\nhope that helps') == {"a": 1}
    assert json_in_text('Here: {"a": {"b": "x}y"}} and {"c": 2}') == {"a": {"b": "x}y"}}
    assert json_in_text("a {broken and then {\"ok\": true}") == {"ok": True}
    assert json_in_text("no json here") is None and json_in_text("") is None
    assert json_in_text("[1, 2]") is None


def test_answer_prefers_structured_output():
    r = AgentResult(ok=True, session_id="s", structured={"x": 1}, text='{"x": 2}')
    assert answer_of(r) == {"x": 1}
    assert answer_of(r.model_copy(update={"structured": None})) == {"x": 2}


async def test_decide_reads_an_answer_written_into_prose():
    from sutra.core.documents import FollowUpClassification
    from sutra.core.domain import Role

    class D(BaseDriver):
        role = Role.S5

    r = ScriptedRunner().add("classify follow-up", AgentResult(
        ok=True, session_id="s", text='I think this is a question.\n{"kind": "question", "reason": "asks"}'))
    out = await D().decide(r, make_view(unit("u-root")), "classify_follow_up", FollowUpClassification,
                           purpose="classify follow-up", message="why?", identity="", status="running")
    assert out.kind.value == "question" and r.purposes() == ["classify follow-up"]
