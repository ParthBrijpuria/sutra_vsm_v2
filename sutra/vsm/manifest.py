"""The deliverable manifest (Q45, Q50): `output/deliverable.json`, written by the root's work and
checked here before the root can reach Final."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from sutra.core.documents import DeliverableManifest

MANIFEST_PATH = "output/deliverable.json"


def read_manifest(workspace: str | Path) -> tuple[DeliverableManifest | None, list[str]]:
    """The manifest and the problems with it (missing file, bad JSON, wrong shape, missing entry points)."""
    root = Path(workspace)
    path = root / MANIFEST_PATH
    if not path.is_file():
        return None, [f"{MANIFEST_PATH} does not exist"]
    try:
        manifest = DeliverableManifest.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (ValueError, ValidationError) as e:
        return None, [f"{MANIFEST_PATH} is not a valid deliverable manifest: {e}".splitlines()[0]]
    problems = []
    if not manifest.items:
        problems.append(f"{MANIFEST_PATH} lists no deliverables")
    for item in manifest.items:
        if not (root / item.entry_point).exists():
            problems.append(f"entry point of '{item.name}' not found: {item.entry_point}")
    return manifest, problems
