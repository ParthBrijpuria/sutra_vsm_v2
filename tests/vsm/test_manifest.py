import json

from sutra.core.documents import DeliverableManifest
from sutra.vsm.manifest import EXAMPLE, MANIFEST_PATH, manifest_help, read_manifest


def write(tmp_path, value, legacy=False) -> None:
    f = tmp_path / MANIFEST_PATH if legacy else tmp_path / "units/root" / MANIFEST_PATH
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")


def test_every_validation_error_is_reported_with_its_field_path(tmp_path):
    write(tmp_path, {"items": [{"name": "R", "type": "pdf", "path": "r.md"}]})
    manifest, problems = read_manifest(tmp_path)
    assert manifest is None
    text = "\n".join(problems)
    assert len(problems) == 4
    for expected in ("summary: Field required", "items.0.type: Input should be", '(got "pdf")',
                     "items.0.entry_point: Field required", "items.0.path: Extra inputs are not permitted"):
        assert expected in text


def test_bad_json_and_missing_file(tmp_path):
    assert read_manifest(tmp_path)[1][0].startswith(f"units/root/{MANIFEST_PATH} does not exist")
    write(tmp_path, "{not json")
    assert read_manifest(tmp_path)[1][0].startswith(f"units/root/{MANIFEST_PATH} is not valid JSON")


def test_only_the_root_folder_counts_not_the_workspace_copy(tmp_path):
    write(tmp_path, {"summary": "s", "items": [{"name": "R", "type": "document", "entry_point": "output/r.md"}]},
          legacy=True)  # <workspace>/output/deliverable.json is the published copy, never read
    assert read_manifest(tmp_path)[1][0].startswith(f"units/root/{MANIFEST_PATH} does not exist")
    write(tmp_path, {"summary": "s", "items": [{"name": "R", "type": "document", "entry_point": "output/r.md"}]})
    assert read_manifest(tmp_path)[1] == ["entry point of 'R' not found: output/r.md"]
    (tmp_path / "units/root/output/r.md").write_text("x")
    assert read_manifest(tmp_path)[1] == []


def test_help_carries_the_schema_and_a_valid_example():
    help_text = manifest_help("C:/w/units/root")
    assert "deliverable.json" in help_text and "check_manifest" in help_text
    assert '"entry_point"' in help_text and '"additionalProperties": false' in help_text
    example = json.loads(help_text.split("A minimal valid example:\n", 1)[1].split("\n\n", 1)[0])
    assert DeliverableManifest.model_validate(example) == EXAMPLE


def test_commands_and_setup_steps_must_be_single_lines(tmp_path):
    (tmp_path / "units/root/output").mkdir(parents=True)
    (tmp_path / "units/root/output/app.py").write_text("x")
    write(tmp_path, {"summary": "s", "items": [{
        "name": "App", "type": "script", "entry_point": "output/app.py",
        "run_command": "pip install -r req.txt\npython output/app.py",
        "serve_command": "python -m http.server\r\n",  # a trailing newline alone is fine
        "setup_steps": ["python -m venv .venv", "cd output\r\npip install flask"]}]})
    problems = read_manifest(tmp_path)[1]
    assert problems == [
        "run_command of 'App' must be a single line; put each step in setup_steps",
        "setup_steps.1 of 'App' must be a single line; put each step in setup_steps",
    ]
    assert "must be a single line" in manifest_help()
