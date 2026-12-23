# Sandbox policy (Q22)

Owner: Runtime (`sutra/workspace/sandbox.py`, enforced by the PreToolUse hook `sutra/workspace/hook.py`).
Tests: `tests/workspace/test_sandbox.py` (a table with allowed or blocked, read or write).

## Purpose

The sandbox stops a unit from **writing or destroying anything outside its own folder**, and from
touching Sutra's own state. It does **not** stop reading: units need interpreters, tools on the
PATH, system folders and the interface files of other units.

## Rules

| Access | Where | Result |
|---|---|---|
| Read or run | anywhere: `C:\Program Files`, `.venv\Scripts\python.exe`, `%APPDATA%\uv\python\...`, the home directory, the whole project workspace (including `<parent>/_interfaces/` and sibling units) | **allowed** |
| Read or run | `<workspace>/.sutra/` | blocked |
| Read or run | credential stores: `~/.ssh`, `~/.aws`, `~/.azure`, `~/.gnupg`, `~/.claude`, `~/.config/gh`, `~/.config/gcloud`, `~/.docker`, `~/.kube`, `~/.git-credentials`, `~/.netrc`, `~/_netrc`, `~/.pypirc`, `~/.npmrc`, `%APPDATA%\gh`, `%APPDATA%\GitHub CLI` | blocked |
| Write, create, delete | the unit's own folder (its cwd), including `scratch/` for temporary files | **allowed** |
| Write, create, delete | `_interfaces/<id>/` for each interface the unit **provides** (from `interface_registered`, `provider == unit`) | **allowed** |
| Write, create, delete | another unit's folder, interfaces the unit doesn't provide, `<workspace>/output/` (published by Sutra), anything outside the workspace (including the CLI's own `...\Temp\claude\...\scratchpad\`), `.sutra/` | blocked |
| Write | `/dev/null`, `NUL`, `$null` | allowed |

The runner computes the write roots for every turn (`ClaudeCodeRunner._write_roots`) and writes them into
the session's `hook.json` as `write_roots`. Without `write_roots`, the whole workspace is writable (the
older behaviour, still used by the module-level helpers).

## Tool calls

- `Write`, `Edit`, `MultiEdit`, `NotebookEdit`: the path must be inside a write root.
- `Read`, `Glob`, `Grep`, `LS`, `NotebookRead`: only `.sutra/` and the credential stores are refused.
- `Bash`, `PowerShell`: the command is parsed best-effort:
  - Tokens are quote-aware, so `"C:\Program Files\x y\a.exe"` stays one token. Backslashes are literal.
  - Heredoc bodies and PowerShell here-strings are data and are skipped.
  - The script in `bash -c "..."`, `powershell -Command "..."`, `cmd /c ...` and `eval` is checked like the command itself.
  - Simple assignments (`SCR="..."`, `$p = '...'`), `$HOME`, `~`, `$env:X`, `%X%` and `$PWD` are expanded. `cd`, `Set-Location`, `pushd` and `popd` are followed, and a subshell `( ... )` restores the cwd afterwards.
  - Only tokens in a **write position** must be inside a write root. Write positions are:
    - redirect targets (`>`, `>>`, `2>`, `*>`);
    - every argument of `rm`, `rmdir`, `del`, `mkdir`, `touch`, `mv`, `tee`, `Remove-Item`, `New-Item`, `Set-Content`, `Out-File` and similar;
    - the destination of `cp`, `copy`, `Copy-Item`, `rsync`, `scp`, `ln` and `robocopy`;
    - the files of `sed -i` and `perl -i`;
    - `dd of=`, `curl -o`, `wget -O` / `-P`, `tar -x -C`, `tar -c -f`, `unzip -d`, the target of `git clone`;
    - `-OutFile`, `-DestinationPath`, `-RedirectStandardOutput`.
  - Every other path-shaped token is checked only against the read deny list. So `/server[.]py/` in `awk` or `grep` is never treated as a path to write.
  - A write target that contains a variable the hook can't resolve is not guessed. It is let through.

## Processes

- **Every CLI call runs in its own process container** (`sutra.runner.procs.ProcessJob`): a Windows Job Object with `KILL_ON_JOB_CLOSE`, or the process group on POSIX.
  - Everything the turn starts joins the job, including a background `python server.py &`, `Start-Process`, and orphans whose parent has already exited.
  - Everything in it is killed when the call ends, is cancelled or times out, and when Sutra exits, because Windows then closes the job's handle.
  - Deliverable runs (the Run button) are separate: `DeliverableRunner` owns and stops them.
- **An agent may stop only programs that belong to its own call**, meaning those in its process container. The hook gets the container's name in `hook.json` and asks the system (`sutra.runner.procs.CallProcesses`): a named Job Object on Windows, the `SUTRA_CALL` variable plus descendants on POSIX.
  - **By PID:** `kill 1234`, `taskkill /PID 1234`, `Stop-Process -Id 1234`. Refused if the process is someone else's. Git Bash's `kill` uses its own process numbers, so these are translated first.
  - **By variable:** allowed when the command itself started the process (`$!`, `$p = Start-Process ... -PassThru`). Any other unknown value (`$(cat pid)`, `(Get-Process word).Id`) is refused: look the PID up first, then use the number.
  - **By command line:** allowed when the filter has the full path of the agent's own folder (`pkill -f <folder>`, `... | Where-Object { $_.CommandLine -like '*<folder>*' } | ForEach-Object { Stop-Process -Id $_.ProcessId }`), and no program outside the call has that folder in its command line. The user may have a file from it open in an editor.
  - **By name, port or any other pattern:** refused (`taskkill /IM` and `/FI`, `pkill`, `killall`, `Stop-Process -Name`, `... | Stop-Process`, `kill -1`, `kill 0`, `xargs kill`, `fuser -k`, `wmic process ... delete`).

  In the real s2 run, units stopped "whatever listens on port 8000". In a v0.1.0 test run, an auditor found Word by name and closed it by number. Either can hit the user's own programs.
- **A program started through COM** (`New-Object -ComObject Word.Application`) is started by Windows, not by the agent, so it isn't in the container. It can't be stopped by PID and isn't closed with the call: use its `Quit()`.

## Temporary files

- `TMPDIR`, `TEMP` and `TMP` point at the unit's `scratch/` folder for everything in the call, the CLI's own scratchpad included.
- `/tmp` in Git Bash can't be redirected: all Git Bash processes of a user share one mount, set by the first of them (tried). Writing there is refused with a message that names the scratch folder.

## Commands that ask the user

`sutra/mcp/permissions.py` uses the same tokenizer. It looks at command names and arguments (`git push`, `curl -X POST`, `shutdown`, ...), also inside `bash -c "..."`, `$(...)` and a heredoc fed to a shell. It doesn't look at other heredoc bodies, program text or quoted strings. A request to `localhost` or `127.0.0.1` doesn't ask. An address it can't work out does.

## Known limits (accepted in Q22)

- Writes made by programs the command runs (`python -c "open('C:/x', 'w')"`, `npm install -g`, `git -C ...`) are not seen. OS-level isolation is out of scope for v1.
- Unresolvable variables in write positions are allowed (see above). References to `.sutra` are refused even through unknown variables.

## Prompt guidance (VSM)

Units should be told: "Your folder is your working directory. Write only inside it; put temporary
files in `scratch/` inside your folder. You may read anything else in the workspace, including
interface files, and run any installed tool." The hook's block message repeats this.
