"""Stand-in for the claude executable in runner tests. Behaviour comes from FAKE_CLAUDE_MODE."""
import json
import os
import subprocess
import sys
import time

args = sys.argv[1:]
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
log = os.environ.get("FAKE_CLAUDE_LOG")
sys.stdout.reconfigure(encoding="utf-8")
prompt = sys.stdin.buffer.read().decode("utf-8") if mode != "init" else ""
if log:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"args": args, "prompt": prompt, "cwd": os.getcwd(), "pid": os.getpid()}) + "\n")

def arg(name):
    return args[args.index(name) + 1] if name in args else None

sid = arg("--session-id") or arg("--resume") or "none"
if mode == "ok":
    print("Warning: no stdin data received in 3s, proceeding without it.")
    print(json.dumps({"type": "result", "is_error": False, "result": f"echo:{prompt}", "session_id": sid,
                      "total_cost_usd": 0.001, "num_turns": 2, "duration_ms": 5, "permission_denials": []}))
elif mode == "error":
    print(json.dumps({"type": "result", "is_error": True, "subtype": "success", "api_error_status": 429,
                      "result": "Rate limit reached", "session_id": sid}))
    sys.exit(1)
elif mode == "sleep":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"child_pid": child.pid}) + "\n")
    time.sleep(60)
elif mode == "spawn":  # a turn that starts a background server and ends without stopping it
    child = subprocess.Popen([sys.executable, "-m", "http.server", "0", "--bind", "127.0.0.1"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # an orphan: its parent exits at once, so a parent-chain kill (taskkill /T) can't find it
    orphan_maker = ("import json, os, subprocess, sys; p = subprocess.Popen([sys.executable, '-c', "
                    "'import time; time.sleep(120)'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
                    "stderr=subprocess.DEVNULL); log = os.environ.get('FAKE_CLAUDE_LOG'); "
                    "log and open(log, 'a').write(json.dumps({'orphan_pid': p.pid}) + chr(10))")
    subprocess.run([sys.executable, "-c", orphan_maker], stdin=subprocess.DEVNULL)
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"child_pid": child.pid}) + "\n")
    time.sleep(0.5)
    print(json.dumps({"type": "result", "is_error": False, "result": "server started", "session_id": sid,
                      "total_cost_usd": 0.001, "num_turns": 1}))
elif mode == "dup":  # the session already exists (a retried first turn)
    if "--session-id" in args:
        print(f"Error: Session ID {sid} is already in use.")
        sys.exit(1)
    print(json.dumps({"type": "result", "is_error": False, "result": "resumed", "session_id": sid,
                      "total_cost_usd": 0.001, "num_turns": 1}))
elif mode == "missing":  # the CLI lost the session
    if "--resume" in args:
        print(f"No conversation found with session ID: {sid}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"type": "result", "is_error": False, "result": "fresh", "session_id": sid,
                      "total_cost_usd": 0.001, "num_turns": 1}))
elif mode == "big":
    print(json.dumps({"type": "result", "is_error": False, "result": "z" * 5_000_000, "session_id": sid,
                      "total_cost_usd": 0.001, "num_turns": 1}))
elif mode == "init":
    print(json.dumps({"type": "system", "subtype": "init", "mcp_servers": [
        {"name": "claude.ai Gmail", "status": "connected"}, {"name": "claude.ai Slack", "status": "connected"}]}), flush=True)
    time.sleep(60)
elif mode == "replay":  # print a recorded stream-json file line by line (its exit code: 1 if the result is_error)
    code = 0
    for line in open(os.environ["FAKE_CLAUDE_REPLAY"], encoding="utf-8"):
        sys.stdout.write(line)
        sys.stdout.flush()
        if '"type": "result"' in line or '"type":"result"' in line:
            code = 1 if json.loads(line).get("is_error") else 0
    sys.exit(code)
elif mode == "live":  # one tool call, then wait for the test's go file before the result: the step must arrive first
    print(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "toolu_live", "name": "Bash", "input": {"command": "npm test"}}]}}), flush=True)
    go = os.environ["FAKE_CLAUDE_GO"]
    deadline = time.time() + 20
    while not os.path.exists(go) and time.time() < deadline:
        time.sleep(0.02)
    print(json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "toolu_live", "content": "3 passed", "is_error": False}]}}))
    print(json.dumps({"type": "result", "is_error": False, "result": "done", "session_id": sid,
                      "total_cost_usd": 0.002, "num_turns": 2}), flush=True)
elif mode == "huge_line":  # one tool result of 3 MB on a single line, then the result
    print(json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "first line\n" + "x" * 3_000_000}]}}))
    print(json.dumps({"type": "result", "is_error": False, "result": "ok", "session_id": sid,
                      "total_cost_usd": 0.001, "num_turns": 1}))
