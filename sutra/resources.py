"""Data files the app reads at runtime, in the wheel or in a checkout (docs/packaging.md).

The wheel carries them inside the package (pyproject's force-include): `prompts/` becomes
`sutra/prompts/` and the fake CLI scripts `sutra/runner/fake_scripts/`. A checkout keeps them
where they have always been, at the repository root, so dev runs and edits don't change.
"""

from __future__ import annotations

from pathlib import Path

PACKAGE = Path(__file__).resolve().parent


def data_dir(packaged: str, *in_repo: str) -> Path:
    """`sutra/<packaged>` when it exists (an installed wheel), else `<repo>/<in_repo...>`."""
    inside = PACKAGE / packaged
    return inside if inside.is_dir() else PACKAGE.parent.joinpath(*in_repo)


def prompts_dir() -> Path:
    return data_dir("prompts", "prompts")


def fake_scripts_dir() -> Path:
    return data_dir("runner/fake_scripts", "fixtures", "fake_cli", "scripts")
