"""What the library holds. `data` is the part that differs per kind (see `harvest`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

Kind = Literal["artifact", "method", "lesson"]


class Item(BaseModel):
    id: str
    kind: Kind
    project_id: str
    project_name: str
    title: str
    what: str = Field(description="What it is, in a line or two")
    goal: str = Field(description="The goal it served")
    summary: str = Field(default="", description="The project's identity in one sentence")
    data: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""
    reused: int = Field(default=0, description="How many projects reused it")
    reused_by: list[str] = Field(default_factory=list, description="Their names, newest first")


class Match(BaseModel):
    item: Item
    score: float
    why: str


@dataclass
class Draft:
    """An item about to be stored, with the files to copy: (where it is, its path inside the item)."""

    item: Item
    files: list[tuple[Path, str]] = field(default_factory=list)
