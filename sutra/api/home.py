"""Sutra's home folder (`~/.sutra/`): user settings (Q53) and the projects registry (Q48).

`SUTRA_HOME` overrides the location (tests, portable installs). Files are written atomically
(temp file + replace) so a crash never leaves half a JSON file behind.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field

from sutra.core.settings import Settings


def sutra_home() -> Path:
    return Path(os.environ.get("SUTRA_HOME") or Path.home() / ".sutra")


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def load_settings(home: Path | None = None) -> Settings:
    path = (home or sutra_home()) / "settings.json"
    if not path.exists():
        return Settings()
    return Settings.model_validate_json(path.read_text(encoding="utf-8"))


def save_settings(settings: Settings, home: Path | None = None) -> None:
    _write_atomic((home or sutra_home()) / "settings.json", settings.model_dump_json(indent=2))


class ProjectEntry(BaseModel):
    id: str
    name: str
    workspace: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ProjectRegistry:
    """`~/.sutra/projects.json`: which projects exist and where their workspaces are."""

    def __init__(self, home: Path | None = None) -> None:
        self.path = (home or sutra_home()) / "projects.json"
        self.entries: dict[str, ProjectEntry] = {}
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for item in data.get("projects", []):
                entry = ProjectEntry.model_validate(item)
                self.entries[entry.id] = entry

    def add(self, entry: ProjectEntry) -> None:
        self.entries[entry.id] = entry
        self._save()

    def remove(self, project_id: str) -> None:
        if self.entries.pop(project_id, None) is not None:
            self._save()

    def _save(self) -> None:
        data = {"projects": [e.model_dump() for e in self.entries.values()]}
        _write_atomic(self.path, json.dumps(data, indent=2))
