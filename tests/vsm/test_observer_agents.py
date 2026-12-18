"""The observer's agents (docs/observer.md) with a fake runner: what they send, and what they keep."""

from __future__ import annotations

from dataclasses import dataclass, field

from sutra.observer.agents import ask, caption, caption_message
from sutra.observer.documents import CAPTION_MAX, Answer, CallSummary, CaptionBatch, Evidence, LaneCard, StepCaption


@dataclass
class FakeRunner:
    answer: object
    calls: list = field(default_factory=list)

    async def run(self, prompt, message, *, model, schema, tools, max_cost_usd):
        self.calls.append({"prompt": prompt, "message": message, "model": model, "schema": schema, "tools": tools,
                           "max_cost_usd": max_cost_usd})
        return self.answer, 0.01


from datetime import UTC, datetime

import pytest

ctxmod = pytest.importorskip("sutra.observer.context")  # Engine's; skipped until it lands on main
AskContext, CaptionContext, Step, StepContext = (ctxmod.AskContext, ctxmod.CaptionContext, ctxmod.Step,
                                                 ctxmod.StepContext)

TS = datetime(2026, 12, 18, tzinfo=UTC)


def step(step_id, kind, **kw):
    return Step(step_id=step_id, kind=kind, seq_from=kw.pop("seq", 1), seq_to=kw.pop("seq", 1), ts_start=TS, **kw)


STEPS = [
    StepContext(step=step("call:c-1", "call", call_id="c-1", role="s3*", unit_id="u-menu", title="Audit · 1 of 5 failed",
                          trouble="red"), lane_key="u-root/unit:u-menu",
                events=[{"seq": 99, "type": "audit_completed"}], transcript="x" * 20000),
    StepContext(step=step("ev:100", "code", unit_id="u-menu", title="Rework routed", trouble="amber"),
                lane_key="u-root/unit:u-menu", events=[{"seq": 100, "type": "rework_routed"}]),
]


def cctx(steps=STEPS, **kw):
    return CaptionContext(project_id="p1", goal="A two-page cafe site", identity_summary="Menu and about pages.",
                          steps=steps, lanes={"u-root/unit:u-menu": "Menu page"}, **kw)


async def test_caption_sends_the_steps_and_keeps_only_this_batch():
    batch = CaptionBatch(
        steps=[StepCaption(step_id="call:c-1", importance="detail", caption="Menu audit failed m3: the about link"),
               StepCaption(step_id="ev:100", importance="key", caption="Menu page sent back: " + "y" * 300),
               StepCaption(step_id="ev:999", importance="key", caption="not in this batch")],
        cards=[LaneCard(lane_key="u-root/unit:u-menu", line="Built menu.html; failed the link check once"),
               LaneCard(lane_key="u-root/elsewhere", line="?")],
        summaries=[CallSummary(call_id="c-1", asked="Audit menu.html", did="Ran the greps", decided="Fail m3",
                               produced="audit_completed"),
                   CallSummary(call_id="c-9", asked="?", did="?", decided="?", produced="?")])
    runner = FakeRunner(batch)
    out = await caption(runner, cctx(max_cost_usd=0.02))
    call = runner.calls[0]
    assert (call["model"], call["tools"], call["schema"], call["max_cost_usd"]) == ("haiku", "none", CaptionBatch, 0.02)
    assert "_common" not in call["prompt"] and "S3 manages control" in call["prompt"]  # the rule against generic text
    assert "call:c-1" in call["message"] and "[trimmed]" in call["message"] and len(call["message"]) < 9000
    assert [c.step_id for c in out.steps] == ["call:c-1", "ev:100"]
    assert out.steps[0].importance == "key"  # trouble is always key
    assert len(out.steps[1].caption) <= CAPTION_MAX
    assert [c.lane_key for c in out.cards] == ["u-root/unit:u-menu"] and [s.call_id for s in out.summaries] == ["c-1"]
    assert await caption(FakeRunner(batch), cctx(steps=[])) == CaptionBatch()  # nothing new: no call


async def test_ask_uses_the_tools_and_covers_only_what_it_saw():
    answer = Answer(answer_md="The low-budget signal came after Menu's third rework (seq 144).",
                    evidence=[Evidence(kind="event", ref="145", label="seq 145 signal")], as_of_seq=500)
    runner = FakeRunner(answer)
    ctx = AskContext(project_id="p1", goal="g", place="run", question="What caused the algedonic signal?",
                     as_of_seq=216, history=[{"role": "user", "text_md": "Hi"}])
    out = await ask(runner, ctx)
    call = runner.calls[0]
    assert (call["model"], call["tools"], call["schema"], call["max_cost_usd"]) == ("sonnet", "observer", Answer, 0.40)
    assert "What caused the algedonic signal?" in call["message"] and "as of seq 216" in call["message"]
    assert "I can't find that in the log" in call["prompt"] and "query_events" in call["prompt"]
    assert out.as_of_seq == 216 and out.evidence[0].ref == "145"
