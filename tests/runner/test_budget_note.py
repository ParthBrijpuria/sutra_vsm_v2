"""The CLI tells the model how much of --max-budget-usd is left. Only workers may see that note. The installed CLI
runs against a dummy local API with a made-up key, so this costs nothing, and it fails if a CLI update brings the
note back."""

import json
import os
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from sutra.core.domain import Role
from sutra.core.protocols import AgentTurn, RunErrorKind
from sutra.runner.claude import ClaudeCodeRunner
from sutra.runner.memory_store import InMemoryEventStore

from runtime_helpers import make_spec


@pytest.fixture
def api():
    """Answers the first request with a tool call and later ones with text. `.requests`: what the model was sent."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("content-length", 0)))
            if "/v1/messages" not in self.path or "count_tokens" in self.path:
                self.send_error(404)
                return
            asked = json.loads(body)
            server.requests.append(json.dumps(asked["messages"]))
            if any(m["role"] == "assistant" for m in asked["messages"]):
                block, delta, stop = {"type": "text", "text": ""}, {"type": "text_delta", "text": "done"}, "end_turn"
            else:
                block = {"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {}}
                delta, stop = {"type": "input_json_delta", "partial_json": '{"file_path": "missing.txt"}'}, "tool_use"
            message = {"id": f"msg_{len(server.requests)}", "type": "message", "role": "assistant", "model": asked["model"],
                       "content": [], "stop_reason": None, "stop_sequence": None,
                       "usage": {"input_tokens": 1000, "cache_creation_input_tokens": 20000, "output_tokens": 1}}
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            for kind, data in (("message_start", {"message": message}),
                               ("content_block_start", {"index": 0, "content_block": block}),
                               ("content_block_delta", {"index": 0, "delta": delta}),
                               ("content_block_stop", {"index": 0}),
                               ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None},
                                                  "usage": {"output_tokens": 4000}}),
                               ("message_stop", {})):
                self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def runner(api, tmp_path, monkeypatch):
    for name in [n for n in os.environ if n.startswith(("CLAUDE", "ANTHROPIC"))]:
        monkeypatch.delenv(name)
    return ClaudeCodeRunner(InMemoryEventStore(), state_dir=tmp_path / "state", extra_env={
        "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{api.server_port}", "ANTHROPIC_API_KEY": "sk-dummy",
        "CLAUDE_CONFIG_DIR": str(tmp_path / "config"), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"})


@pytest.mark.skipif(not shutil.which("claude"), reason="needs Claude Code installed")
@pytest.mark.parametrize("role", [Role.S3, Role.LEAF])
async def test_only_a_worker_is_told_its_budget_and_the_limit_holds_for_all(runner, api, tmp_path, role):
    def spec(n):
        return make_spec(role, cwd=str(tmp_path), model="claude-sonnet-5-6", builtin_tools=["Read"],
                         session_id=f"00000000-0000-4000-8000-00000000000{n}")
    try:
        done = await runner.run_turn(spec(1), AgentTurn(prompt="p", max_cost_usd=39.36), resume=False)
        seen = "".join(api.requests)
        stopped = await runner.run_turn(spec(2), AgentTurn(prompt="p", max_cost_usd=0.01), resume=False)
    finally:
        await runner.aclose()
    assert done.ok and done.context_tokens == 21000 and done.context_window, done.error
    assert ("USD budget" in seen, "39.36" in seen) == ((True, True) if role == Role.LEAF else (False, False))
    assert not stopped.ok and stopped.error_kind is RunErrorKind.BUDGET


def test_every_role_but_the_worker_runs_without_the_note(runner):
    off = {role for role in Role if runner._env(make_spec(role)).get("CLAUDE_CODE_DISABLE_ATTACHMENTS") == "1"}
    assert off == set(Role) - {Role.LEAF}
