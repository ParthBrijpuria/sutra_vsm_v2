"""The deliverable manifest (Q45, Q50): `output/deliverable.json`, written by the root's work and
checked here before the root can reach Final."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from sutra.core.documents import DeliverableItem, DeliverableManifest, DeliverableType
from sutra.vsm.structured import schema_of

MANIFEST_PATH = "output/deliverable.json"

# Generated from the model (validated at import), so the prompt can't drift from what Sutra checks.
EXAMPLE = DeliverableManifest(
    summary="A short research report comparing three databases",
    items=[DeliverableItem(name="Research report", type=DeliverableType.DOCUMENT, entry_point="output/report.md",
                           description="Open it in any Markdown viewer")],
)


def manifest_help() -> str:
    """What a unit writing the manifest must know: the exact JSON schema and a minimal valid example."""
    schema = json.dumps(schema_of(DeliverableManifest))
    example = json.dumps(EXAMPLE.model_dump(mode="json"), indent=1)
    types = ", ".join(t.value for t in DeliverableType)
    return (f"The deliverable manifest: write {MANIFEST_PATH} as JSON matching exactly this schema (no other "
            f"fields; type is one of {types}; entry_point is relative to the workspace and must exist; web apps "
            f"give serve_command, scripts give run_command):\n{schema}\n\nA minimal valid example:\n{example}")


def validation_errors(e: ValidationError) -> list[str]:
    """Every error with its field path, e.g. `items.0.type: Input should be 'web_app', ... (got 'pdf')`."""
    out = []
    for err in e.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "(top level)"
        got = err.get("input")
        shown = "" if err["type"] == "missing" or isinstance(got, (dict, list)) else f" (got {json.dumps(got)})"
        out.append(f"{loc}: {err['msg']}{shown}")
    return out


def read_manifest(workspace: str | Path) -> tuple[DeliverableManifest | None, list[str]]:
    """The manifest and the problems with it (missing file, bad JSON, wrong shape, missing entry points)."""
    root = Path(workspace)
    path = root / MANIFEST_PATH
    if not path.is_file():
        return None, [f"{MANIFEST_PATH} does not exist"]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        return None, [f"{MANIFEST_PATH} is not valid JSON: {e}"]
    try:
        manifest = DeliverableManifest.model_validate(raw)
    except ValidationError as e:
        return None, [f"{MANIFEST_PATH} doesn't match the manifest schema: {err}" for err in validation_errors(e)]
    problems = []
    if not manifest.items:
        problems.append(f"{MANIFEST_PATH} lists no deliverables")
    for item in manifest.items:
        if not (root / item.entry_point).exists():
            problems.append(f"entry point of '{item.name}' not found: {item.entry_point}")
    return manifest, problems
