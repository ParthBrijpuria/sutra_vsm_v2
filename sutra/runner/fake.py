"""`FakeRunner`: replays scripted runs deterministically (fixtures/fake_cli/README.md).

A script is a JSON list of steps:

    {"match": {...}, "result": {...}, "tool_calls": [{"tool": "...", "input": {...}}],
     "repeat": false, "delay_ms": 0}

Each turn takes the first unused step whose `match` fits. Match keys:

- `role`, `unit_id`, `project_id`: equal to the session spec's values
- `resume`: the `resume` flag of the call
- `purpose`: the turn's purpose (`AgentTurn.purpose` if the contract has it; otherwise a
  case-insensitive substring of the prompt)
- `prompt_contains`: a string or list of strings that must all appear in the prompt
- `has_schema`: whether the turn passed a `json_schema`

The step's `tool_calls` run through `SutraToolHandlers` (so the same events are written as
in a real run), then its `result` becomes the `AgentResult`; `session_id` is filled in
from the spec. `repeat: true` lets a step match any number of times.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sutra.core.protocols import AgentResult, AgentSessionSpec, AgentTurn, RunErrorKind
from sutra.mcp.handlers import SutraToolHandlers, ToolContext

MATCH_KEYS = {"role", "unit_id", "project_id", "resume", "purpose", "prompt_contains", "has_schema"}
STEP_KEYS = {"match", "result", "tool_calls", "repeat", "delay_ms", "note"}

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "fake_cli" / "scripts"


class ScriptError(ValueError):
    """The script is malformed, or a run asked for a turn the script doesn't cover."""


class NoScriptedStep(ScriptError):
    pass


@dataclass
class ScriptStep:
    index: int
    match: dict[str, Any]
    result: dict[str, Any]
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    repeat: bool = False
    delay_ms: int = 0
    used: int = 0

    @classmethod
    def from_dict(cls, index: int, raw: dict[str, Any]) -> ScriptStep:
        if not isinstance(raw, dict):
            raise ScriptError(f"step {index}: must be an object")
        unknown = set(raw) - STEP_KEYS
        if unknown:
            raise ScriptError(f"step {index}: unknown keys {sorted(unknown)}")
        match = raw.get("match") or {}
        bad = set(match) - MATCH_KEYS
        if bad:
            raise ScriptError(f"step {index}: unknown match keys {sorted(bad)}")
        result = dict(raw.get("result") or {})
        result.setdefault("ok", True)
        try:  # fail at load time, not mid-run
            AgentResult.model_validate({"session_id": "x", **result})
        except Exception as exc:  # noqa: BLE001
            raise ScriptError(f"step {index}: invalid result: {exc}") from exc
        calls = raw.get("tool_calls") or []
        for c in calls:
            if not isinstance(c, dict) or "tool" not in c:
                raise ScriptError(f"step {index}: each tool call needs a 'tool'")
        return cls(index, match, result, list(calls), bool(raw.get("repeat")), int(raw.get("delay_ms") or 0))

    def available(self) -> bool:
        return self.repeat or self.used == 0

    def fits(self, spec: AgentSessionSpec, turn: AgentTurn, resume: bool) -> bool:
        m = self.match
        if "role" in m and str(m["role"]) != spec.role.value:
            return False
        if "unit_id" in m and m["unit_id"] != spec.unit_id:
            return False
        if "project_id" in m and m["project_id"] != spec.project_id:
            return False
        if "resume" in m and bool(m["resume"]) != resume:
            return False
        if "has_schema" in m and bool(m["has_schema"]) != (turn.json_schema is not None):
            return False
        if "purpose" in m:
            declared = getattr(turn, "purpose", None)
            if declared:
                if str(declared).lower() != str(m["purpose"]).lower():
                    return False
            elif str(m["purpose"]).lower() not in turn.prompt.lower():
                return False
        if "prompt_contains" in m:
            needles = m["prompt_contains"]
            needles = [needles] if isinstance(needles, str) else needles
            if not all(n.lower() in turn.prompt.lower() for n in needles):
                return False
        return True


@dataclass
class FakeCall:
    """One `run_turn` the fake runner received, for assertions in tests."""

    spec: AgentSessionSpec
    turn: AgentTurn
    resume: bool
    step_index: int
    result: AgentResult
    tool_results: list[dict[str, Any]] = field(default_factory=list)


def load_script(source: str | Path | list[dict[str, Any]]) -> list[ScriptStep]:
    """Load a script from a list, a JSON file path, or a name under fixtures/fake_cli/scripts/."""
    if isinstance(source, list):
        raw = source
    else:
        path = Path(source)
        if not path.suffix and not path.exists():
            path = SCRIPTS_DIR / f"{source}.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ScriptError("a script must be a JSON list of steps")
    return [ScriptStep.from_dict(i, s) for i, s in enumerate(raw)]


class FakeRunner:
    """Implements `AgentRunner` by replaying a script. Deterministic: no clocks, no randomness."""

    def __init__(
        self,
        script: str | Path | list[dict[str, Any]],
        *,
        tool_handlers: SutraToolHandlers | None = None,
        connectors: list[str] | None = None,
        check_sessions: bool = True,
        raise_tool_errors: bool = True,
    ) -> None:
        self.steps = load_script(script)
        self.tool_handlers = tool_handlers
        self.connectors = list(connectors or [])
        self.check_sessions = check_sessions
        self.raise_tool_errors = raise_tool_errors
        self.calls: list[FakeCall] = []
        self._sessions: set[str] = set()
        self._lock = asyncio.Lock()
        self._running: list[tuple[AgentSessionSpec, asyncio.Event]] = []

    # ------------------------------------------------------------ AgentRunner
    async def run_turn(self, spec: AgentSessionSpec, turn: AgentTurn, *, resume: bool) -> AgentResult:
        async with self._lock:
            session_error = self._check_session(spec, resume)
            if session_error is not None:
                self.calls.append(FakeCall(spec, turn, resume, -1, session_error))
                return session_error
            step = next((s for s in self.steps if s.available() and s.fits(spec, turn, resume)), None)
            if step is None:
                raise NoScriptedStep(
                    f"no scripted step for role={spec.role.value} unit={spec.unit_id} resume={resume} "
                    f"schema={turn.json_schema is not None} prompt={turn.prompt[:120]!r}"
                )
            step.used += 1
            self._sessions.add(spec.session_id)

        stop = asyncio.Event()
        entry = (spec, stop)
        self._running.append(entry)
        try:
            if step.delay_ms:
                try:
                    await asyncio.wait_for(stop.wait(), step.delay_ms / 1000)
                except TimeoutError:
                    pass
            if stop.is_set():
                result = _cancelled(spec)
                self.calls.append(FakeCall(spec, turn, resume, step.index, result))
                return result
            tool_results = await self._run_tool_calls(spec, step)
        finally:
            self._running.remove(entry)

        result = AgentResult.model_validate({"session_id": spec.session_id, **step.result})
        self.calls.append(FakeCall(spec, turn, resume, step.index, result, tool_results))
        return result

    async def cancel(self, project_id: str, unit_id: str | None = None) -> None:
        for spec, stop in list(self._running):
            if spec.project_id == project_id and (unit_id is None or spec.unit_id == unit_id):
                stop.set()

    async def discover_connectors(self) -> list[str]:
        return list(self.connectors)

    # ------------------------------------------------------------ helpers for tests
    def remaining(self) -> list[ScriptStep]:
        """Non-repeating steps that were never used."""
        return [s for s in self.steps if not s.repeat and s.used == 0]

    def assert_exhausted(self) -> None:
        left = self.remaining()
        if left:
            raise AssertionError(f"unused scripted steps: {[(s.index, s.match) for s in left]}")

    # ------------------------------------------------------------ internals
    def _check_session(self, spec: AgentSessionSpec, resume: bool) -> AgentResult | None:
        if not self.check_sessions:
            return None
        known = spec.session_id in self._sessions
        if resume and not known:
            msg = f"No conversation found with session ID: {spec.session_id}"
        elif not resume and known:
            msg = f"Session ID {spec.session_id} is already in use"
        else:
            return None
        return AgentResult(ok=False, session_id=spec.session_id, error_kind=RunErrorKind.CRASH, error=msg)

    async def _run_tool_calls(self, spec: AgentSessionSpec, step: ScriptStep) -> list[dict[str, Any]]:
        if not step.tool_calls:
            return []
        if self.tool_handlers is None:
            raise ScriptError(f"step {step.index} makes tool calls but FakeRunner has no tool_handlers")
        ctx = ToolContext(project_id=spec.project_id, unit_id=spec.unit_id, role=spec.role)
        out = []
        for call in step.tool_calls:
            try:
                out.append(await self.tool_handlers.call(ctx, call["tool"], call.get("input") or {}))
            except Exception as exc:
                if self.raise_tool_errors:
                    raise ScriptError(f"step {step.index}: tool {call['tool']} failed: {exc}") from exc
                out.append({"error": str(exc)})
        return out


def _cancelled(spec: AgentSessionSpec) -> AgentResult:
    return AgentResult(ok=False, session_id=spec.session_id, error_kind=RunErrorKind.CRASH, error="cancelled")
