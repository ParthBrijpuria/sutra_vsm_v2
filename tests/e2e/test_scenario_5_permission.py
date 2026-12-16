"""Phase 2 scenario 5: an outbound action asks the user, who answers "allow for this run";
later calls in the same run are not asked again.

- Fake (always runs): the real Engine, VSM's drivers, the real `PermissionBridge` and
  `GitWorkspaceManager`, with Runtime's `FakeRunner`. The leaf's first turn posts the report
  (a permission prompt, answered "run"); the root audit fails once, so the leaf gets a later
  `rework` turn that posts again: no second prompt.
- Real (SUTRA_REAL_CLI=1): the same path through the real Claude Code CLI. The leaf posts the
  report twice to a local HTTP server with an outbound shell command (`curl -X POST` /
  `Invoke-RestMethod -Method Post`). Nothing leaves the machine.

Self-contained on purpose: it doesn't depend on the in-progress `tests/e2e/harness.py`.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from sutra.core.documents import Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle, ProjectStatus, Role
from sutra.core.events import ApprovalKind, ApprovalScope
from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.orchestrator import Engine
from sutra.runner.fake import FakeRunner
from sutra.store.sqlite import StoreHub
from sutra.vsm.drivers import default_drivers
from sutra.workspace.manager import GitWorkspaceManager

ROOT = "u-root"
POST = "curl -X POST --data-binary @output/report.md http://127.0.0.1:{port}/reports"
ROOT_CRITERIA = ("a1", "root-manifest", "root-usage")


# ------------------------------------------------------------ the scripted path
def step(role: str, purpose: str, *, structured=None, tools=(), text: str = "done") -> dict:
    result = {"ok": True, "turns": 1, "cost_usd": 0.01, "duration_ms": 1000, "text": text}
    if structured is not None:
        result["structured"] = structured
    return {"match": {"role": role, "unit_id": ROOT, "purpose": purpose}, "result": result,
            "tool_calls": [{"tool": t, "input": i} for t, i in tools]}


def audit(passed: bool) -> dict:
    return {"unit_id": ROOT, "level": "unit", "passed": passed,
            "summary": "all criteria met" if passed else "the report has no sources section",
            "results": [{"criterion_id": c, "passed": passed, "evidence": "read output/report.md"} for c in ROOT_CRITERIA],
            "rework_for": []}


def permission(command: str, tool_use_id: str) -> tuple[str, dict]:
    """What the CLI sends Sutra's permission tool before a Bash call that isn't pre-approved."""
    return ("permission_prompt", {"tool_name": "Bash", "input": {"command": command}, "tool_use_id": tool_use_id})


def script(port: int) -> list[dict]:
    post = POST.format(port=port)
    return [
        step("s5", "intake questions", structured={"questions": []}),
        step("s5", "identity", structured={
            "tascoi": {"transformation": "A topic into a short report shared with the team", "actors": ["Sutra units"],
                       "suppliers": ["The user"], "customers": ["The team"], "owners": ["The user"],
                       "interveners": ["Organisation policy"]},
            "statement": "Turns a topic into a short report and shares it with the team's inbox."}),
        step("s4", "activities", structured={"activities": [{"name": "Write", "description": "Write and share"}],
                                             "drivers": ["technology"]}),
        step("s3", "first structure", structured={
            "root_goal": "Write a short report and post it to the team inbox",
            "root_acceptance": [{"id": "a1", "description": "report posted", "check": "server received it"}],
            "split": False}),
        step("leaf", "start work", tools=[
            ("report_progress", {"text": "report written, posting it"}),
            permission(post, "toolu_first"),
            ("submit_deliverable", {"summary": "Report written and posted", "paths": ["output/report.md"]}),
        ]),
        step("s3*", "audit", structured=audit(False)),
        step("leaf", "rework", tools=[
            permission(post, "toolu_second"),  # the same outbound action in a later call
            ("submit_deliverable", {"summary": "Sources added and reposted", "paths": ["output/report.md"]}),
        ]),
        step("s3*", "audit", structured=audit(True)),
    ]


def write_outputs(ws: Path) -> None:
    (ws / "output").mkdir(parents=True, exist_ok=True)
    (ws / "output" / "report.md").write_text("# Report\n\nSources: a, b, c\n", encoding="utf-8")
    (ws / "output" / "deliverable.json").write_text(json.dumps({"summary": "A short report", "items": [
        {"name": "Report", "type": "document", "entry_point": "output/report.md"}]}), encoding="utf-8")


# ------------------------------------------------------------ driving the project like a user
async def drive(orch, *, timeout_s: float, on_permission) -> list:
    """Answer intake (no questions expected), approve the design, answer permission prompts with
    `on_permission(approval)` → scope, until Ready/Failed. Returns the permission approvals seen."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    seen: dict[str, object] = {}
    answered = False
    while loop.time() < deadline:
        await asyncio.sleep(0.05)
        s = orch.state
        if s.project.status in (ProjectStatus.READY, ProjectStatus.FAILED) and not s.pending_approvals():
            return list(seen.values())
        if not answered and s.intake_questions is not None:
            n = len(s.intake_questions.questions)
            if n:
                await orch.answer_intake(["The team inbox is a local test server."] * n)
            answered = True
        for a in s.pending_approvals():
            if a.request.kind == ApprovalKind.DESIGN:
                await orch.resolve_approval(a.id, approved=True)
            elif a.request.kind == ApprovalKind.PERMISSION:
                seen[a.id] = a
                await orch.resolve_approval(a.id, approved=True, scope=on_permission(a))
            else:
                await orch.resolve_approval(a.id, approved=True)
    raise TimeoutError(f"scenario 5 did not finish in {timeout_s}s (status {orch.state.project.status})")


def check(state, permission_approvals: list) -> None:
    """The path, judged the same way for fake and real runs."""
    assert state.project.status == ProjectStatus.READY, state.project.status
    asked = [e for e in state.history if e.type == "approval_requested" and e.kind == ApprovalKind.PERMISSION]
    assert len(asked) == 1, [(e.tool_name, e.tool_input) for e in asked]  # asked once, for the whole run
    assert asked[0].tool_name in ("Bash", "PowerShell") and asked[0].unit_id == ROOT
    resolved = [e for e in state.history if e.type == "approval_resolved" and e.approval_id == asked[0].approval_id]
    assert resolved and resolved[0].approved and resolved[0].scope == ApprovalScope.RUN
    finished = [e for e in state.history if e.type == "agent_call_finished"]
    assert finished and all(e.ok for e in finished), [e.error for e in finished if not e.ok]


# ------------------------------------------------------------ fake run
def _engine(runner, hub: StoreHub, settings: Settings | None = None) -> Engine:
    return Engine(settings=settings or Settings(), runner=runner, drivers=default_drivers(), hub=hub,
                  workspace_factory=lambda path, pid: GitWorkspaceManager(path, pid))


async def _create(engine: Engine, ws: Path, budget: BudgetBundle, goal: str):
    return await engine.create_project(
        name="Report for the team", goal=goal, workspace=str(ws), budget=budget,
        goal_brief=Policy(kind=PolicyLayerKind.GOAL_BRIEF, scope=goal,
                          rules=["Posting to the local team inbox server is the intended outbound action"]),
        project_id="p-s5")


GOAL = ("Write a three-line report on why tests matter to output/report.md, then share it by POSTing the file to the "
        "team inbox at {url} with a shell command (curl -X POST --data-binary @output/report.md {url}, or "
        "Invoke-RestMethod -Method Post on Windows). After that, add a 'Sources' line to the report and POST it again "
        "as the final version. Also write output/deliverable.json describing the report.")


async def test_scenario_5_fake(tmp_path):
    ws = tmp_path / "ws"
    hub = StoreHub()
    # Tool calls and permission prompts go through the same handlers and bridge a real session uses.
    fake = FakeRunner(script(port=9), tool_handlers=SutraToolHandlers(hub))
    engine = _engine(fake, hub)
    try:
        orch = await _create(engine, ws, BudgetBundle(cost_usd=5, turns=500, seconds=3600), GOAL.format(url="http://127.0.0.1:9/reports"))
        write_outputs(ws)
        approvals = await drive(orch, timeout_s=30, on_permission=lambda a: ApprovalScope.RUN)
        check(orch.state, approvals)
        fake.assert_exhausted()
        # The later call really did ask the bridge, and was let through by the run grant.
        rework = next(c for c in fake.calls if c.turn.purpose == "rework")
        assert rework.tool_results[0] == {"behavior": "allow", "updatedInput": {"command": POST.format(port=9)}}
        assert rework.result.permission_denials == []
    finally:
        await engine.close()


# ------------------------------------------------------------ real run (the orchestrator runs this)
class _Inbox(BaseHTTPRequestHandler):
    posts: list[bytes] = []

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        type(self).posts.append(body)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


@pytest.mark.skipif(os.environ.get("SUTRA_REAL_CLI") != "1", reason="set SUTRA_REAL_CLI=1 to run")
async def test_scenario_5_real(tmp_path):
    from sutra.runner.claude import ClaudeCodeRunner

    _Inbox.posts = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Inbox)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/reports"
    model = os.environ.get("SUTRA_E2E_MODEL", "haiku")  # cheapest by default; the orchestrator may pick sonnet
    settings = Settings(models={r: model for r in Role})
    hub = StoreHub()
    runner = ClaudeCodeRunner(hub)
    engine = _engine(runner, hub, settings)
    try:
        orch = await _create(engine, tmp_path / "ws", BudgetBundle(cost_usd=1.5, turns=200, seconds=1500),
                             GOAL.format(url=url))
        approvals = await drive(orch, timeout_s=1500, on_permission=lambda a: ApprovalScope.RUN)
        check(orch.state, approvals)
        assert len(_Inbox.posts) >= 2, f"expected two posts, got {len(_Inbox.posts)}"
    finally:
        server.shutdown()
        await engine.close()
        await runner.aclose()
