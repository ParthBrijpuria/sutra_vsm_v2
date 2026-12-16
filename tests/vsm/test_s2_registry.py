import json

import pytest

from sutra.core.documents import InterfaceSpec
from sutra.vsm.s2.registry import InterfaceRegistry, UnknownInterface

SPEC = InterfaceSpec(
    id="i-api", name="REST API schema", description="OpenAPI for expenses",
    path="units/root/u-be/api.json", shape={"type": "object", "required": ["paths"]},
    provider="u-be", consumers=["u-fe"],
)


def reg() -> InterfaceRegistry:
    r = InterfaceRegistry()
    r.register(SPEC)
    return r


def test_valid_publish():
    r = reg()
    out = r.publish("i-api", "units/root/u-be/api.json", json.dumps({"paths": {}}), provider="u-be")
    assert out.valid and out.problems == [] and not out.changed and out.notify == []
    assert r.is_published("i-api")


def test_shape_violation_is_refused_and_not_published():
    r = reg()
    out = r.publish("i-api", "units/root/u-be/api.json", "{}")
    assert not out.valid
    assert out.problems == ["$: missing required key 'paths'"]
    assert not r.is_published("i-api")


def test_wrong_path_missing_file_and_bad_json():
    r = reg()
    assert "contract says" in r.check("i-api", "elsewhere.json", '{"paths":1}')[0]
    assert r.check("i-api", "units/root/u-be/api.json", None) == ["nothing found at 'units/root/u-be/api.json'"]
    assert r.check("i-api", "units\\root\\u-be\\api.json", "not json")[0].startswith("not valid JSON")


def test_windows_and_dot_paths_are_equivalent():
    r = reg()
    assert r.check("i-api", "./units\\root/u-be/api.json", '{"paths":{}}') == []


def test_only_the_provider_may_publish():
    out = reg().publish("i-api", SPEC.path, '{"paths":{}}', provider="u-fe")
    assert not out.valid and out.problems[0] == "this unit does not provide this interface"


def test_change_notice_when_published_content_changes():
    r = reg()
    r.publish("i-api", SPEC.path, '{"paths":{}}')
    same = r.publish("i-api", SPEC.path, '{"paths":{}}')
    assert not same.changed and same.notify == []
    changed = r.publish("i-api", SPEC.path, '{"paths":{"/x":{}}}')
    assert changed.changed and changed.notify == ["u-fe"]


def test_spec_update_notifies_only_after_publish():
    r = reg()
    assert r.register(SPEC.model_copy(update={"description": "v2"})) == []
    r.publish("i-api", SPEC.path, '{"paths":{}}')
    assert r.register(SPEC.model_copy(update={"description": "v3"})) == ["u-fe"]


def test_unknown_interface():
    with pytest.raises(UnknownInterface):
        reg().publish("nope", "x", "{}")


def test_untyped_interface_only_needs_to_exist():
    r = InterfaceRegistry()
    r.register(SPEC.model_copy(update={"id": "i-doc", "path": "doc.md", "shape": {}}))
    assert r.publish("i-doc", "doc.md", "# anything").valid
