import pytest

from sutra.core.domain import Role
from sutra.vsm.prompts import ROLE_FILES, TemplateError, load_template, parse_sections, render

SYSTEM_VALUES = {"unit_title": "Backend", "depth": 1, "max_depth": 3}

EXPECTED_TURNS = {
    Role.S5: {"intake_questions", "identity", "child_identity", "classify_follow_up", "answer_question",
              "settle_escalation", "revise_identity"},
    Role.S4: {"activities", "split_analysis", "impact", "audit_failures", "failure"},
    Role.S3: {"first_structure", "write_structure", "judge_split", "integrate", "route_rework", "route_change", "review_criterion", "amend_criteria",
              "decide_conflict"},
    Role.S3_STAR: {"audit"},
    Role.S2: {"check_decision", "resolve_conflict"},
    Role.LEAF: {"start", "unblocked", "rework", "change_request", "notice", "split_decided", "continue", "guidance", "approval"},
}


@pytest.mark.parametrize("role", list(ROLE_FILES))
def test_every_role_has_a_system_prompt_with_only_fixed_placeholders(role):
    t = load_template(role)
    text = t.render_system(**SYSTEM_VALUES)
    assert "{{" not in text
    assert "Units never know their siblings exist" in text  # common preamble is included
    assert "Backend" in text


@pytest.mark.parametrize("role", list(ROLE_FILES))
def test_every_turn_renders_when_all_placeholders_are_given(role):
    t = load_template(role)
    assert set(t.turns) == EXPECTED_TURNS[role]
    for name in t.turns:
        values = {p: f"<{p}>" for p in t.turn_placeholders(name)}
        out = t.render_turn(name, **values)
        assert "{{" not in out and out.strip()


def test_missing_placeholder_fails_loudly():
    t = load_template(Role.S5)
    with pytest.raises(TemplateError, match="goal"):
        t.render_turn("intake_questions", goal_brief="x", organisation_policy="y")


def test_unknown_turn():
    with pytest.raises(TemplateError):
        load_template(Role.S4).render_turn("nope")


def test_rubric_lists_all_eight_factors():
    from sutra.core.documents import RubricFactor

    system = load_template(Role.S3).render_system(**SYSTEM_VALUES)
    for factor in RubricFactor:
        assert f"- {factor.value}:" in system


def test_parse_and_render_helpers():
    system, turns = parse_sections("## system\nhi {{a}}\n\n## turn: go\nrun {{ b }}\n")
    assert system == "hi {{a}}" and turns == {"go": "run {{ b }}"}
    assert render("x {{ b }}\n\n\n\ny", {"b": 1}) == "x 1\n\ny\n"
    with pytest.raises(TemplateError):
        parse_sections("## system\na\n## system\nb")
