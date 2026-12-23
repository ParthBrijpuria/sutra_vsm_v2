"""Sutra MCP tool handlers, independent of the MCP transport (Q34).

The real MCP server (one process per CLI session) and `FakeRunner` both call
`SutraToolHandlers.call`, so a scripted run writes exactly the events a real run would.

Every call is attributed to the (project, unit, role) the session was started with,
never to anything the model says. Inputs are validated against `sutra.core.tools`.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from sutra.core import events as ev
from sutra.core import limits
from sutra.core.accounts import Accounts
from sutra.core.allocation import request_terms
from sutra.core.documents import SPLITTABLE, BoardDecision, Conflict, SplitProposal
from sutra.core.domain import Role, UnitState
from sutra.core.events import ApprovalKind
from sutra.core.protocols import EventStore
from sutra.core.tools import PERMISSION_TOOL, ROLE_TOOLS, TOOL_INPUTS

Clock = Callable[[], datetime]
IdFactory = Callable[[str], str]
# (caller, interface_id, path) -> list of problems; empty means valid.
InterfaceValidator = Callable[["ToolContext", str, str], Awaitable[list[str]]]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def short_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@dataclass(frozen=True)
class ToolContext:
    """Who is calling: fixed per MCP server process (passed in its args)."""

    project_id: str
    unit_id: str
    role: Role


class ToolError(Exception):
    """A tool call the agent made wrongly. The message goes back to the model so it can fix it."""


class SutraToolHandlers:
    def __init__(
        self,
        store: EventStore,
        *,
        clock: Clock = utc_now,
        new_id: IdFactory = short_id,
        interface_validator: InterfaceValidator | None = None,
    ) -> None:
        self.store = store
        self.clock = clock
        self.new_id = new_id
        if interface_validator is None:
            # Default: VSM's S2 registry check (sutra.mcp.interfaces), the same in fake and real runs.
            from sutra.mcp.interfaces import vsm_interface_validator

            interface_validator = vsm_interface_validator(store)
        self.interface_validator = interface_validator
        self._returned: set[tuple[str, str, str]] = set()  # units whose split went back once, and what for

    # ------------------------------------------------------------ public
    @staticmethod
    def tools_for(role: Role) -> list[str]:
        return list(ROLE_TOOLS[role])

    async def call(self, ctx: ToolContext, tool: str, args: dict[str, Any] | None) -> dict[str, Any]:
        """Validate and run one tool call; returns the dict sent back to the agent."""
        if tool == PERMISSION_TOOL:
            raise ToolError("permission_prompt is handled by the permission bridge")
        if tool not in TOOL_INPUTS:
            raise ToolError(f"Unknown Sutra tool '{tool}'")
        if tool not in ROLE_TOOLS[ctx.role]:
            raise ToolError(f"Tool '{tool}' is not available to the {ctx.role.value} role")
        try:
            data = TOOL_INPUTS[tool].model_validate(args or {})
        except ValidationError as exc:
            raise ToolError(f"Invalid input for {tool}: {_short_errors(exc)}") from exc
        handler = getattr(self, f"_t_{tool}")
        return await handler(ctx, data)

    # ------------------------------------------------------------ helpers
    def _base(self, ctx: ToolContext) -> dict[str, Any]:
        return {"ts": self.clock(), "project_id": ctx.project_id, "unit_id": ctx.unit_id}

    async def _append(self, event: Any) -> Any:
        return await self.store.append(event)

    async def _unit_events(self, ctx: ToolContext) -> list[Any]:
        return [e for e in await self.store.read(ctx.project_id) if e.unit_id == ctx.unit_id]

    async def _parent_of(self, ctx: ToolContext) -> str | None:
        for e in await self._unit_events(ctx):
            if e.type == "unit_created":
                return e.parent_id
        return None

    # ------------------------------------------------------------ tools
    async def _t_read_contract(self, ctx: ToolContext, _data: Any) -> dict[str, Any]:
        contract = policy = None
        for e in await self._unit_events(ctx):
            if e.type == "contract_signed":
                contract = e.contract.model_dump(mode="json")
            elif e.type == "unit_created":
                policy = e.policy.model_dump(mode="json")
        return {"contract": contract, "policy": policy}

    async def _t_report_progress(self, ctx: ToolContext, data: Any) -> dict[str, Any]:
        await self._append(ev.ProgressReported(**self._base(ctx), text=data.text))
        return {"ok": True}

    async def _none_open(self, ctx: ToolContext, *only: str) -> list[Any]:
        """The history, when the worker waits for no answer (of `only` these); else it is told to end its turn."""
        history = await self.store.read(ctx.project_id)
        if (what := limits.waits_for(history, ctx.unit_id)) and (not only or what in only):
            raise ToolError(f"{what[0].upper()}{what[1:]} isn't decided yet. End this turn: you continue once it is")
        return history

    def _not_submitted(self, history: list[Any], ctx: ToolContext) -> None:
        """Work handed in is checked first: a passed check could end the project while a limit or a split is still decided."""
        last = next((e for e in reversed(history) if e.unit_id == ctx.unit_id and (
            isinstance(e, ev.DeliverableSubmitted)
            or isinstance(e, ev.AgentCallStarted) and e.role == Role.LEAF and not e.purpose.startswith("improve"))), None)
        if isinstance(last, ev.DeliverableSubmitted):
            raise ToolError("You submitted your work, so its check comes first. End this turn: if something is missing, you "
                            "continue after the check")
        state = next((e.state for e in reversed(history) if isinstance(e, ev.UnitStateChanged) and e.unit_id == ctx.unit_id), None)
        if state not in (None, UnitState.WORKING):
            raise ToolError("Your work passed its check, so nothing stops it. If what came in changes your files, change them "
                            "and submit again; otherwise end this turn")

    async def _t_report_limit(self, ctx: ToolContext, data: Any) -> dict[str, Any]:
        history = await self._none_open(ctx)
        self._not_submitted(history, ctx)
        workspace = next((e.workspace for e in history if e.type == "project_created"), None)
        folder = next((e.path for e in history if e.type == "unit_created" and e.unit_id == ctx.unit_id), None)
        output = Path(workspace) / folder / "output" if workspace and folder else None
        files = await asyncio.to_thread(lambda: sum(p.is_file() for p in output.rglob("*"))) if output else 0
        await self._append(ev.LimitReported(
            **self._base(ctx), report_id=short_id("lr"), limit=data.limit, done=data.done, left=data.left, tried=data.tried,
            facts=limits.facts(history, ctx.unit_id, data.limit.kind, files)))
        return {"ok": True, "status": "sent to your parent's S3; end this turn: you continue once it has decided"}

    async def _t_propose_split(self, ctx: ToolContext, data: Any) -> dict[str, Any]:
        self._not_submitted(await self._none_open(ctx), ctx)
        try:
            proposal = SplitProposal(
                unit_id=ctx.unit_id,
                reason=data.reason,
                driver=data.driver,
                order=data.order,
                children=data.children,
                interfaces=getattr(data, "interfaces", []),
                keep_completed_work=data.keep_completed_work,
                kept=data.kept,
                join=data.join,
                own_work=data.own_work,
                limit=data.limit,
                settled=data.settled,
            )
        except ValidationError as exc:
            raise ToolError(f"Invalid split proposal: {_short_errors(exc)}") from exc
        no_reason = [] if data.limit is not None and data.limit.kind in SPLITTABLE else [NO_LIMIT]
        wrong = []
        for what, problems in (("estimates", proposal.estimate_problems()), ("limit", no_reason)):
            if problems and (key := (ctx.project_id, ctx.unit_id, what)) not in self._returned:
                self._returned.add(key)
                wrong += problems
        if wrong:
            raise ToolError("Fix this and propose the split again:\n" + "\n".join(f"- {p}" for p in wrong))
        proposal = proposal.usable()  # still wrong: the split counts, and says why those have no estimate
        mid_work = await self._has_done_work(ctx, proposal.keep_completed_work)
        await self._append(ev.SplitProposed(**self._base(ctx), proposal=proposal, mid_work=mid_work))
        return {"ok": True, "status": "submitted to your parent's S3 for a decision"}

    async def _t_request_budget(self, ctx: ToolContext, data: Any) -> dict[str, Any]:
        if wrong := data.estimate.problems():
            raise ToolError("Fix the estimate and ask again:\n" + "\n".join(f"- {p}" for p in wrong))
        history = await self._none_open(ctx, limits.REPORT)
        terms = request_terms(Accounts.of(history).budgets[ctx.unit_id], data.estimate)
        await self._append(ev.EstimateRecorded(
            **self._base(ctx), estimate=data.estimate, by_unit_id=ctx.unit_id, by_role=ctx.role, reason=data.reason,
            revises=ev.last_estimate(history, ctx.unit_id)))
        if not terms.amount.cost_usd and not terms.amount.turns:
            return {"ok": True, "status": f"nothing was asked: by this estimate you have enough. You have "
                    f"${terms.has.cost_usd:.2f} and {terms.has.turns} turns left, this turn's use not yet taken off. Go on "
                    "with the work. If the estimate no longer holds, ask again with a new one for the whole job and why"}
        await self._append(ev.BudgetRequested(
            **self._base(ctx), request_id=short_id("br"), amount=terms.amount, least=terms.least,
            **data.model_dump(include={"done", "left", "reason", "if_refused"}), estimate=data.estimate))
        return {"ok": True, "status": "sent to your parent's S3; end this turn: you continue once it has decided"}

    async def _has_done_work(self, ctx: ToolContext, keep_completed_work: str) -> bool:
        """Whether the unit has done any work before proposing this split (SplitProposed.mid_work): it kept
        completed work, reported progress, submitted, published an interface or posted to S2, or there is
        a file in its folder (its output/ included; `_interfaces/` excluded). Files count because a first
        turn can write and then propose a split with no Sutra tool call in between (real s3 run 2)."""
        if keep_completed_work.strip():
            return True
        events = await self.store.read(ctx.project_id)
        if any(e.unit_id == ctx.unit_id and e.type in WORK_EVENTS for e in events):
            return True
        workspace = next((e.workspace for e in events if e.type == "project_created"), None)
        folder = next((e.path for e in events if e.type == "unit_created" and e.unit_id == ctx.unit_id), None)
        if not workspace or not folder:
            return False
        return await asyncio.to_thread(_has_files, Path(workspace) / folder)

    async def _t_check_manifest(self, ctx: ToolContext, _data: Any) -> dict[str, Any]:
        """Read-only (VSM Q16): the same checks and messages the root audit uses. No event."""
        try:
            from sutra.vsm.manifest import read_manifest
        except ImportError as exc:  # VSM not available: never report an unchecked manifest as fine
            return {"ok": False, "problems": [f"manifest check unavailable: {exc}"]}
        events = await self.store.read(ctx.project_id)
        workspace = next((e.workspace for e in events if e.type == "project_created"), None)
        if workspace is None:
            return {"ok": False, "problems": ["the project has no workspace (no project_created event)"]}
        _manifest, problems = await asyncio.to_thread(read_manifest, workspace)
        return {"ok": not problems, "problems": list(problems)}

    async def _t_submit_deliverable(self, ctx: ToolContext, data: Any) -> dict[str, Any]:
        await self._none_open(ctx, limits.REPORT, "your split proposal")  # a budget request doesn't hold finished work
        await self._append(ev.DeliverableSubmitted(**self._base(ctx), summary=data.summary, paths=data.paths))
        return {"ok": True, "status": "submitted for audit"}

    async def _t_publish_interface(self, ctx: ToolContext, data: Any) -> dict[str, Any]:
        from sutra.vsm.manifest import digest  # lazily, as everywhere in Runtime

        problems = await self.interface_validator(ctx, data.interface_id, data.path)
        workspace = next((e.workspace for e in await self.store.read(ctx.project_id) if e.type == "project_created"), None)
        file = Path(workspace) / data.path if workspace else None
        await self._append(
            ev.InterfacePublished(
                **self._base(ctx), interface_id=data.interface_id, path=data.path,
                valid=not problems, problems=problems,
                digest=await asyncio.to_thread(digest, file) if file and file.exists() else "",
            )
        )
        return {"ok": not problems, "problems": problems}

    async def _t_post_to_s2(self, ctx: ToolContext, data: Any) -> dict[str, Any]:
        await self._append(ev.S2MessagePosted(**self._base(ctx), topic=data.topic, text=data.text))
        result: dict[str, Any] = {"ok": True}
        if data.decision is not None:
            # The board belongs to the S2 of the unit that coordinates this one: its parent.
            board_of = await self._parent_of(ctx) or ctx.unit_id
            decision = BoardDecision(
                id=data.decision.id or self.new_id("d"),
                text=data.decision.text,
                tag=data.decision.tag,
                posted_by=ctx.unit_id,  # never trust the model's claim of who posted
            )
            await self._append(ev.BoardDecisionPosted(**self._base(ctx), decision=decision, board_of=board_of))
            result["decision_id"] = decision.id
        return result

    async def _t_raise_conflict(self, ctx: ToolContext, data: Any) -> dict[str, Any]:
        conflict = Conflict(id=self.new_id("x"), description=data.description, unit_ids=[ctx.unit_id])
        coordinator = await self._parent_of(ctx) or ctx.unit_id  # whose S2 settles it, as for post_to_s2
        await self._append(ev.ConflictRaised(**{**self._base(ctx), "unit_id": coordinator}, conflict=conflict,
                                             detected_by="agent"))
        return {"ok": True, "conflict_id": conflict.id}

    async def _t_resolve_conflict(self, ctx: ToolContext, data: Any) -> dict[str, Any]:
        await self._append(
            ev.ConflictResolved(
                **self._base(ctx), conflict_id=data.conflict_id, resolution=data.resolution,
                escalated_to_s3=data.needs_contract_change,
            )
        )
        return {"ok": True}

    async def _t_raise_signal(self, ctx: ToolContext, data: Any) -> dict[str, Any]:
        # VSM 187a635: decline a signal the human has already been asked about (pending, or just decided).
        try:
            from sutra.vsm.signals import redundant_signal
        except ImportError:  # VSM unavailable: a signal is never silently dropped
            redundant_signal = None
        if redundant_signal is not None:
            reason = redundant_signal(await self.store.read(ctx.project_id), ctx.unit_id, data.trigger, self.clock())
            if reason:
                return {"ok": False, "declined": reason}
        signal_id = self.new_id("sig")
        await self._append(
            ev.AlgedonicSignalRaised(**self._base(ctx), signal_id=signal_id, trigger=data.trigger, detail=data.detail)
        )
        return {"ok": True, "signal_id": signal_id}

    async def _t_request_approval(self, ctx: ToolContext, data: Any) -> dict[str, Any]:
        # Non-blocking: the engine is event driven (Q38); the user's decision reaches the
        # role in a later turn's prompt. Holding the CLI process open would waste a slot.
        approval_id = self.new_id("ap")
        await self._append(
            ev.ApprovalRequested(
                **self._base(ctx), approval_id=approval_id, kind=ApprovalKind.ESCALATION,
                title=data.title, detail=data.detail, options=data.options,
            )
        )
        return {"ok": True, "approval_id": approval_id, "status": "pending: the decision arrives in a later turn"}


NO_LIMIT = (f"limit: name what stops one worker, with evidence. Only {', '.join(sorted(SPLITTABLE))} can be a reason to split. "
            "If something else stops you, call report_limit; if nothing does, do the job yourself. If the user asked for this "
            "split, say so in reason and send it again")
WORK_EVENTS = ("progress_reported", "deliverable_submitted", "interface_published", "s2_message_posted")


def _has_files(folder: Path) -> bool:
    """Any regular file under the unit's folder, skipping `_interfaces/` (published for others)."""
    if not folder.is_dir():
        return False
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = [d for d in dirnames if d != "_interfaces"]
        if filenames:
            return True
    return False


def _short_errors(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(x) for x in err.get("loc", ())) or "(root)"
        parts.append(f"{loc}: {err.get('msg')}")
    return "; ".join(parts)
