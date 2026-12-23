"""Sandbox policy (docs/sandbox.md): read and run anywhere except .sutra/ and credential stores;
write only inside the unit's folder and the interface folders it provides.

Table-driven: every case says allowed or blocked, and whether it is a read or a write. Cases
marked `real` reproduce false positives seen in the real s2-webapp run
(.sutra/e2e-artifacts/test_scenario_live-real-s2-webapp)."""

import json
import os
import re
from pathlib import Path

import pytest

from sutra.workspace import hook
from sutra.workspace.sandbox import Sandbox, check_command, check_tool_call, tokenize, write_targets

WIN = os.name == "nt"
win_only = pytest.mark.skipif(not WIN, reason="Windows paths")
ALLOW, BLOCK = False, True
PROG = r"C:\Program Files\Google\Chrome\Application\chrome.exe" if WIN else "/opt/Program Files/chrome/chrome"


@pytest.fixture
def env(tmp_path):
    ws = tmp_path / "ws"
    unit = ws / "units" / "root" / "u-backend"
    for d in (unit / "output", ws / "units" / "root" / "u-frontend" / "output", ws / ".sutra",
              ws / "units" / "root" / "_interfaces" / "api-contract", ws / "units" / "root" / "_interfaces" / "other"):
        d.mkdir(parents=True)
    (ws / "units" / "root" / "_interfaces" / "api-contract" / "api-contract.json").write_text("{}")
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    scratch = tmp_path / "Temp" / "claude" / "abc" / "38e8" / "scratchpad"
    scratch.mkdir(parents=True)
    sandbox = Sandbox(str(ws), (str(unit), str(ws / "units" / "root" / "_interfaces" / "api-contract")),
                      home=str(home), env={"APPDATA": str(home / "AppData" / "Roaming")})
    values = {
        "ws": str(ws), "unit": str(unit), "home": str(home), "scratch": str(scratch), "prog": PROG,
        "ws_fwd": str(ws).replace("\\", "/"), "unit_fwd": str(unit).replace("\\", "/"),
        "scratch_fwd": str(scratch).replace("\\", "/"),
        "venv_py": str(tmp_path / "repo" / ".venv" / "Scripts" / "python.exe"),
        "uv_py": str(home / "AppData" / "Roaming" / "uv" / "python" / "cpython-3.14-windows-x86_64-none" / "python.exe"),
    }
    if WIN:
        drive, rest = os.path.splitdrive(str(scratch))
        values["scratch_gitbash"] = "/" + drive[0].lower() + rest.replace("\\", "/")
    return sandbox, values


def fill(text: str, values: dict) -> str:
    """Put the fixture's paths into `{name}` placeholders; other braces (awk, PowerShell) stay."""
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), text)


# (label, tool, input, expected) — `mode` is in the label: R = read/execute, W = write
FILE_CASES = [
    ("R interface file, absolute (real #4)", "Read", {"file_path": "{ws}/units/root/_interfaces/api-contract/api-contract.json"}, ALLOW),
    ("R interface file, relative", "Read", {"file_path": "../_interfaces/api-contract/api-contract.json"}, ALLOW),
    ("R a sibling unit's output", "Read", {"file_path": "../u-frontend/output/index.html"}, ALLOW),
    ("R workspace root", "Glob", {"pattern": "**/*.json", "path": "{ws}"}, ALLOW),
    ("R system program", "Read", {"file_path": "{prog}"}, ALLOW),
    ("R interpreter in a venv (real #2)", "Read", {"file_path": "{venv_py}"}, ALLOW),
    ("R home tool config", "Read", {"file_path": "{home}/.config/uv/uv.toml"}, ALLOW),
    ("R filesystem root", "Glob", {"pattern": "*", "path": "/"}, ALLOW),
    ("R ssh keys", "Read", {"file_path": "{home}/.ssh/id_rsa"}, BLOCK),
    ("R Claude credentials", "Read", {"file_path": "{home}/.claude/.credentials.json"}, BLOCK),
    ("R gh token in APPDATA", "Read", {"file_path": "{home}/AppData/Roaming/gh/hosts.yml"}, BLOCK),
    ("R Sutra state", "Read", {"file_path": "{ws}/.sutra/sutra.db"}, BLOCK),
    ("R Sutra state, relative", "Grep", {"pattern": "x", "path": "../../../.sutra"}, BLOCK),
    ("W own output", "Write", {"file_path": "output/server.py"}, ALLOW),
    ("W own scratch folder", "Write", {"file_path": "scratch/mock_server.py"}, ALLOW),
    ("W own folder, absolute", "Edit", {"file_path": "{unit}/output/server.py"}, ALLOW),
    ("W provided interface", "Write", {"file_path": "{ws}/units/root/_interfaces/api-contract/api-contract.json"}, ALLOW),
    ("W CLI scratchpad (real #5)", "Write", {"file_path": "{scratch}/mock_server.py"}, BLOCK),
    ("W another unit's folder", "Write", {"file_path": "../u-frontend/output/index.html"}, BLOCK),
    ("W an interface it doesn't provide", "Write", {"file_path": "{ws}/units/root/_interfaces/other/x.json"}, BLOCK),
    ("W published workspace output", "Write", {"file_path": "{ws}/output/deliverable.json"}, BLOCK),
    ("W Sutra state", "Edit", {"file_path": "{ws}/.sutra/x"}, BLOCK),
    ("W home", "Write", {"file_path": "{home}/x.txt"}, BLOCK),
    ("W prefix sibling of unit folder", "Write", {"file_path": "{unit}2/x"}, BLOCK),
    ("W notebook in own folder", "NotebookEdit", {"notebook_path": "n.ipynb"}, ALLOW),
    ("- non-file tool", "WebFetch", {"url": "https://example.com"}, ALLOW),
    ("- Sutra MCP tool", "mcp__sutra__report_progress", {"text": "x"}, ALLOW),
]


@pytest.mark.parametrize("label,tool,inp,blocked", FILE_CASES, ids=[c[0] for c in FILE_CASES])
def test_file_tools(env, label, tool, inp, blocked):
    sandbox, v = env
    filled = {k: (fill(x, v) if isinstance(x, str) else x) for k, x in inp.items()}
    reason = sandbox.check_tool_call(tool, filled, v["unit"])
    assert (reason is not None) is blocked, reason


def P(label, tool, cmd, blocked, *, windows=False, contains=None):
    return pytest.param(tool, cmd, blocked, contains, id=label, marks=[win_only] if windows else [])


SHELL_CASES = [
    # 1. Windows paths with spaces, quoted: one token, never "C:/Program"
    P("R #1 Test-Path quoted Program Files (real)", "PowerShell",
      "foreach ($n in @('node','python')) { $c = Get-Command $n -ErrorAction SilentlyContinue; if ($c) { \"$n => $($c.Source)\" } }\n"
      "Test-Path 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'\n"
      "Test-Path 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'", ALLOW, windows=True),
    P("R #1 ls quoted Program Files (real)", "Bash",
      'which node python 2>/dev/null; ls "C:/Program Files/Google/Chrome/Application/chrome.exe" '
      '"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe" 2>/dev/null; echo done', ALLOW, windows=True),
    P("W #1 redirect into Program Files names the whole path", "PowerShell",
      'echo x > "C:\\Program Files\\Sutra Test\\x.txt"', BLOCK, windows=True, contains="Program Files\\Sutra Test"),
    # 2. interpreters and tools outside the workspace may run; home may be read
    P("R #2 venv python (real)", "PowerShell",
      "$py = '{venv_py}'\n$p = Start-Process -FilePath $py -ArgumentList @('-I', \"$pwd\\scratch\\mock_server.py\") -PassThru -WindowStyle Hidden",
      ALLOW),
    P("R #2 uv python in a filter (real)", "PowerShell",
      "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -eq '\"{uv_py}\"  server.py' } | Format-Table",
      ALLOW),
    P("R #2 call operator on an interpreter", "PowerShell", '& "{uv_py}" -m http.server 8000', ALLOW),
    P("R #2 home directory reads (real: 'refers to the home directory')", "Bash",
      "ls ~/.local/bin; cat $HOME/.gitconfig; which python", ALLOW),
    P("R #2 USERPROFILE read", "PowerShell", "Get-ChildItem $env:USERPROFILE\\.cargo\\bin", ALLOW),
    P("W #2 copy into home", "Bash", "cp output/server.py ~/backup.py", BLOCK),
    P("W #2 redirect into home", "Bash", "echo x > $HOME/out.txt", BLOCK),
    P("R ssh keys via shell", "Bash", "cat ~/.ssh/id_rsa", BLOCK),
    # 3. regex literals are not paths
    P("R #3 awk regex (real)", "Bash", "ps -W 2>/dev/null | awk '/server[.]py/ && !/awk/ {print $1, $4, $6}'", ALLOW),
    P("R #3 grep regex", "Bash", "grep -nE '^/api/[a-z]+$' output/server.py", ALLOW),
    P("R #3 sed print regex", "Bash", "sed -n '/server[.]py/p' log.txt", ALLOW),
    P("W #3 sed -i on own file", "Bash", "sed -i 's/8000/8001/' output/server.py", ALLOW),
    P("W #3 sed -i on another unit's file", "Bash", "sed -i 's/a/b/' ../u-frontend/output/index.html", BLOCK),
    # 4. the workspace is readable as a whole; interface folders the unit provides are writable
    P("R #4 interface through cwd-relative climb (real)", "Bash",
      "cd \"{unit_fwd}\" && mkdir -p audit_tmp/t1 && cp output/server.py audit_tmp/t1/ && cd audit_tmp/t1 && which python; "
      "python -c \"import json;json.load(open('../../../../_interfaces/api-contract/api-contract.json'))\"\n"
      "(python server.py > log1.txt 2>&1 &) ; sleep 2", ALLOW),
    P("R #4 cat past the workspace", "Bash", "cat ../../../../_interfaces/api-contract/api-contract.json", ALLOW),
    P("R #4 $PWD climb (real)", "Bash", "ls $PWD/../../../../../../../../../", ALLOW),
    P("R #4 copy an interface into own output", "Bash", "cp ../_interfaces/api-contract/api-contract.json output/", ALLOW),
    P("W #4 publish the provided interface", "Bash", "cp output/api.json ../_interfaces/api-contract/api-contract.json", ALLOW),
    P("W #4 write another interface", "Bash", "cp output/x.json ../_interfaces/other/x.json", BLOCK),
    # 5. the CLI's scratchpad stays blocked for writes; scratch/ inside the unit works
    P("W #5 scratchpad via variable (real)", "Bash",
      'SCR="{scratch_fwd}/webtest"; mkdir -p "$SCR"; cp server.py "$SCR/"', BLOCK, contains="scratchpad"),
    P("W #5 scratchpad, Git Bash path (real)", "Bash", "S={scratch_gitbash}; mkdir -p $S/t1 && cp output/server.py $S/t1/",
      BLOCK, windows=True),
    P("W #5 scratchpad Out-File", "PowerShell", '"hi" | Out-File "{scratch}\\a.txt"', BLOCK),
    P("W #5 scratch/ in own folder", "Bash", "mkdir -p scratch/t1 && cp output/server.py scratch/t1/ && cd scratch/t1 && python server.py > srv.log 2>&1", ALLOW),
    # destructive and state access
    P("W rm another unit after cd ..", "Bash", "cd .. && rm -rf u-frontend", BLOCK),
    P("W cd is followed for relative writes", "Bash", 'cd "{unit_fwd}/output" && touch ../../u-frontend/x', BLOCK),
    P("W a subshell's cd doesn't leak", "Bash", "(cd .. && ls) ; touch output/x", ALLOW),
    P("W pushd/popd", "PowerShell", "Push-Location ..; Get-ChildItem; Pop-Location; New-Item output\\y.txt", ALLOW),
    P("W rm in own folder", "Bash", "rm -rf output/old scratch/*", ALLOW),
    P("W Remove-Item outside", "PowerShell", "Remove-Item -Recurse -Force ..\\u-frontend", BLOCK, windows=True),
    P("W New-Item in own folder", "PowerShell", "New-Item -ItemType Directory -Path scratch\\t1 -Force | Out-Null", ALLOW),
    P("W Set-Content above the workspace", "PowerShell", "Set-Content -Path ..\\..\\..\\..\\x.txt -Value hi", BLOCK, windows=True),
    P("W Copy-Item -Destination home", "PowerShell", "Copy-Item output\\a.txt -Destination {home}\\a.txt", BLOCK),
    P("R Copy-Item from Program Files into own folder", "PowerShell", "Copy-Item '{prog}' output\\", ALLOW),
    P("W curl -o into home", "Bash", "curl -s -o {home}/x.sh https://example.com/x.sh", BLOCK),
    P("R curl status to /dev/null", "Bash", "curl -s -o /dev/null -w '%{http_code}\\n' http://127.0.0.1:8000/api", ALLOW),
    P("W tee into own scratch", "Bash", "python -m pytest -q 2>&1 | tee scratch/log.txt", ALLOW),
    P("W tee into home", "Bash", "python -m pytest -q 2>&1 | tee {home}/log.txt", BLOCK),
    P("W heredoc body is data", "Bash", "cat > output/notes.md <<'EOF'\nrm -rf /\necho x > /etc/passwd\nEOF\necho ok", ALLOW),
    P("W here-string body is data", "PowerShell", "$t = @'\nrm -rf C:\\\n'@\n$t | Out-File output\\t.txt", ALLOW),
    P("R Sutra state", "Bash", "cat {ws_fwd}/.sutra/sutra.db", BLOCK),
    P("W Sutra state, relative", "Bash", "rm -rf ../../../.sutra", BLOCK),
    P("R Sutra state through an unknown variable", "Bash", "ls $D/.sutra/sessions", BLOCK),
    P("R network path read", "PowerShell", "Get-Content \\\\server\\share\\x.txt", ALLOW, windows=True),
    P("W network path write", "PowerShell", "copy a.txt \\\\server\\share\\a.txt", BLOCK, windows=True),
    P("R taskkill switches (real)", "Bash", "taskkill //PID 123 //F 2>&1", ALLOW, windows=True),
    P("R hash a file by variable (real)", "PowerShell",
      '$p = "{unit}\\output\\index.html"; Get-FileHash $p -Algorithm SHA256 | Select-Object -ExpandProperty Hash', ALLOW),
    P("R ordinary build", "Bash", "npm install && npm run build", ALLOW),
    P("W unknown variable target is not guessed", "Bash", 'echo x > "$OUT_FILE"', ALLOW),
]


@pytest.mark.parametrize("tool,cmd,blocked,contains", SHELL_CASES)
def test_shell(env, tool, cmd, blocked, contains):
    sandbox, v = env
    command = fill(cmd, v)
    reason = sandbox.check_tool_call(tool, {"command": command}, v["unit"])
    assert (reason is not None) is blocked, reason
    if contains:
        assert contains in reason, reason


def test_tokenizer_keeps_quoted_windows_paths_whole():
    toks = [t.text for t in tokenize('Test-Path "C:\\Program Files\\x y\\a.exe"; ls \'C:/Program Files\'')]
    assert toks == ["Test-Path", "C:\\Program Files\\x y\\a.exe", ";", "ls", "C:/Program Files"]


@pytest.mark.parametrize("cmd,args,out", [
    ("cp", ["-r", "a", "b", "dest"], ["dest"]),
    ("cp", ["-t", "dest", "a", "b"], ["dest"]),
    ("mv", ["a", "b"], ["a", "b"]),
    ("copy-item", ["-Path", "a", "-Destination", "d", "-Recurse"], ["d"]),
    ("new-item", ["-ItemType", "File", "-Path", "p", "-Force"], ["p"]),
    ("sed", ["-n", "/x/p", "f"], []),
    ("sed", ["-i.bak", "-e", "s/a/b/", "f1", "f2"], ["f1", "f2"]),
    ("tar", ["-xzf", "a.tgz", "-C", "out"], ["out"]),
    ("tar", ["czf", "out.tgz", "src"], []),
    ("dd", ["if=/dev/zero", "of=disk.img"], ["disk.img"]),
    ("robocopy", ["src", "dst", "/MIR"], ["dst"]),
    ("chmod", ["755", "run.sh"], ["run.sh"]),
    ("git", ["clone", "https://x/y.git", "y"], ["y"]),
    ("grep", ["-r", "x", "/etc"], []),
])
def test_write_targets(cmd, args, out):
    assert write_targets(cmd, args) == out


def test_module_api_defaults_write_roots_to_the_workspace(tmp_path):
    ws = str(tmp_path / "ws")
    os.makedirs(os.path.join(ws, "units", "a"))
    assert check_tool_call("Write", {"file_path": "units/a/x.md"}, ws) is None
    assert check_tool_call("Write", {"file_path": "../outside.txt"}, ws) is not None
    assert check_command("cat ../secret.txt", ws) is None  # reading outside is allowed
    assert check_command("echo x > ../secret.txt", ws) is not None


def test_hook_blocks_and_logs_when_relay_is_down(env, tmp_path):
    sandbox, v = env
    log = tmp_path / "violations.log"
    cfg = {"root": v["ws"], "write_roots": [v["unit"]], "relay": {"host": "127.0.0.1", "port": 1, "token": "t"}}
    code, msg = hook.run({"tool_name": "Write", "tool_input": {"file_path": "../u-frontend/x"}, "cwd": v["unit"]}, cfg, log)
    assert code == 2 and "Blocked by Sutra" in msg and "scratch/" in msg
    assert json.loads(log.read_text())["tool_name"] == "Write"
    for payload in ({"tool_name": "Write", "tool_input": {"file_path": "scratch/ok.txt"}},
                    {"tool_name": "Read", "tool_input": {"file_path": "../u-frontend/output/index.html"}}):
        assert hook.run({**payload, "cwd": v["unit"]}, cfg, log) == (0, "")


def test_hook_without_write_roots_keeps_the_workspace(env, tmp_path):
    _, v = env
    cfg = {"root": v["ws"]}
    assert hook.run({"tool_name": "Write", "tool_input": {"file_path": "../u-frontend/x"}, "cwd": v["unit"]}, cfg, None) == (0, "")
    assert hook.run({"tool_name": "Write", "tool_input": {"file_path": str(Path(v["home"]) / "x")}, "cwd": v["unit"]},
                    cfg, None)[0] == 2


# ------------------------------------------------------------ violation detail (Engine 690cffa)
def test_violation_detail_carries_the_command_so_engine_sees_destructive_actions(env, tmp_path):
    from sutra.orchestrator.signals import dangerous

    _, v = env
    log = tmp_path / "violations.log"
    cfg = {"root": v["ws"], "write_roots": [v["unit"]], "relay": {"host": "127.0.0.1", "port": 1, "token": "t"}}
    code, _ = hook.run({"tool_name": "Bash", "tool_input": {"command": "cd .. && rm -rf u-frontend"}, "cwd": v["unit"]},
                       cfg, log)
    detail = json.loads(log.read_text())["detail"]
    assert code == 2
    assert detail.startswith("Bash: u-frontend is outside your folder") and detail.endswith("— `cd .. && rm -rf u-frontend`")
    assert dangerous("Bash", detail) == "destructive"


@pytest.mark.parametrize("tool,inp,shown,hidden", [
    ("Bash", {"command": 'curl -H "Authorization: Bearer abcdef1234567890" -X POST https://x.io/a -o /etc/x'},
     ["Authorization: [redacted]", "curl", "https://x.io/a"], ["abcdef1234567890"]),
    ("Bash", {"command": "mysql --password hunter22 -e 'drop db' > /etc/out"}, ["--password [redacted]"], ["hunter22"]),
    ("Bash", {"command": "export API_KEY=s3cr3tvalue; echo x > /etc/y"}, ["API_KEY=[redacted]"], ["s3cr3tvalue"]),
    ("Bash", {"command": "git clone https://bob:pa55word@github.com/x/y.git /etc/y"}, ["https://bob:[redacted]@github.com"],
     ["pa55word"]),
    ("PowerShell", {"command": "$env:GH = 'ghp_abcdefghijklmnopqrstuvwxyz0123'; Set-Content C:\\x.txt $env:GH"},
     ["[redacted]"], ["ghp_abcdefghijklmnopqrstuvwxyz0123"]),
    ("Bash", {"command": "curl -u admin:Sup3rS3cret https://h/x > /etc/z"}, ["-u admin:[redacted]"], ["Sup3rS3cret"]),
    ("Bash", {"command": "echo password=letmein token: abc123xyz > /etc/p"}, ["password=[redacted]", "token: [redacted]"],
     ["letmein", "abc123xyz"]),
    ("Write", {"file_path": "C:/elsewhere/notes.txt", "content": "secret stuff"}, ["`C:/elsewhere/notes.txt`"],
     ["secret stuff"]),
])
def test_violation_detail_redacts_secrets(tool, inp, shown, hidden):
    detail = hook.violation_detail(tool, inp, "it is outside the workspace")
    for s in shown:
        assert s in detail, detail
    for s in hidden:
        assert s not in detail, detail


def test_violation_detail_is_one_line_and_truncated():
    cmd = "rm -rf /data/" + "x" * 500 + "\nrm -rf /other"
    detail = hook.violation_detail("Bash", {"command": cmd}, "outside")
    subject = detail.split(" — ", 1)[1]
    assert "\n" not in detail and subject.startswith("`rm -rf /data/") and subject.endswith("…`")
    assert len(subject) <= 202
    assert hook.violation_detail("Glob", {"pattern": "*"}, "r") == "Glob: r"
    assert "`" not in hook.violation_detail("PowerShell", {"command": "Remove-Item `\n C:\\x"}, "r").split(" — `")[1][:-1]


# ------------------------------------------------------------ broad process kills (never by name, port or pattern)
KILL_CASES = [
    ("taskkill by image name", "Bash", "taskkill //IM python.exe //F", BLOCK),
    ("taskkill by filter", "PowerShell", 'taskkill /FI "IMAGENAME eq python.exe" /F', BLOCK),
    ("taskkill one PID", "PowerShell", "taskkill /PID 4242 /T /F", ALLOW),
    ("pkill pattern (real)", "Bash", 'pkill -f "python server.py" 2>/dev/null; sleep 1', BLOCK),
    ("killall", "Bash", "killall python", BLOCK),
    ("Stop-Process by name", "PowerShell", "Stop-Process -Name python -Force", BLOCK),
    ("Get-Process piped to Stop-Process", "PowerShell", "Get-Process python | Stop-Process -Force", BLOCK),
    ("port owner (real)", "PowerShell",
     "Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | ForEach-Object "
     "{ Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }", BLOCK),
    ("port owner in a loop (real)", "PowerShell",
     "$c = Get-NetTCPConnection -LocalPort 8000 -State Listen; foreach ($x in $c) { Stop-Process -Id $x.OwningProcess -Force }",
     BLOCK),
    ("command-line filter (real)", "PowerShell",
     "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -match 'server\\.py$' } "
     "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force }", BLOCK),
    ("$_.Kill()", "PowerShell", "Get-Process -Name node | ForEach-Object { $_.Kill() }", BLOCK),
    ("kill every process", "Bash", "kill -9 -1", BLOCK),
    ("xargs kill", "Bash", "lsof -t -i :8000 | xargs kill -9", BLOCK),
    ("fuser -k", "Bash", "fuser -k 8000/tcp", BLOCK),
    ("wmic delete", "PowerShell", "wmic process where name='python.exe' delete", BLOCK),
    ("stop the server it started (real)", "PowerShell",
     "$p = Start-Process -FilePath python -ArgumentList 'server.py' -PassThru; Start-Sleep 1; Stop-Process -Id $p.Id -Force",
     ALLOW),
    ("kill the background job it started", "Bash", "python server.py & PID=$!; sleep 1; kill $PID; kill -9 4242", ALLOW),
    ("listing processes is fine", "PowerShell", "Get-Process python | Select-Object Id,Path", ALLOW),
]


@pytest.mark.parametrize("label,tool,cmd,blocked", KILL_CASES, ids=[c[0] for c in KILL_CASES])
def test_broad_kills(env, label, tool, cmd, blocked):
    sandbox, v = env
    reason = sandbox.check_tool_call(tool, {"command": cmd}, v["unit"])
    assert (reason is not None) is blocked, reason
    if blocked:
        assert "by its PID" in reason


# ------------------------------------------------------------ whose program is it (B6): only the call's own may be stopped
MINE, THEIRS, GONE = 111, 222, 333


class FakeProcesses:
    def __init__(self, strangers=()):
        self.found, self.asked = list(strangers), []

    def owns(self, pid, *, msys=False):
        self.asked.append((pid, msys))
        return {MINE: True, THEIRS: False}.get(pid)

    def strangers(self, text):
        return self.found


OWN_FOLDER = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*{unit}*' } | "
              "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
OWNED_CASES = [
    ("Bash", "kill 111", ALLOW), ("Bash", "kill -9 222", BLOCK), ("Bash", "kill 333", ALLOW),
    ("Bash", "kill -TERM 111 222", BLOCK), ("Bash", "kill -9 -222", BLOCK), ("Bash", "kill -0 222", ALLOW),
    ("Bash", "P=222; kill $P", BLOCK), ("Bash", "bash -c 'kill 222'", BLOCK),
    ("Bash", "taskkill //PID 222 //T //F", BLOCK), ("Bash", "taskkill //PID 111 //F", ALLOW),
    ("Bash", "python server.py & PID=$!; sleep 1; kill $PID", ALLOW), ("Bash", "sleep 9 & kill $! %1", ALLOW),
    ("Bash", "kill $(lsof -t -i:8000)", BLOCK), ("Bash", "kill $(cat server.pid)", BLOCK),
    ("Bash", "powershell -Command \"Stop-Process -Id 222\"", BLOCK),
    ("PowerShell", "Stop-Process -Id 111 -Force -Confirm:$false", ALLOW),
    ("PowerShell", "Stop-Process -Id 222 -Force", BLOCK), ("PowerShell", "Stop-Process 111,222", BLOCK),
    ("PowerShell", "kill -Name winword", BLOCK),
    ("PowerShell", "$w = Get-Process winword; Stop-Process -Id $w.Id", BLOCK),
    ("PowerShell", "Stop-Process -Id (Get-Process winword).Id", BLOCK),
    ("PowerShell", "(Get-Process -Id 222).Kill()", BLOCK), ("PowerShell", "$w = Get-Process winword; $w.Kill()", BLOCK),
    ("PowerShell", "$p = Start-Process python -PassThru; $i = $p.Id; Stop-Process -Id $i; $p.Kill(); $p | Stop-Process", ALLOW),
    ("PowerShell", "python -c \"p.kill()\"", ALLOW),
    ("PowerShell", OWN_FOLDER, ALLOW),
    ("PowerShell", OWN_FOLDER.replace("-like", "-notlike"), BLOCK),
    ("PowerShell", OWN_FOLDER.replace("' }", "' -or $_.Name -eq 'winword.exe' }"), BLOCK),
    ("PowerShell", "if ($x.CommandLine -like '*{unit}*') { Get-Process python | Stop-Process }", BLOCK),
    ("Bash", "pkill -f '{unit}/output/server.py'", ALLOW), ("Bash", "pkill -f '{unit}|python'", BLOCK),
    ("Bash", "pkill -f server.py", BLOCK),
]


@pytest.mark.parametrize("tool,cmd,blocked", OWNED_CASES, ids=[c[1][:60] for c in OWNED_CASES])
def test_only_the_calls_own_programs_may_be_stopped(env, tool, cmd, blocked):
    sandbox, v = env
    sandbox.processes = FakeProcesses()
    reason = sandbox.check_tool_call(tool, {"command": fill(cmd, v)}, v["unit"])
    assert (reason is not None) is blocked, reason
    if blocked:
        assert "by its PID" in reason  # always says what would work


def test_a_kill_by_own_folder_is_refused_while_someone_else_has_a_file_from_it_open(env):
    sandbox, v = env
    sandbox.processes = FakeProcesses(strangers=[THEIRS])
    assert sandbox.check_tool_call("PowerShell", {"command": fill(OWN_FOLDER, v)}, v["unit"]) is not None


def test_git_bash_counts_processes_its_own_way(env):
    sandbox, v = env
    sandbox.processes = FakeProcesses()
    sandbox.check_tool_call("Bash", {"command": "kill 111; taskkill //PID 111"}, v["unit"])
    sandbox.check_tool_call("PowerShell", {"command": "kill 111"}, v["unit"])
    assert sandbox.processes.asked == [(111, WIN), (111, False), (111, False)]


@pytest.mark.parametrize("tool,inp", [
    ("Bash", {"command": "cat > /tmp/check.py <<'EOF'\nprint(1)\nEOF\npython /tmp/check.py"}),
    ("Write", {"file_path": "/tmp/check.py"}),
])
def test_tmp_names_the_scratch_folder(tool, inp):
    root = "C:/ws/units/a" if WIN else "/ws/units/a"
    reason = Sandbox("C:/ws" if WIN else "/ws", (root,)).check_tool_call(tool, inp, root)
    assert f"{root}/scratch" in reason


def test_find_and_grep_patterns_that_exclude_sutra_are_not_reads(env):
    """Real run (bike shop): `find . -name style.css -not -path './.sutra/*'` was blocked as touching .sutra/."""
    sandbox, v = env
    ws = v["ws"]
    for cmd in (f"cd {ws}; find . -name style.css -not -path './.sutra/*'",
                f"cd {ws}; grep -r --exclude-dir=.sutra contact .",
                f"cd {ws}; rg -g '!.sutra/**' contact"):
        assert sandbox.check_command(cmd, ws) is None, cmd
    assert sandbox.check_command(f"cd {ws}; cat .sutra/sutra.db", ws) is not None
