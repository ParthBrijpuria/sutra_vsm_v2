"""The observer's two agents (docs/observer.md; VSM owns this file): captions and ask.

Each builds its message from the context Engine gives it (`sutra/observer/context.py`: CaptionContext, AskContext,
Step, Lane), calls the observer runner (outside MeteredRunner: never the run's budget) and validates the answer.
Contexts are read by field name with fallbacks, so this module doesn't depend on their exact classes.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

from sutra.observer.documents import Answer, CaptionBatch, CallSummary, LaneCard, StepCaption
from sutra.resources import prompts_dir

PROMPTS = prompts_dir()  # sutra/prompts in the wheel, prompts/ in a checkout
CAPTION_MODEL = "haiku"
ASK_MODEL = "sonnet"
CAPTION_MAX_USD = 0.05
ASK_MAX_USD = 0.40
TRANSCRIPT_CHARS = 6000


def load_prompt(name: str, directory: Path | str | None = None) -> str:
    return (Path(directory) if directory else PROMPTS).joinpath(f"{name}.md").read_text(encoding="utf-8").strip()


def _get(obj: Any, *names: str, default: Any = None) -> Any:
    for n in names:
        v = obj.get(n) if isinstance(obj, dict) else getattr(obj, n, None)
        if v is not None:
            return v
    return default


def _plain(obj: Any) -> Any:
    """JSON-friendly form of a Model, dataclass, enum or container."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json", exclude_none=True)
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _plain(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_plain(v) for v in obj]
    if hasattr(obj, "value") and not isinstance(obj, (str, int, float, bool)):
        return obj.value
    return obj


def _json(obj: Any) -> str:
    return json.dumps(_plain(obj), ensure_ascii=False, default=str, separators=(",", ":"))


def _cap(ctx: Any, ceiling: float) -> float:
    left = _get(ctx, "max_cost_usd", "remaining_usd", "remaining_cap_usd")
    return ceiling if left is None else max(0.0, min(ceiling, float(left)))


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n // 2] + "\n…[trimmed]…\n" + text[-n // 2:]


# ---------------------------------------------------------------- captions
def _flat(s: Any) -> dict:
    """A StepContext {step, lane_key, events, transcript} (or a plain step) as one flat dict."""
    inner = _get(s, "step")
    out = dict(_plain(inner)) if inner is not None else {}
    for k in ("lane_key", "events", "transcript", "step_id", "kind", "call_id", "role", "unit_id", "title", "trouble",
              "seq_from", "seq_to"):
        v = _get(s, k)
        if v is not None and (k not in out or inner is None or k in ("lane_key", "events", "transcript")):
            out[k] = _plain(v)
    return out


def _steps(ctx: Any) -> list[dict]:
    return [_flat(s) for s in (_get(ctx, "steps", default=[]) or [])]


def _lanes(ctx: Any) -> dict[str, str]:
    lanes = _get(ctx, "lanes", default={}) or {}
    if isinstance(lanes, dict):
        return {str(k): str(v) for k, v in lanes.items()}
    return {str(_get(l, "lane_key", "key")): str(_get(l, "title", default="")) for l in lanes}


def caption_message(ctx: Any) -> str:
    steps = _steps(ctx)
    lines = [f"Project goal: {_get(ctx, 'goal', 'project_goal', default='(unknown)')}",
             f"What it builds: {_get(ctx, 'identity_summary', 'identity', default='(not formed yet)')}"]
    lanes = _lanes(ctx)
    if lanes:
        lines += ["", "Lanes (lane_key: title):"] + [f"- {k}: {v}" for k, v in lanes.items()]
    cards = _get(ctx, "cards", default={}) or {}
    items = cards.items() if isinstance(cards, dict) else [(_get(c, "lane_key"), _get(c, "line")) for c in cards]
    lines += ["", "Current lane cards (rewrite those your steps change):"] + (
        [f"- {k}: {v}" for k, v in items] or ["(none yet)"])
    lines += ["", f"New steps to caption ({len(steps)}):"]
    for s in steps:
        head = {k: s[k] for k in ("step_id", "kind", "lane_key", "role", "unit_id", "call_id", "title", "trouble",
                                  "is_split", "seq_from", "seq_to", "cost_usd") if s.get(k) not in (None, "", False)}
        lines += ["", "## step " + _json(head), "events: " + _json(s.get("events") or [])]
        transcript = s.get("transcript")
        if transcript:
            lines.append("transcript (trimmed):\n" + _clip(str(transcript), TRANSCRIPT_CHARS))
    lines += ["", "Return a caption for every step above, cards for the lanes these steps touched, and a summary "
              "for every call step."]
    return "\n".join(lines)


def _call_ids(steps: list) -> dict[str, str]:
    """step_id -> call_id for call steps."""
    out = {}
    for s in steps:
        sid = str(_get(s, "step_id", default=""))
        cid = _get(s, "call_id") or (sid.removeprefix("call:") if sid.startswith("call:") else None)
        if cid:
            out[sid] = str(cid)
    return out


def clean_batch(batch: CaptionBatch, ctx: Any) -> CaptionBatch:
    """Only the steps, lanes and calls of this batch; trouble steps are key whatever the model said."""
    steps = _steps(ctx)
    ids = {str(s.get("step_id", "")) for s in steps}
    trouble = {str(s.get("step_id")) for s in steps if s.get("trouble")}
    calls = set(_call_ids(steps).values())
    lanes = set(_lanes(ctx)) | {str(s["lane_key"]) for s in steps if s.get("lane_key")}
    seen: set[str] = set()
    captions: list[StepCaption] = []
    for c in batch.steps:
        if c.step_id in ids and c.step_id not in seen:
            seen.add(c.step_id)
            captions.append(c.model_copy(update={"importance": "key"}) if c.step_id in trouble else c)
    cards = [c for c in batch.cards if not lanes or c.lane_key in lanes]
    summaries: dict[str, CallSummary] = {}
    for s in batch.summaries:
        if s.call_id in calls:
            summaries.setdefault(s.call_id, s)
    return CaptionBatch(steps=captions, cards=list({c.lane_key: c for c in cards}.values()),
                        summaries=list(summaries.values()))


async def caption(runner: Any, ctx: Any, *, prompts_dir: Path | str | None = None) -> CaptionBatch:
    """Caption a batch of new steps (Haiku, no tools)."""
    if not _steps(ctx):
        return CaptionBatch()
    parsed, _cost = await runner.run(load_prompt("observer_caption", prompts_dir), caption_message(ctx),
                                     model=_get(ctx, "model", default=CAPTION_MODEL), schema=CaptionBatch,
                                     tools="none", max_cost_usd=_cap(ctx, CAPTION_MAX_USD))
    batch = parsed if isinstance(parsed, CaptionBatch) else CaptionBatch.model_validate(_plain(parsed))
    return clean_batch(batch, ctx)


# ---------------------------------------------------------------- ask
def ask_message(ctx: Any) -> str:
    place = str(_get(ctx, "place", default="run"))
    as_of = _get(ctx, "as_of_seq", default=0)
    lines = [f"Project goal: {_get(ctx, 'goal', 'project_goal', default='(unknown)')}",
             f"Place: {place} " + ("(a question about this one agent call)" if place.startswith("call:")
                                    else "(a question about the whole run)"),
             f"The log as of seq {as_of} (say so in the answer)."]
    history = _get(ctx, "history", "thread", default=[]) or []
    if history:
        lines += ["", "Earlier in this thread:"]
        for m in history:
            lines.append(f"- {_get(m, 'role', default='?')}: {_get(m, 'text_md', 'text', default='')}")
    for label, names in (("The call", ("call",)),
                         ("The call's summary", ("call_summary", "summary")),
                         ("The call's events", ("call_events", "events")),
                         ("The call's transcript, first page", ("call_transcript", "transcript")),
                         ("The flow at the project level (lanes and captioned steps)", ("flow",)),
                         ("The step the user has selected", ("selected_step", "selected_step_id"))):
        v = _get(ctx, *names)
        if v:
            text = v if isinstance(v, str) else _json(v)
            lines += ["", f"{label}:", _clip(text, 12000)]
    lines += ["", f"Question: {_get(ctx, 'question', default='')}"]
    return "\n".join(lines)


async def ask(runner: Any, ctx: Any, *, prompts_dir: Path | str | None = None) -> Answer:
    """Answer a question about the run (Sonnet with the read-only observer tools), citing the log."""
    parsed, _cost = await runner.run(load_prompt("observer_ask", prompts_dir), ask_message(ctx),
                                     model=_get(ctx, "model", default=ASK_MODEL), schema=Answer,
                                     tools="observer", max_cost_usd=_cap(ctx, ASK_MAX_USD))
    answer = parsed if isinstance(parsed, Answer) else Answer.model_validate(_plain(parsed))
    as_of = int(_get(ctx, "as_of_seq", default=0) or 0)
    if as_of and (not answer.as_of_seq or answer.as_of_seq > as_of):
        answer = answer.model_copy(update={"as_of_seq": as_of})
    return answer


__all__ = ["ASK_MAX_USD", "CAPTION_MAX_USD", "ask", "ask_message", "caption", "caption_message", "clean_batch",
           "load_prompt"]
