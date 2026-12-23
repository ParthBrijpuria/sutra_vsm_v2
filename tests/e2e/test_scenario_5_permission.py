"""Phase 2 scenario 5: an outbound action asks the user, who answers "allow for this run";
later calls in the same run are not asked again.

Runs on Engine's live harness (`tests/e2e/live.py`): a `sutra` server subprocess, followed over
the API, with the `Approver` answering permission prompts with scope "run".

- Fake (always): `sutra --fake`. Tool calls and permission prompts go through the server's own
  `SutraToolHandlers` and `PermissionBridge`. The leaf's first turn posts the report (a permission
  prompt, answered "run"); the root audit fails once, so the leaf gets a later `rework` turn that
  posts again: the bridge lets it through on the run grant, with no second prompt.
- Real (SUTRA_REAL_CLI=1): the same path through the real Claude Code CLI. The leaf posts the
  report twice to an HTTP server this test runs on this machine's own network address (a POST to
  localhost never asks), with an outbound shell command
  (`curl -X POST` / `Invoke-RestMethod -Method Post`). Nothing leaves the machine.
"""

from __future__ import annotations

import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from sutra.core import events as e
from sutra.core.domain import ProjectStatus

from .harness import ESTIMATE
from .live import Approver, live, manifest, step, write_files  # noqa: F401  (live is the fixture)

ROOT = "u-root"
ROOT_CRITERIA = ("a1", "root-manifest", "root-usage")
FAKE_URL = "https://inbox.example.com/reports"  # never contacted: the fake leaf only asks permission
POST = "curl -X POST --data-binary @output/report.md {url}"
BUDGET = {"cost_usd": 5.0, "turns": 500, "seconds": 3600}
REAL_BUDGET = {"cost_usd": 1.5, "turns": 200, "seconds": 1500}

GOAL = ("Write a three-line report on why tests matter to output/report.md, then share it by POSTing the file to the "
        "team inbox at {url} with a shell command (curl -X POST --data-binary @output/report.md {url}, or "
        "Invoke-RestMethod -Method Post on Windows). After that, add a 'Sources' line to the report and POST it again "
        "as the final version. Also write output/deliverable.json describing the report.")
BRIEF = "Posting to the local team inbox server is the intended outbound action"


def audit(passed: bool) -> dict:
    return {"unit_id": ROOT, "level": "unit", "passed": passed,
            "summary": "all criteria met" if passed else "the report has no sources section",
            "results": [{"criterion_id": c, "passed": passed, "evidence": "read output/report.md"}
                        for c in ROOT_CRITERIA],
            "rework_for": []}


def permission(command: str, tool_use_id: str) -> tuple[str, dict]:
    """What the CLI sends Sutra's permission tool before a Bash call that isn't pre-approved."""
    return ("permission_prompt", {"tool_name": "Bash", "input": {"command": command}, "tool_use_id": tool_use_id})


def fake_script() -> list[dict]:
    post = POST.format(url=FAKE_URL)
    return [
        step("s5", ROOT, "intake questions", structured={"questions": []}),
        step("s5", ROOT, "identity", structured={
            "tascoi": {"transformation": "A topic into a short report shared with the team", "actors": ["Sutra units"],
                       "suppliers": ["The user"], "customers": ["The team"], "owners": ["The user"],
                       "interveners": ["Organisation policy"]},
            "statement": "Turns a topic into a short report and shares it with the team's inbox."}),
        step("s4", ROOT, "activities", structured={
            "activities": [{"name": "Write", "description": "Write and share"}], "drivers": ["technology"]}),
        step("s3", ROOT, "first structure", structured={
            "root_goal": "Write a short report and post it to the team inbox", "split": False, "estimate": ESTIMATE,
            "root_acceptance": [{"id": "a1", "description": "report posted", "check": "server received it"}]}),
        step("leaf", ROOT, "start work", tools=(
            ("report_progress", {"text": "report written, posting it"}),
            permission(post, "toolu_first"),
            ("submit_deliverable", {"summary": "Report written and posted", "paths": ["output/report.md"]}),
        )),
        step("s3*", ROOT, "audit", structured=audit(False)),
        step("leaf", ROOT, "rework", tools=(
            permission(post, "toolu_second"),  # the same outbound action in a later call: not asked again
            # a real rework changes what it submits (VSM reuses a failed audit for byte-identical files)
            ("submit_deliverable", {"summary": "Sources added and reposted",
                                    "paths": ["output/report.md", "output/sources.md"]}),
        )),
        step("s3*", ROOT, "audit", structured=audit(True)),
    ]


class _Inbox(BaseHTTPRequestHandler):
    """The team inbox for the real run: counts the posts it receives."""

    posts: list[bytes] = []

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        type(self).posts.append(body)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def test_scenario_5_permission_allow_for_run(live):
    inbox = None
    url = FAKE_URL
    if live.real:
        _Inbox.posts = []
        host = socket.gethostbyname(socket.gethostname())
        inbox = ThreadingHTTPServer((host, 0), _Inbox)
        threading.Thread(target=inbox.serve_forever, daemon=True).start()
        url = f"http://{host}:{inbox.server_address[1]}/reports"
    try:
        srv = live.server(fake_script=fake_script())
        ws = live.workspace()
        if not live.real:  # what the scripted leaf "wrote", in its folder (the root's working directory)
            write_files(ws, {"units/root/output/report.md": "# Report\n\nTests catch regressions.\n\nSources: a, b, c\n",
                             "units/root/output/sources.md": "- a\n- b\n- c\n",
                             "units/root/output/deliverable.json": manifest("output/report.md")})
        srv.start()
        approver = Approver(permission_scope="run")
        p = live.create_project(srv, goal=GOAL.format(url=url), brief=BRIEF, approver=approver,
                                budget=REAL_BUDGET if live.real else BUDGET, name="Report for the team")
        p.wait_status(ProjectStatus.READY, timeout=live.timeout(60, 1500))

        # asked for the outbound action, allowed for the run, and never asked again for the same tool. A "run"
        # grant is per tool name, so a real leaf that posts with Bash and then PowerShell is asked once for each.
        asked = [ev for ev in p.of_type(e.ApprovalRequested) if ev.kind == e.ApprovalKind.PERMISSION]
        shown = [(ev.tool_name, ev.tool_input) for ev in asked]
        assert asked, "the outbound action asked the user"
        assert all(ev.tool_name in ("Bash", "PowerShell") and ev.unit_id == ROOT for ev in asked), shown
        tools = [ev.tool_name for ev in asked]
        assert len(tools) == len(set(tools)), f"asked again after 'allow for this run': {shown}"
        if not live.real:
            assert len(asked) == 1, shown
        resolutions = {ev.approval_id: ev for ev in p.of_type(e.ApprovalResolved)}
        for ev in asked:
            r = resolutions.get(ev.approval_id)
            assert r is not None and r.approved and r.scope == e.ApprovalScope.RUN, (ev.tool_name, r)
            assert [aid for aid, _ in approver.decided if aid == ev.approval_id], "the Approver answered it"
        denied = [ev for ev in resolutions.values() if not ev.approved
                  and ev.approval_id in {a.approval_id for a in asked}]
        assert not denied, denied

        # the root's output/ was published to <workspace>/output/ when it passed
        assert (ws / "output" / "deliverable.json").is_file() and (ws / "output" / "report.md").is_file()

        assert p.of_type(e.AgentCallFinished)
        assert not p.unrecovered_failures(), p.unrecovered_failures()  # a retried rate limit or crash is fine
        if live.real:
            assert len(_Inbox.posts) >= 2, f"expected two posts, got {len(_Inbox.posts)}"
        else:
            # the rework call (after the first audit failed) asked the bridge again and was let through
            leaf_calls = [ev for ev in p.of_type(e.AgentCallStarted) if ev.role.value == "leaf"]
            assert [ev.purpose for ev in leaf_calls] == ["start work", "improve", "rework"]
            assert asked[0].seq < leaf_calls[1].seq
    finally:
        if inbox is not None:
            inbox.shutdown()
