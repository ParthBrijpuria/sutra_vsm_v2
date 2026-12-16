from sutra.vsm.s2.shape import check_shape

SCHEMA = {
    "type": "object",
    "required": ["amount", "currency"],
    "additionalProperties": False,
    "properties": {
        "amount": {"type": "integer", "minimum": 0},
        "currency": {"enum": ["INR", "USD"]},
        "tags": {"type": "array", "items": {"type": "string", "minLength": 1}, "maxItems": 2},
    },
}


def test_valid_value_has_no_problems():
    assert check_shape({"amount": 5, "currency": "INR", "tags": ["a"]}, SCHEMA) == []


def test_empty_schema_accepts_anything():
    assert check_shape([1, "x"], {}) == []


def test_reports_each_problem_with_a_path():
    problems = check_shape({"amount": -1, "currency": "EUR", "tags": ["", "b", "c"], "x": 1}, SCHEMA)
    joined = "\n".join(problems)
    assert "$.amount: below minimum 0" in joined
    assert "$.currency: must be one of" in joined
    assert "$.tags: allows at most 2 items" in joined
    assert "$.tags[0]: shorter than 1" in joined
    assert "unexpected key 'x'" in joined


def test_missing_required_and_wrong_type():
    assert check_shape({"currency": "INR"}, SCHEMA) == ["$: missing required key 'amount'"]
    assert check_shape([], SCHEMA) == ["$: expected object, got list"]


def test_bool_is_not_a_number_and_integral_float_is_an_integer():
    assert check_shape(True, {"type": "number"})
    assert check_shape(3.0, {"type": "integer"}) == []
    assert check_shape(3.5, {"type": "integer"})
    assert check_shape(None, {"type": ["string", "null"]}) == []
