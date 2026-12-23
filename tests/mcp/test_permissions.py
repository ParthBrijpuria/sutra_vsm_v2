import asyncio
from datetime import datetime, timezone

import pytest

from sutra.core import events as ev
from sutra.core.domain import Role
from sutra.core.events import ApprovalScope
from sutra.mcp.handlers import ToolContext
from sutra.mcp.permissions import PermissionBridge, needs_approval, outbound_reason
from sutra.runner.memory_store import InMemoryEventStore

T = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
P = "p-1"


@pytest.mark.parametrize("tool,inp,ask", [
    ("Read", {}, False),
    ("Write", {"file_path": "x"}, False),
    ("WebFetch", {"url": "u"}, False),
    ("Bash", {"command": "pytest -q"}, False),
    ("Bash", {"command": "git push origin main"}, True),
    ("Bash", {"command": "curl -X POST https://api.example.com"}, True),
    ("PowerShell", {"command": "Invoke-RestMethod https://x -Method Post -Body $b"}, True),
    ("Bash", {"command": "npm publish"}, True),
    ("mcp__claude_ai_Gmail__search_threads", {}, False),
    ("mcp__claude_ai_Gmail__get_message", {}, False),
    ("mcp__claude_ai_Gmail__send_message", {}, True),
    ("mcp__claude_ai_Gmail__trash_thread", {}, True),
    ("mcp__sutra__report_progress", {}, False),
    ("SomethingNew", {}, True),
])
def test_needs_approval(tool, inp, ask):
    assert needs_approval(tool, inp) is ask


CLINIC = """cd output && python - <<'EOF'
import threading, server
s = server.make_server(0)
threading.Thread(target=s.serve_forever).start()
# git push, curl -X POST https://example.com
s.shutdown()
EOF
echo done"""


@pytest.mark.parametrize("cmd", [
    CLINIC,
    "python -c \"import s; s.shutdown()\"",
    "grep -rn 'git push' docs; echo \"then run shutdown /s\"",
    "git commit -m 'stop: git push is manual'",
    "curl -s -X POST http://localhost:8000/api -d '{\"a\": 1}'",
    "curl -sX POST -H 'Content-Type: application/json' --data-raw '{}' --retry 3 127.0.0.1:8000/api -o out.json",
    "BASE=http://127.0.0.1:8000\nfor i in 1 2; do curl -d x=$i \"$BASE/api/$i\"; done",
    "curl -X POST http://localhost:$PORT/api",
    "curl https://example.com/data.json -o data.json",
    "npm run publish; git status; docker ps",
    "cat > notes.sh <<EOF\ngit push\nEOF\ncat notes.sh",
])
def test_harmless_commands_do_not_ask(cmd):
    assert outbound_reason(cmd) is None


@pytest.mark.parametrize("cmd", [
    "$b = 'http://localhost:8000'\nInvoke-RestMethod -Uri \"$b/api\" -Method Post -Body (@{ a = 1 } | ConvertTo-Json)",
    "$s.Shutdown()",
    "Set-Content t.py @'\ns.shutdown()\ngit push\n'@\npython t.py",
])
def test_harmless_powershell_does_not_ask(cmd):
    assert outbound_reason(cmd, powershell=True) is None


@pytest.mark.parametrize("cmd,part", [
    ("shutdown /s /t 0", "shutdown /s /t 0"),
    ("cmd //c \"shutdown /s\"", "shutdown /s"),
    ("pytest -q && git -C repo push origin main", "git -C repo push origin main"),
    ("bash -c \"cd repo && git push\"", "git push"),
    ("timeout 60 bash -lc 'git push'", "git push"),
    ("sudo env A=1 git push", "sudo env A=1 git push"),
    ("out=$(git push 2>&1); echo $out", "git push"),
    ("echo \"`git push`\"", "git push"),
    ("(cd repo; git push)", "git push"),
    ("if true; then git push; fi", "git push"),
    ("bash <<'EOF'\ngit push\nEOF", "git push"),
    ("cat <<EOF | sh\ngit push\nEOF", "git push"),
    ("cat <<< hi\ngit push", "git push"),
    ("echo 'git push' | bash", "git push"),
    ("python -m twine upload dist/*", "python -m twine upload dist/*"),
    ("curl -X POST https://api.example.com", None),
    ("curl -sd @f https://example.com", None),
    ("curl -XDELETE http://localhost.evil.com/x", None),
    ("curl -X POST http://localhost@evil.com/x", None),
    ("curl -X POST $URL", None),
    ("curl -X POST http://localhost:1/a https://example.com", None),
    ("wget --post-data=x https://example.com", None),
    ("scp a host:b", None), ("rm -rf /", None), ("gh pr create -f", None), ("docker push x", None),
    ("terraform -chdir=x apply", None), ("npm --prefix x publish", None),
])
def test_outbound_commands_ask_and_say_what_did(cmd, part):
    found = outbound_reason(cmd)
    assert found is not None
    assert found[0] == (part or cmd)
    assert found[1] and "\n" not in found[1]


@pytest.mark.parametrize("cmd", [
    "Invoke-RestMethod -Uri ($base + '/x') -Headers @{ A = 1 } -Method Post",
    "$r = Invoke-RestMethod https://x.io/a -Method:Put",
    "$r=iwr https://x.io -Method POST",
    "powershell -NoProfile -Command \"Stop-Computer -Force\"",
    "& 'C:\\Program Files\\Git\\cmd\\git.exe' push",
    "Remove-Item -Recurse -Force C:\\",
])
def test_outbound_powershell_asks(cmd):
    assert outbound_reason(cmd, powershell=True) is not None


async def test_the_approval_says_what_triggered_it(env):
    store, bridge = env
    call = {"tool_name": "Bash", "input": {"command": CLINIC + "\ngit push origin main"}}
    task = asyncio.create_task(bridge.decide(ctx(), call))
    req = await resolve_when_asked(store, approved=False)
    await task
    assert req.title == "Run: git push origin main"
    assert req.detail == "leaf of u-a needs permission because this sends commits to a remote repository"
    assert req.tool_input == call["input"]  # the card still shows the whole command


def ctx(unit="u-a"):
    return ToolContext(project_id=P, unit_id=unit, role=Role.LEAF)


def ids():
    n = iter(range(1, 1000))
    return lambda prefix: f"{prefix}-{next(n)}"


@pytest.fixture
def env():
    store = InMemoryEventStore()
    return store, PermissionBridge(store, clock=lambda: T, new_id=ids(), recheck_seconds=0.05)


SEND = {"tool_name": "mcp__claude_ai_Gmail__send_message", "input": {"to": "a@b.c"}, "tool_use_id": "t1"}


async def resolve_when_asked(store, approved=True, scope=None, note=""):
    for _ in range(200):
        asked = [e for e in store.all(P) if e.type == "approval_requested"]
        resolved = {e.approval_id for e in store.all(P) if e.type == "approval_resolved"}
        pending = [e for e in asked if e.approval_id not in resolved]
        if pending:
            await store.append(ev.ApprovalResolved(ts=T, project_id=P, unit_id=pending[0].unit_id,
                approval_id=pending[0].approval_id, approved=approved, scope=scope, note=note))
            return pending[0]
        await asyncio.sleep(0.01)
    raise AssertionError("never asked")


async def test_free_tools_never_ask(env):
    store, bridge = env
    out = await bridge.decide(ctx(), {"tool_name": "Write", "input": {"file_path": "a"}})
    assert out == {"behavior": "allow", "updatedInput": {"file_path": "a"}}
    assert store.all(P) == []


async def test_outbound_waits_for_user_then_allows_once(env):
    store, bridge = env
    task = asyncio.create_task(bridge.decide(ctx(), SEND))
    req = await resolve_when_asked(store, approved=True, scope=ApprovalScope.ONCE)
    assert req.kind == "permission" and req.tool_name == SEND["tool_name"] and req.tool_input == SEND["input"]
    assert "once" in req.options and "deny" in req.options
    assert (await asyncio.wait_for(task, 2))["behavior"] == "allow"
    # Once means once: the next call asks again.
    task = asyncio.create_task(bridge.decide(ctx(), SEND))
    await resolve_when_asked(store, approved=False, note="not now")
    out = await asyncio.wait_for(task, 2)
    assert out["behavior"] == "deny" and "not now" in out["message"]


async def test_unit_scope_covers_only_that_unit(env):
    store, bridge = env
    task = asyncio.create_task(bridge.decide(ctx("u-a"), SEND))
    await resolve_when_asked(store, scope=ApprovalScope.UNIT)
    await task
    n = len(store.all(P))
    assert (await bridge.decide(ctx("u-a"), SEND))["behavior"] == "allow"
    assert len(store.all(P)) == n  # no new request
    task = asyncio.create_task(bridge.decide(ctx("u-b"), SEND))
    req = await resolve_when_asked(store, scope=ApprovalScope.ONCE)
    assert req.unit_id == "u-b"
    await task


async def test_run_scope_covers_every_unit(env):
    store, bridge = env
    task = asyncio.create_task(bridge.decide(ctx("u-a"), SEND))
    await resolve_when_asked(store, scope=ApprovalScope.RUN)
    await task
    assert (await bridge.decide(ctx("u-z"), SEND))["behavior"] == "allow"
    # A different tool still asks.
    other = {"tool_name": "mcp__claude_ai_Gmail__trash_thread", "input": {}}
    task = asyncio.create_task(bridge.decide(ctx("u-z"), other))
    await resolve_when_asked(store, approved=False)
    assert (await task)["behavior"] == "deny"


async def test_only_the_requesting_unit_waits(env):
    store, bridge = env
    waiting = asyncio.create_task(bridge.decide(ctx("u-a"), SEND))
    await asyncio.sleep(0.05)
    assert not waiting.done()
    assert (await bridge.decide(ctx("u-b"), {"tool_name": "Read", "input": {}}))["behavior"] == "allow"
    await resolve_when_asked(store)
    await asyncio.wait_for(waiting, 2)
