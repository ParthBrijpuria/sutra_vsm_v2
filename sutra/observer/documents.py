"""What the observer's two agents return (docs/observer.md, "Contracts between threads"; VSM owns this file).

The observer reads a run and never touches it: these documents go to `.sutra/observer.db`, never to the run's log.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from sutra.core.domain import Model

CAPTION_MAX = 140


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


class StepCaption(Model):
    step_id: str = Field(description="The step's id exactly as given (call:<call_id> or ev:<seq>)")
    importance: Literal["key", "detail"] = Field(
        description="key: a user needs it to understand the outcome (decisions, deliverables, handoffs, trouble); "
        "detail: mechanics")
    caption: str = Field(max_length=CAPTION_MAX, description="What happened in this step of this run, plain "
                         f"language, at most {CAPTION_MAX} characters")

    @field_validator("caption", mode="before")
    @classmethod
    def _short(cls, v):  # a model that runs a little long loses the tail, not the whole batch
        return _clip(v, CAPTION_MAX)


class LaneCard(Model):
    lane_key: str = Field(description="The lane's key exactly as given (<level_unit_id>/<lane_id>)")
    line: str = Field(max_length=200, description="One line: what this lane did in this run")

    @field_validator("line", mode="before")
    @classmethod
    def _short(cls, v):
        return _clip(v, 200)


class CallSummary(Model):
    call_id: str
    asked: str = Field(description="What the call was asked to do, one line")
    did: str = Field(description="What it did, one or two lines")
    decided: str = Field(description="What it decided, one line ('nothing' if it made no decision)")
    produced: str = Field(description="What it produced (files, events), one line ('nothing' if none)")


class CaptionBatch(Model):
    steps: list[StepCaption] = Field(default_factory=list)
    cards: list[LaneCard] = Field(default_factory=list)
    summaries: list[CallSummary] = Field(default_factory=list)


class Evidence(Model):
    kind: Literal["step", "event", "call", "file"]
    ref: str = Field(description="step: a step_id; event: the seq; call: the call_id; file: a workspace path")
    label: str = Field(description="A short label for the chip, e.g. 'seq 166 algedonic signal'")


class Answer(Model):
    answer_md: str = Field(description="The answer in Markdown, short; every claim backed by evidence")
    evidence: list[Evidence] = Field(default_factory=list)
    as_of_seq: int = Field(default=0, description="The last event seq the answer covers")


__all__ = ["CAPTION_MAX", "Answer", "CallSummary", "CaptionBatch", "Evidence", "LaneCard", "StepCaption"]
