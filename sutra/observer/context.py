"""The observer's read model (docs/observer.md): steps, lanes and links built by code, and the contexts handed to
the observer's two agents (captions and ask). Engine owns this file; VSM's agents.py reads it."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

LaneKind = Literal["you", "system", "unit", "work"]
Trouble = Literal["red", "amber"]


class Step(BaseModel):
    """One agent call or one code action, at a canvas level."""

    step_id: str = Field(description="call:<call_id> or ev:<first seq>; stable across rebuilds")
    lane_id: str = Field(default="", description="The lane at the level asked for; '' before a level is chosen")
    kind: Literal["call", "code"]
    call_id: str | None = None
    role: str | None = None
    unit_id: str | None = None
    seq_from: int
    seq_to: int
    ts_start: datetime
    ts_end: datetime | None = None
    title: str
    caption: str | None = None
    importance: Literal["key", "detail"] = "detail"
    trouble: Trouble | None = None
    is_split: bool = False
    event_seqs: list[int] = Field(default_factory=list)
    cost_usd: float = 0.0


class LaneCard(BaseModel):
    line: str | None = None
    stats: dict[str, Any] = Field(default_factory=dict)


class Lane(BaseModel):
    lane_id: str = Field(description="you | s5 | s4 | s3 | s3* | s2 | unit:<unit_id> | work")
    kind: LaneKind
    role: str | None = None
    unit_id: str | None = None
    title: str
    card: LaneCard = Field(default_factory=LaneCard)

    def key(self, level_unit_id: str) -> str:
        """The lane's key in the observer store: <level_unit_id>/<lane_id>."""
        return f"{level_unit_id}/{self.lane_id}"


class Link(BaseModel):
    from_step: str
    to_step: str
    kind: str


class Meter(BaseModel):
    spent_usd: float = 0.0
    cap_usd: float = 1.0
    capped: bool = False


class Flow(BaseModel):
    """GET /observer/flow: the lanes and steps at one canvas level."""

    level_unit_id: str
    lanes: list[Lane]
    steps: list[Step]
    links: list[Link]
    meter: Meter = Field(default_factory=Meter)
    captioned_through_seq: int = 0
    last_seq: int = 0


# ---------------------------------------------------------------- the agents' contexts
class StepContext(BaseModel):
    """A step for the captioner: where it sits, its compact events and (calls) the call's trimmed transcript."""

    step: Step
    lane_key: str = Field(description="<level_unit_id>/<lane_id> of the lane it sits in at its parent's level")
    events: list[dict[str, Any]] = Field(default_factory=list, description="Compact events (type, seq, unit, key fields)")
    transcript: str = Field(default="", description="Calls: the call's transcript text, trimmed to ~6k characters")


class CaptionContext(BaseModel):
    project_id: str
    goal: str
    identity_summary: str = ""
    steps: list[StepContext] = Field(description="The new steps since the last caption job, oldest first")
    cards: dict[str, str] = Field(default_factory=dict, description="Existing card lines of the touched lanes, by lane_key")
    lanes: dict[str, str] = Field(default_factory=dict, description="Title of every touched lane, by lane_key")
    max_cost_usd: float = 0.05


class ThreadMessage(BaseModel):
    role: Literal["user", "assistant"]
    text_md: str
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    as_of_seq: int = 0
    cost_usd: float = 0.0
    ts: datetime | None = None


class AskContext(BaseModel):
    project_id: str
    goal: str
    place: str = Field(description="run | call:<call_id>")
    question: str
    history: list[ThreadMessage] = Field(default_factory=list)
    as_of_seq: int
    selected_step_id: str | None = None
    # place call:<id>: the call preloaded
    call: dict[str, Any] | None = Field(default=None, description="The call's record (role, unit, purpose, cost, seqs)")
    call_summary: dict[str, Any] | None = None
    call_events: list[dict[str, Any]] = Field(default_factory=list)
    call_transcript: str = ""
    # place run: the project-level flow (titles and captions) preloaded
    flow: Flow | None = None
    selected_step: Step | None = None
    max_cost_usd: float = 0.40
