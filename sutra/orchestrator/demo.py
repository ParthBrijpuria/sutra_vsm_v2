"""`DemoRunner`: a stand-in for the Claude CLI that completes any project (`sutra --fake`).

Unlike Runtime's `FakeRunner`, which replays a fixed script, it answers each turn from its role
and purpose and the project's event log, so whatever goal is typed in the UI runs to Ready:
intake (one question, an identity, two activities, what stops one worker), a first structure that splits the root into
two children joined by one interface and is weighed against one worker, child identities, leaf work, audits, integration and the
deliverable manifest, plus questions, change requests, rework and failure analysis.

- Decision turns get a schema-valid answer. The turns VSM checks (audit, first structure, route
  change, route rework, failure analysis, follow-up classification) get answers that pass those
  checks. Any other schema gets a minimal instance built from the schema itself.
- Leaf turns act through the same Sutra tool handlers a real session uses. The leaf writes its
  file, publishes the interfaces it provides (after writing them) and submits. A consumer whose
  input isn't published yet only reports progress and waits for "inputs available".
- Root integration writes `output/result.md` and `output/deliverable.json` in the root's folder
  (`units/root/output/`); VSM publishes that folder to `<workspace>/output/` when the root passes.

Each turn costs `cost_usd` and one turn, and takes `delay_s`, so the UI shows work happening.
It is for UI development and demos only; nothing here decides anything for a real project.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sutra.core import events as e
from sutra.core.api import AgentStep
from sutra.core.documents import RubricFactor
from sutra.core.domain import Role
from sutra.core.protocols import AgentResult, AgentSessionSpec, AgentTurn, EventStore
from sutra.mcp.handlers import SutraToolHandlers, ToolContext
from sutra.orchestrator.engine import ROOT_PATH
from sutra.runner.steps import current_call_id

INTERFACE_ID = "i-notes"
CHILD_SHARE = 0.3  # of the root's allocation, per child (two children fit in the 85% outside the reserve)


LIMIT = {"kind": "too_much_work", "threatens": ["a1"],
         "evidence": "Demo: the sources to gather and the result to write are each a whole job"}
OUTPUT_DIR = "output"
TICKER = f"{OUTPUT_DIR}/ticker.py"
TICKER_CODE = "import time; [(print('tick', i, flush=True), time.sleep(0.25)) for i in range(40)]"


def ticker_command() -> str:
    return f'"{sys.executable}" -c "{TICKER_CODE}"'


class DemoRunner:
    def __init__(self, store: EventStore, *, cost_usd: float = 0.01, delay_s: float = 0.3,
                 tool_handlers: SutraToolHandlers | None = None) -> None:
        self.store = store
        self.tools = tool_handlers or SutraToolHandlers(store)
        self.cost_usd = cost_usd
        self.delay_s = delay_s
        self._stop: dict[str, asyncio.Event] = {}
        self.step_sink: Callable[[AgentStep], Awaitable[None]] | None = None  # live steps, like the real runner's

    async def _step(self, spec: AgentSessionSpec, index: int, kind: str, summary: str, tool: str = "",
                    ok: bool | None = None) -> None:
        """A made-up live step (docs/vsm-view.md), so the UI's step lines work in `sutra --fake`."""
        call_id = current_call_id()
        if self.step_sink is None or call_id is None:
            return
        try:
            await self.step_sink(AgentStep(project_id=spec.project_id, unit_id=spec.unit_id, role=spec.role,
                                           call_id=call_id, index=index, ts=datetime.now(timezone.utc), kind=kind,
                                           tool=tool, tool_use_id="demo-read-contract" if tool else "", summary=summary,
                                           ok=ok))
        except Exception:  # noqa: BLE001  a step must never break the call
            pass

    # ------------------------------------------------------------ AgentRunner
    async def run_turn(self, spec: AgentSessionSpec, turn: AgentTurn, *, resume: bool) -> AgentResult:
        stop = self._stop.setdefault(spec.project_id, asyncio.Event())
        label = _task(turn.purpose or "the task")
        await self._step(spec, 0, "text", f"Demo: working on {label}.")
        await self._step(spec, 1, "tool", "read the contract", tool="mcp__sutra__read_contract")
        if self.delay_s:
            try:
                await asyncio.wait_for(stop.wait(), self.delay_s)
            except TimeoutError:
                pass
        if stop.is_set():
            self._stop.pop(spec.project_id, None)
            return AgentResult(ok=False, session_id=spec.session_id, error="cancelled")
        facts = Facts(await self.store.read(spec.project_id), spec.unit_id)
        purpose = _task(turn.purpose or "").lower()
        structured: Any = None
        text = "Done."
        if spec.role == Role.LEAF:
            text = await self._leaf(spec, facts, purpose)
        elif purpose == "integrate":
            structured = self._integrate(facts)
        elif purpose == "answer question":
            text = (f"This is a demo run (sutra --fake), so the answer is made up: the project "
                    f"{facts.goal!r} has {len(facts.units)} unit(s) so far.")
        elif turn.json_schema is not None:
            structured = self._decide(purpose, facts)
            if structured is None:
                structured = minimal_from_schema(turn.json_schema)
        await self._step(spec, 2, "result", "done", tool="mcp__sutra__read_contract", ok=True)
        return AgentResult(ok=True, session_id=spec.session_id, text=text, structured=structured,
                           cost_usd=self.cost_usd, turns=1, duration_ms=int(self.delay_s * 1000) or 1)

    async def cancel(self, project_id: str, unit_id: str | None = None) -> None:
        if unit_id is None:
            self._stop.setdefault(project_id, asyncio.Event()).set()

    async def discover_connectors(self) -> list[str]:
        return []

    # ------------------------------------------------------------ decisions
    def _decide(self, purpose: str, f: Facts) -> Any:
        goal = f.goal or "the goal"
        ac = [{"id": "a1", "description": f"The deliverable for {goal!r} exists and reads well", "check": ""}]
        match purpose:
            case "intake questions":
                return {"questions": [{"question": "Who will use the result?", "why": "to pitch it right"}]}
            case "identity" | "revise identity":
                return {"tascoi": {"transformation": f"An idea into: {goal}", "actors": ["Sutra units"],
                                   "suppliers": ["The user"], "customers": ["The user"], "owners": ["The user"],
                                   "interveners": ["Organisation policy"]},
                        "statement": f"Turns the user's request into {goal}, within the budget and policy."}
            case "activities" | "change impact" | "audit failures advice" | "split analysis":
                return {"activities": [{"name": "Groundwork", "description": "Gather and outline"},
                                       {"name": "Deliverable", "description": "Write the result"}],
                        "axes": [{"name": "kind of work", "evidence": "Gathering and writing need different skills"}],
                        "fit": {"chance": 60, "reason": "Demo: gathering and writing pull in different directions"},
                        "limits": [LIMIT], "remedy": "split", "alone": f.alone(),
                        "notes": "Demo analysis.",
                        "affected_unit_ids": [c for c in f.children(f.unit_id)][:1]}
            case "first structure":
                share = f.allocation(f.unit_id)
                budget = (share.scaled(CHILD_SHARE).model_dump(mode="json") if share is not None
                          else {"cost_usd": 0.5, "turns": 20, "seconds": 600})
                return {"root_goal": goal, "root_acceptance": ac, "split": True, "structure": {
                    "unit_id": f.unit_id, "reason": "Groundwork and the deliverable are separate work",
                    "driver": "kind of work", "limit": LIMIT, "settled": "The notes are JSON with one list, called notes",
                    "kept": [a["id"] for a in ac], "interfaces": [{
                        "id": INTERFACE_ID, "name": "Notes", "description": "Outline for the deliverable",
                        "path": "notes.json", "provider": "groundwork", "consumers": ["deliverable"]}],
                    "children": [
                        {"key": "groundwork", "title": "Groundwork", "goal": f"Gather and outline {goal}",
                         "acceptance": ac, "budget": budget, "provides": [INTERFACE_ID]},
                        {"key": "deliverable", "title": "Deliverable", "goal": f"Write {goal}",
                         "acceptance": ac, "budget": budget, "consumes": [INTERFACE_ID]}]}}
            case "child identity":
                return {"kind": "child_identity", "rules": ["Stay inside your contract"]}
            case "audit":
                criteria = f.criteria(f.unit_id) or ["a1"]
                return {"unit_id": f.unit_id, "level": "unit", "passed": True, "summary": "Demo audit: all good",
                        "results": [{"criterion_id": c, "passed": True, "evidence": "checked (demo)"}
                                    for c in criteria], "rework_for": [],
                        "could_be_better": ["Add a one-page summary at the top"]}
            case "route rework":
                return {"fix_here": True, "fix_here_reason": "Demo: fix it in the integration", "assignments": []}
            case "route change":  # to the last child, with budget for the work (its leftover went back)
                kids = f.children(f.unit_id)
                share = f.allocation(kids[-1]) if kids else None
                part = share.scaled(0.25).model_dump(mode="json") if share is not None else None
                return {"routes": [{"at_unit_id": f.unit_id, "to_existing_child": kids[-1] if kids else None,
                                    "estimate": part and {"minimum": part, "expected": part, "high": part, "activities": [],
                                                          "basis": "fallback"}, "reason": f.latest_change or "Make the requested change"}]}
            case "classify follow-up":
                text = f.latest_follow_up
                kind = "question" if text.strip().endswith("?") else "change_request"
                return {"kind": kind, "reason": "Demo: a question if it ends with '?'"}
            case "failure analysis":
                return {"failed_unit_ids": [], "completed_unit_ids": [], "cause": "Demo failure analysis",
                        "suggestions": [{"title": "Try again smaller", "change_request": "Finish with a shorter result"}]}
            case "decision check":
                return {"conflicts": False, "conflicting_ids": [], "description": "", "proposed_fix": ""}
            case "weigh split":
                return {"divide": True, "left": "Demo: all the gathering and all the writing",
                        "buys": "Demo: each part gets a worker's full attention", "reason": "Demo: the parts share only the notes"}
            case "judge split":
                return {"scores": [{"factor": x.value, "score": 3, "note": "demo"} for x in RubricFactor],
                        "verdict": "reject", "reason": "Demo: keep working as one unit"}
        return None

    # ------------------------------------------------------------ work
    async def _leaf(self, spec: AgentSessionSpec, f: Facts, purpose: str) -> str:
        ctx = ToolContext(project_id=spec.project_id, unit_id=spec.unit_id, role=Role.LEAF)
        ws = Path(f.workspace)
        if purpose == "improve":
            return json.dumps({"changed": False, "note": "Demo: nothing left to improve"})
        waiting = [i for i in f.consumes(spec.unit_id) if i not in f.published]
        if waiting and purpose != "inputs available":
            await self.tools.call(ctx, "report_progress", {"text": f"Waiting for {', '.join(waiting)}"})
            return json.dumps({"status": "waiting_for_inputs", "note": "waiting for inputs"})
        unit_path = f.unit_paths.get(spec.unit_id, ROOT_PATH)
        title = f.titles.get(spec.unit_id, spec.unit_id)
        is_root = f.parents.get(spec.unit_id) is None  # the root does the work itself: its file is the output
        rel = f"{unit_path}/{OUTPUT_DIR + '/' if is_root else ''}{slug(title) or 'work'}.md"
        write(ws / rel, f"# {title}\n\nDemo output for: {f.contract_goal(spec.unit_id) or f.goal}\n\n"
                        f"Turn: {purpose or 'work'}\n")
        for spec_ in f.provides(spec.unit_id):
            write(ws / spec_["path"], json.dumps({"notes": [f"Notes from {title}"]}) if spec_["path"].endswith(".json")
                  else f"Notes from {title}\n")
            await self.tools.call(ctx, "publish_interface", {"interface_id": spec_["id"], "path": spec_["path"]})
        paths = [rel]
        if is_root:  # it writes the manifest too; entry points are relative to its folder
            paths += self._manifest(ws / unit_path, rel.removeprefix(unit_path + "/"))
        await self.tools.call(ctx, "submit_deliverable", {"summary": f"{title}: done (demo)", "paths": paths})
        return json.dumps({"status": "submitted", "note": "submitted"})

    def _integrate(self, f: Facts) -> dict:
        ws = Path(f.workspace)
        if f.parents.get(f.unit_id) is not None:  # an intermediate unit: just report its children's work
            return {"summary": "Integrated the children's work (demo)", "paths": []}
        parts = [p for c in f.children(f.unit_id) for p in f.delivered.get(c, [])]
        body = "\n\n".join((ws / p).read_text(encoding="utf-8", errors="replace") for p in parts
                           if (ws / p).is_file() and p.endswith(".md"))
        root = ws / f.unit_paths.get(f.unit_id, ROOT_PATH)
        write(root / OUTPUT_DIR / "result.md", f"# {f.goal}\n\n{body or 'Demo result.'}\n")
        return {"summary": "Integrated everything into output/result.md (demo)",
                "paths": ["output/result.md", *self._manifest(root, "output/result.md")]}

    @staticmethod
    def _manifest(root: Path, entry_point: str) -> list[str]:
        """A document plus a script whose Run prints a tick every 0.25 s for 10 s and exits 0, so
        `sutra --fake` exercises Run, Stop and the saved log. One line, and the interpreter by its full
        path, so it runs through cmd.exe with no Python on PATH. Paths are relative to the root's folder."""
        write(root / TICKER, TICKER_CODE + "\n")
        write(root / OUTPUT_DIR / "deliverable.json", json.dumps({
            "summary": "Demo deliverable", "items": [
                {"name": "Result", "type": "document", "entry_point": entry_point,
                 "description": "Made by sutra --fake: placeholder content"},
                {"name": "Ticker", "type": "script", "entry_point": TICKER, "run_command": ticker_command(),
                 "description": "Prints a tick every 0.25 s for 10 s (sutra --fake)"}]}, indent=2))
        return [TICKER, "output/deliverable.json"]


class Facts:
    """What the demo needs from a project's events, folded once per turn."""

    def __init__(self, events: list, unit_id: str) -> None:
        self.unit_id = unit_id
        self.goal = ""
        self.workspace = "."
        self.parents: dict[str, str | None] = {}
        self.titles: dict[str, str] = {}
        self.unit_paths: dict[str, str] = {}
        self.contracts: dict[str, Any] = {}
        self.allocations: dict[str, Any] = {}
        self.interfaces: dict[str, dict] = {}
        self.published: set[str] = set()
        self.delivered: dict[str, list[str]] = {}
        self.latest_follow_up = ""
        self.latest_change = ""
        for ev in events:
            match ev:
                case e.ProjectCreated():
                    self.goal, self.workspace = ev.goal, ev.workspace
                case e.UnitCreated():
                    self.parents[ev.unit_id] = ev.parent_id
                    self.titles[ev.unit_id] = ev.title
                    self.unit_paths[ev.unit_id] = ev.path
                case e.ContractSigned():
                    self.contracts[ev.unit_id] = ev.contract
                case e.BudgetAllocated():
                    self.allocations.setdefault(ev.unit_id, ev.amount)
                case e.InterfaceRegistered():
                    self.interfaces[ev.interface.id] = ev.interface.model_dump(mode="json")
                case e.InterfacePublished() if ev.valid:
                    self.published.add(ev.interface_id)
                case e.DeliverableSubmitted():
                    self.delivered[ev.unit_id] = list(ev.paths)
                case e.FollowUpReceived():
                    self.latest_follow_up = ev.text
                case e.ChangeRequestStarted():
                    self.latest_change = next((x.text for x in events if isinstance(x, e.ChangeRequestQueued)
                                               and x.change_request_id == ev.change_request_id), "")

    @property
    def units(self) -> list[str]:
        return list(self.parents)

    def children(self, unit_id: str) -> list[str]:
        return [u for u, p in self.parents.items() if p == unit_id]

    def allocation(self, unit_id: str):
        return self.allocations.get(unit_id)

    def alone(self) -> dict | None:
        """One worker's estimate for the whole job: made up, like the children's."""
        share = self.allocations.get(self.unit_id)
        part = share.scaled(1.5 * CHILD_SHARE).model_dump(mode="json") if share is not None else None
        return part and {"minimum": part, "expected": part, "high": part, "activities": [], "basis": "fallback"}

    def criteria(self, unit_id: str) -> list[str]:
        c = self.contracts.get(unit_id)
        return [a.id for a in c.acceptance] if c is not None else []

    def contract_goal(self, unit_id: str) -> str:
        c = self.contracts.get(unit_id)
        return c.goal if c is not None else ""

    def provides(self, unit_id: str) -> list[dict]:
        return [i for i in self.interfaces.values() if i["provider"] == unit_id]

    def consumes(self, unit_id: str) -> list[str]:
        return [i["id"] for i in self.interfaces.values() if unit_id in i["consumers"]]


def _task(purpose: str) -> str:
    """What a call is for, the same when it repeats one."""
    return purpose.removesuffix(" (repair)").removesuffix(" (replan)").strip()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def minimal_from_schema(schema: dict, root: dict | None = None) -> Any:
    """The smallest instance of a JSON schema: required properties only, first enum value or
    union branch, one item when an array needs at least one, and minimums for numbers."""
    root = root or schema
    if "$ref" in schema:
        name = schema["$ref"].split("/")[-1]
        return minimal_from_schema((root.get("$defs") or root.get("definitions") or {})[name], root)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    if "default" in schema:
        return schema["default"]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [o for o in schema[key] if o.get("type") != "null"] or schema[key]
            return minimal_from_schema(options[0], root)
    if "allOf" in schema:
        return minimal_from_schema(schema["allOf"][0], root)
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "null")
    match kind:
        case "object":
            props = schema.get("properties", {})
            return {k: minimal_from_schema(props[k], root) for k in schema.get("required", []) if k in props}
        case "array":
            n = schema.get("minItems", 0)
            return [minimal_from_schema(schema.get("items", {}), root) for _ in range(n)]
        case "string":
            return "demo".ljust(schema.get("minLength", 0), "o")
        case "integer":
            return int(schema.get("minimum", 1))
        case "number":
            return float(schema.get("minimum", 1))
        case "boolean":
            return False
        case "null":
            return None
    return {}
