# Installing Sutra VSM: steps for an AI agent

You are installing Sutra VSM on the user's computer. Follow these steps in order. Run each command, check its result
against the "Check" line, and do not go on if a check fails. Stop and tell the user instead.

**Rules**
- Never ask for, type or store the user's passwords or tokens. Logging in to Claude is done by the user.
- Do not edit the user's shell profile by hand; the installer does what is needed.
- Use the commands exactly as written. Pick the block for the user's OS.

---

## Step 0: Find the OS and shell

- macOS or Linux: use the `sh` blocks.
- Windows: use the `powershell` blocks, in PowerShell (not cmd.exe). Windows PowerShell 5.1 and PowerShell 7 both
  work.

## Step 1: Is it already installed?

```sh
sutra-vsm --version
```

- **Output like `sutra-vsm 0.1.0`:** it is installed. Running Step 2 again upgrades it to the latest release; do so
  only if the user asked for an upgrade. Otherwise skip to Step 3.
- **"command not found" / "not recognized":** go to Step 2.

## Step 2: Install

macOS / Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/sankalpasawa/sutra/main/sutra-vsm/install.sh | sh
```

Windows:

```powershell
irm https://raw.githubusercontent.com/sankalpasawa/sutra/main/sutra-vsm/install.ps1 | iex
```

**What it does:**
1. installs `uv` if missing, from astral.sh's official installer;
2. finds the latest `sutra-vsm-v*` release on GitHub;
3. runs `uv tool install --force --python 3.12 <wheel>`. uv fetches Python 3.12 itself if needed.

**Check:** the output ends with `Sutra VSM sutra-vsm-vX.Y.Z is installed. Start it with: sutra-vsm`.

**If it fails:**
- `could not reach the GitHub API` or `no sutra-vsm release with a wheel found`: there's a network problem or a
  rate limit. Wait a minute and retry once. If it fails again, stop and report.
- `uv was installed but is not on PATH`: tell the user to open a new terminal, then rerun Step 2 there.

**Then:** the `sutra-vsm` command is in `~/.local/bin` (Windows: `%USERPROFILE%\.local\bin`). If your current shell
doesn't see it yet, use the full path for this session:
- macOS / Linux: `~/.local/bin/sutra-vsm`
- Windows: `& "$env:USERPROFILE\.local\bin\sutra-vsm.exe"`

**Check:** `sutra-vsm --version` (or the full path) prints `sutra-vsm X.Y.Z`.

## Step 3: Claude Code

Sutra VSM runs its agents through the Claude Code CLI on the user's own Claude account.

```sh
claude --version
```

- **It prints a version:** installed. Go on to the login check below.
- **Not found:** install it.
  - macOS / Linux: `curl -fsSL https://claude.ai/install.sh | bash`
  - Windows: `irm https://claude.ai/install.ps1 | iex`

  Then run `claude --version` again. If it's still not found, open a new terminal.

**Login:** you cannot do this for the user. Ask them to run `claude` in a terminal, complete the sign-in in the
browser, and type `/exit`. Wait for them to confirm.

**Check:** run

```sh
claude -p "reply with the word ok" --max-turns 1
```

The answer should contain `ok`. If it asks to log in or prints an auth error, the user hasn't finished logging in.

## Step 4: Start it

```sh
sutra-vsm
```

It prints the address, normally `http://127.0.0.1:8321`, and opens the browser. If 8321 is busy it picks the next
free port: read the printed address and do not assume 8321.

- **Leave it running.** This command is a server and keeps running. If you must keep using the terminal, start it in
  the background, or with `--no-browser` in a separate terminal.
- **Check:**
  - `curl -s http://127.0.0.1:<port>/api/version` returns `{"version":"X.Y.Z"}`;
  - `curl -s http://127.0.0.1:<port>/api/setup` returns `"ready": true`. If it's `false`, its `steps` list says what
    is missing; go back to Step 3.

## Step 5: Tell the user

Report:
- the version installed;
- the address it is running at;
- how to start it next time: `sutra-vsm` in a new terminal;
- how to update: rerun the Step 2 command (the app also shows a banner when an update is out);
- where data lives: `~/.sutra-vsm`;
- that runs use their Claude account, with a budget they choose per project.

---

## Reference

| Thing | Value |
|---|---|
| Command | `sutra-vsm` (`--port N`, `--no-browser`, `--version`, `--fake` for a demo without Claude) |
| Default port | 8321, else the next free one |
| Data folder | `~/.sutra-vsm` (env `SUTRA_VSM_HOME` overrides) |
| Releases | GitHub tags `sutra-vsm-vX.Y.Z` on `sankalpasawa/sutra` |
| Upgrade | rerun the Step 2 one-liner |
| Uninstall | `uv tool uninstall sutra-vsm`; data stays in `~/.sutra-vsm` until deleted |
| Turn off the update check | env `SUTRA_VSM_NO_UPDATE_CHECK=1` |
| Installer test options | `SUTRA_VSM_REPO=owner/repo`, `SUTRA_VSM_TAG=sutra-vsm-vX.Y.Z`, `SUTRA_VSM_PRERELEASE=1` |
