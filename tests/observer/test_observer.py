"""The observer (docs/observer.md): the step builder, its store, the read-only tools and the meter's cap.
Fakes only: no CLI calls."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from sutra.core.events import parse_event
from sutra.observer.documents import Answer, CallSummary, CaptionBatch, Evidence, LaneCard, StepCaption
from sutra.observer.context import ThreadMessage
from sutra.observer.service import Observer, ObserverCapped
from sutra.observer.steps import build_steps, event_title, flow
from sutra.observer.store import ObserverStore
from sutra.observer.tools import ObserverTools, ToolError
from sutra.store.projection import ProjectState

SPLIT = Path(__file__).resolve().parents[2] / "fixtures" / "events" / "split.jsonl"


def split_state(workspace: Path | None = None) -> ProjectState:
    events = []
    for line in SPLIT.read_text(encoding="utf-8").splitlines():
        ev = parse_event(line)
        if workspace is not None and ev.type == "project_created":
            ev = ev.model_copy(update={"workspace": str(workspace)})
        events.append(ev)
    return ProjectState.from_events(events)


# ---------------------------------------------------------------- steps
def test_steps_are_deterministic_and_cover_every_call():
    s = split_state()
    a, b = build_steps(s), build_steps(s)
    assert [x.model_dump() for x in a] == [x.model_dump() for x in b]
    assert len({x.step_id for x in a}) == len(a)
    calls = {ev.call_id for ev in s.history if ev.type == "agent_call_started"}
    assert {x.call_id for x in a if x.kind == "call"} == calls
    assert all(x.step_id == f"call:{x.call_id}" for x in a if x.kind == "call")
    assert all(x.step_id == f"ev:{x.event_seqs[0]}" for x in a if x.kind == "code")
    # a step's events are its own: no event sits in two steps
    seqs = [q for x in a for q in x.event_seqs]
    assert len(seqs) == len(set(seqs))


def test_lanes_at_root_and_drill_in():
    s = split_state()
    root = flow(s)
    assert [ln.lane_id for ln in root.lanes] == ["you", "s5", "s4", "s3", "s3*", "s2", "unit:u-be", "unit:u-fe",
                                                 "unit:u-csv"]
    lane_ids = {ln.lane_id for ln in root.lanes}
    assert all(x.lane_id in lane_ids for x in root.steps)
    assert {x.lane_id for x in root.steps if x.unit_id in ("u-api", "u-settle")} == {"unit:u-be"}
    be = flow(s, "u-be")
    assert {"unit:u-api", "unit:u-settle"} <= {ln.lane_id for ln in be.lanes}
    assert {x.unit_id for x in be.steps} <= {"u-be", "u-api", "u-settle"}
    with pytest.raises(KeyError):
        flow(s, "u-nope")


def test_trouble_is_forced_key_and_links_are_proven_only():
    s = split_state()
    steps = build_steps(s)
    red = [x for x in steps if x.trouble == "red"]
    assert any(x.title.startswith("Signal") for x in red)
    assert any(x.kind == "call" and x.role == "s3*" for x in red)  # the failed audit
    # a caption that calls trouble "detail" doesn't hide it
    captions = {x.step_id: ("detail", "quiet") for x in steps}
    f = flow(s, captions=captions)
    assert all(x.importance == "key" for x in f.steps if x.trouble or x.is_split)
    assert any(x.importance == "detail" for x in f.steps)
    kinds = {ln.kind for ln in f.links}
    assert {"rework", "unblock", "signal", "approval", "contract"} <= kinds
    visible = {x.step_id for x in f.steps}
    assert all(ln.from_step in visible and ln.to_step in visible for ln in f.links)


def test_a_weighed_split_and_a_reported_limit_have_their_own_titled_key_steps():
    s = split_state()
    last = s.history[-1]
    uid = next(u.id for u in s.units.values() if u.parent_id)
    base = {"ts": last.ts.isoformat(), "project_id": last.project_id}
    limit = {"kind": "missing_tool", "evidence": "no browser"}
    new = [
        {"type": "split_weighed", "unit_id": uid, "decided_by": "x", "weighing": {"divide": False, "left": "", "reason": "small"}},
        {"type": "limit_reported", "unit_id": uid, "report_id": "r1", "limit": limit, "done": "", "left": ""},
        {"type": "agent_call_started", "unit_id": uid, "call_id": "judge", "role": "s3", "session_id": "s", "model": "m", "purpose": "judge limit"},
        {"type": "limit_decided", "unit_id": uid, "report_id": "r1", "remedy": "fresh_worker", "reason": "", "decided_by": "x"},
    ]
    events = [*s.history, *(parse_event(json.dumps({**base, **e, "seq": last.seq + i})) for i, e in enumerate(new, 1))]
    state = ProjectState.from_events(events)
    title = state.units[uid].title
    assert [event_title(state, e) for e in events if e.type in ("split_weighed", "limit_reported", "limit_decided")] == [
        f"Split of {title} compared with one worker: one worker", f"{title} reported a limit: missing tool",
        f"Limit of {title}: fresh worker"]
    steps = build_steps(state)
    holding = {q: x for x in steps for q in x.event_seqs}
    assert all(holding[last.seq + i].importance == "key" for i in (1, 2, 4))
    links = [(ln.from_step, ln.to_step) for ln in flow(state, uid).links if ln.kind == "limit"]
    assert links == [(holding[last.seq + 2].step_id, "call:judge")]


# ---------------------------------------------------------------- store
def test_store_round_trip_and_meter(tmp_path):
    st = ObserverStore(tmp_path / ".sutra" / "observer.db", default_cap_usd=1.0)
    assert not st.has_data("p")
    st.put_captions("p", [("call:c1", "key", "S5 framed the goal")])
    st.put_cards("p", [("u-root/s5", "Framed the goal")], 10)
    st.put_summary("p", "c1", asked="a", did="d", decided="x", produced="y")
    st.set_captioned_through("p", 10)
    assert st.captions("p") == {"call:c1": ("key", "S5 framed the goal")}
    assert st.cards("p") == {"u-root/s5": "Framed the goal"}
    assert st.summary("p", "c1")["did"] == "d" and st.summary("p", "c2") is None
    assert st.has_data("p") and st.captioned_through("p") == 10
    assert st.charge("p", "caption", 0.6).capped is False
    assert st.charge("p", "ask", 0.4).capped is True
    assert st.raise_cap("p", 1).model_dump() == {"spent_usd": 1.0, "cap_usd": 2.0, "capped": False}
    st.add_message("p", "run", ThreadMessage(role="user", text_md="why?"))
    assert [m.text_md for m in st.messages("p", "run")] == ["why?"] and st.messages("p", "call:c1") == []
    assert st.captions("other") == {}  # projects never mix


# ---------------------------------------------------------------- tools: read rules
def test_tools_never_read_sutra_and_mask_secrets(tmp_path):
    (tmp_path / ".sutra").mkdir()
    (tmp_path / ".sutra" / "sutra.db").write_text("x", encoding="utf-8")
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (tmp_path / "config.env").write_text("API_KEY=sk-ant-abcdefghijklmnopqrstuvwxyz0123456789\nmode=dev\n",
                                         encoding="utf-8")
    tools = ObserverTools(tmp_path, "p", state=split_state(tmp_path))
    files = [f["path"] for f in tools.list_files()["files"]]
    assert "app.py" in files and not any(f.startswith(".sutra") for f in files)
    assert [f["path"] for f in tools.list_files("*.py")["files"]] == ["app.py"]
    for bad in (".sutra/sutra.db", "../outside.txt", str(tmp_path.parent / "x.txt")):
        with pytest.raises(ToolError):
            tools.read_file(bad)
    text = str(tools.read_file("config.env"))
    assert "sk-ant-abcdefghijklmnopqrstuvwxyz0123456789" not in text and "mode=dev" in text


# ---------------------------------------------------------------- the service: cap, captions, ask
class FakeAgents:
    CAPTION_MAX_USD = 0.05
    ASK_MAX_USD = 0.40

    def __init__(self, cost: float) -> None:
        self.cost = cost
        self.caption_calls = 0
        self.ask_calls = 0

    async def caption(self, runner, ctx):
        self.caption_calls += 1
        await runner.run("p", "m", model="haiku", schema=CaptionBatch, tools="none", max_cost_usd=ctx.max_cost_usd)
        steps = [StepCaption(step_id=x.step.step_id, importance="detail", caption=f"did {x.step.step_id}")
                 for x in ctx.steps]
        calls = [CallSummary(call_id=x.step.call_id, asked="a", did="d", decided="n", produced="n")
                 for x in ctx.steps if x.step.call_id]
        return CaptionBatch(steps=steps, cards=[LaneCard(lane_key=k, line="busy") for k in ctx.lanes][:1],
                            summaries=calls)

    async def ask(self, runner, ctx):
        self.ask_calls += 1
        await runner.run("p", "m", model="sonnet", schema=Answer, tools="observer", max_cost_usd=ctx.max_cost_usd)
        return Answer(answer_md="Because the audit failed.", as_of_seq=ctx.as_of_seq + 50, evidence=[
            Evidence(kind="event", ref="115", label="signal"), Evidence(kind="step", ref="call:c13", label="audit"),
            Evidence(kind="call", ref="c-nope", label="made up"), Evidence(kind="file", ref=".sutra/sutra.db",
                                                                         label="secret")])


class FakeRunner:
    def __init__(self, agents: FakeAgents) -> None:
        self.agents = agents

    async def run(self, prompt, message, **kw):
        return None, self.agents.cost


def make_observer(tmp_path, cost: float, cap: float = 1.0):
    state = split_state(tmp_path)
    (tmp_path / ".sutra").mkdir(parents=True, exist_ok=True)
    engine = SimpleNamespace(projects={"p": SimpleNamespace(state=state)},
                             settings=SimpleNamespace(observer_cap_usd=cap, observer_models={}))
    agents = FakeAgents(cost)
    return Observer(engine, FakeRunner(agents), agents_module=agents), agents, state


async def test_backfill_captions_everything_and_stops_at_the_cap(tmp_path):
    obs, agents, state = make_observer(tmp_path, cost=0.01)
    frames = []
    obs.listeners.add(lambda pid, f: frames.append(f))
    while await obs.caption_once("p"):
        pass
    store = obs.store("p")
    assert set(store.captions("p")) == {x.step_id for x in build_steps(state)}
    assert store.summary("p", "c13") is not None
    assert {f["kind"] for f in frames} >= {"captions", "cards", "summary", "meter"}
    assert all(f["type"] == "observer" for f in frames)
    # the flow carries captions; trouble stays key
    f = obs.flow("p")
    assert all(x["caption"] for x in f["steps"])
    assert all(x["importance"] == "key" for x in f["steps"] if x["trouble"])

    capped, agents2, _ = make_observer(tmp_path / "b", cost=0.6)
    assert await capped.caption_once("p") is True
    assert await capped.caption_once("p") is False  # 1.2 spent of 1.0: captioning stops
    assert agents2.caption_calls == 2 and capped.meter("p").capped
    assert await capped.caption_once("p") is False and agents2.caption_calls == 2
    with pytest.raises(ObserverCapped):
        await capped.ask("p", "run", "why?")
    capped.raise_cap("p", 1)
    assert not capped.meter("p").capped


async def test_ask_keeps_only_real_evidence_and_records_the_thread(tmp_path):
    obs, agents, state = make_observer(tmp_path, cost=0.2)
    msg = await obs.ask("p", "run", "Why was there a signal?", "call:c13")
    assert {(x["kind"], x["ref"]) for x in msg["evidence"]} == {("event", "115"), ("step", "call:c13")}
    assert msg["role"] == "assistant" and msg["as_of_seq"] == state.last_seq
    assert [m["role"] for m in obs.thread("p", "run")] == ["user", "assistant"]
    assert obs.meter("p").spent_usd == pytest.approx(0.2)
    call_ctx = obs.ask_context("p", "call:c13", "what?", None, [])
    assert call_ctx.call["call_id"] == "c13" and call_ctx.call_events


# ---------------------------------------------------------------- the runner (a stand-in CLI, never the real one)
FAKE_CLI = r'''
import json, sys
sys.stdin.read()
argv = sys.argv[1:]
open(argv[0], "w", encoding="utf-8").write(json.dumps(argv[1:]))
print(json.dumps({"type": "result", "is_error": False, "result": "", "total_cost_usd": 0.0123,
                  "structured_output": {"answer_md": "ok", "evidence": [], "as_of_seq": 7}}))
'''


async def test_runner_runs_outside_the_ledger_with_no_tools(tmp_path):
    import json
    import sys

    from sutra.observer.runner import ClaudeObserverRunner

    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    seen = tmp_path / "argv.json"
    runner = ClaudeObserverRunner([sys.executable, str(script), str(seen)], claude_projects_dir=tmp_path)
    answer, cost = await runner.scope(str(tmp_path), "p").run("system", "question", model="sonnet", schema=Answer,
                                                              tools="observer", max_cost_usd=0.4)
    assert answer.answer_md == "ok" and cost == pytest.approx(0.0123)
    argv = json.loads(seen.read_text(encoding="utf-8"))
    assert argv[argv.index("--tools") + 1] == "" and "--no-session-persistence" in argv
    assert argv[argv.index("--model") + 1] == "sonnet" and argv[argv.index("--max-budget-usd") + 1] == "0.4000"
    assert "--json-schema" in argv and "--mcp-config" in argv and "--strict-mcp-config" in argv
    assert "mcp__sutra-observer__read_file" in argv[argv.index("--allowedTools") + 1]


async def test_flow_resumes_a_stuck_backfill_and_says_why_it_cannot(tmp_path):
    """Real p-d444fced: a /flow on a server with no observer runner wrote progress, and later servers never
    captioned (has_data latched). Any /flow with uncaptioned steps kicks a job; every refusal is logged."""
    import asyncio

    obs, agents, state = make_observer(tmp_path, cost=0.01)
    obs.store("p").set_captioned_through("p", 0)  # the latch: observer data exists, nothing captioned
    obs.flow("p")
    await asyncio.gather(*obs._tasks.values())
    assert agents.caption_calls > 0 and set(obs.store("p").captions("p")) == {x.step_id for x in build_steps(state)}

    idle, _, _ = make_observer(tmp_path / "idle", cost=0.01)
    idle.runner = None
    idle.flow("p")
    assert [kind for _, kind, _ in idle.store("p").errors("p")] == ["caption"]
    assert "no observer runner" in idle.store("p").errors("p")[0][2]

    capped, _, _ = make_observer(tmp_path / "capped", cost=0.01, cap=0.0)
    assert await capped.caption_once("p") is False
    assert "capped" in capped.store("p").errors("p")[0][2]
