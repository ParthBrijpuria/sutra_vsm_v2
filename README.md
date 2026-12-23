# Sutra VSM

**Give it a goal. It builds an organisation of Claude agents to deliver it, and shows you every step.**

> **This branch is a preview of v0.2, not a release.** The installer below gives you v0.1; [CHANGES-V02.md](CHANGES-V02.md) says what is new.
> To try v0.2, run it from this branch (you need git, [uv](https://docs.astral.sh/uv/), Node and Claude Code):

```sh
git clone -b v0.2 https://github.com/ParthBrijpuria/sutra_vsm_v2
cd sutra_vsm_v2/ui
npm ci
npm run build
cd ..
uv run sutra-vsm
```

It uses the same data folder as v0.1 (`~/.sutra-vsm`). To keep them apart, set `SUTRA_VSM_HOME` to another folder first.

## Install

### Install with Claude (easiest)

Let Claude do it. Open Claude Code (or any coding agent that can run commands) and paste:

```text
Install Sutra VSM for me by following
https://raw.githubusercontent.com/sankalpasawa/sutra/main/sutra-vsm/INSTALL.md
exactly. Check each step's result before going on, and stop and tell me if a step fails or needs me
(for example, logging in to Claude). When it is done, start it and tell me the address it prints.
```

**For AI agents:** the exact steps, with checks and failure handling, are in [INSTALL.md](INSTALL.md).

### Install it yourself

**Before you start, you need:**

- **A computer:** macOS, Linux or Windows 10/11.
- **[Claude Code](https://docs.claude.com/en/docs/claude-code), installed and logged in.** If it isn't, the installer
  and the app both show you the two commands needed (see [below](#setting-up-claude-code)).

You don't need Python, Node or git. The installer handles Python for you through
[uv](https://docs.astral.sh/uv/).

#### 1. Run the installer

**macOS / Linux:** open Terminal and paste

```sh
curl -fsSL https://raw.githubusercontent.com/sankalpasawa/sutra/main/sutra-vsm/install.sh | sh
```

**Windows:** open PowerShell (Start menu → type "PowerShell") and paste

```powershell
irm https://raw.githubusercontent.com/sankalpasawa/sutra/main/sutra-vsm/install.ps1 | iex
```

The installer:
1. installs uv if you don't have it;
2. downloads the latest Sutra VSM release;
3. installs it as the `sutra-vsm` command;
4. checks that Claude Code is ready.

It ends with `Sutra VSM … is installed. Start it with: sutra-vsm`.

#### 2. Start it

Open a **new** terminal window, so it picks up the new command, and run

```sh
sutra-vsm
```

Your browser opens at **http://127.0.0.1:8321**. If something else is using that port, Sutra VSM picks the next free
one and prints the address. Keep the terminal open while you use it; press `Ctrl+C` there to stop it.

#### 3. Run your first goal

1. Click **New project**, type a goal (e.g. *"Write a small CLI todo app in Python with tests"*) and pick a budget.
   Start small: the **$2** preset is enough to see a full run.
2. Answer S5's intake questions.
3. Watch the organisation form in the **VSM** view, or switch to **Flow** to follow it step by step. Use the ask bar
   at any time.
4. When it finishes, everything the units produced is in the project's workspace folder.

### Updating

When a new version is out, a banner at the top of the app shows the update command. It's the same one-liner from
step 1: run it, then restart `sutra-vsm`. Your projects are kept.

### Setting up Claude Code

If Claude Code is missing or logged out, Sutra VSM shows a setup screen instead of the canvas. The steps:

| | macOS / Linux | Windows (PowerShell) |
|---|---|---|
| 1. Install | `curl -fsSL https://claude.ai/install.sh \| bash` | `irm https://claude.ai/install.ps1 \| iex` |
| 2. Log in | run `claude`, finish the sign-in, then type `/exit` | same |
| 3. | reload the Sutra VSM page | same |

---

## What it is

![The VSM view of a running project](docs/images/vsm-view.png)

Sutra VSM is built on Stafford Beer's **Viable System Model**, a design for organisations that can manage
themselves. One agent working through a long task loses track, overspends and checks its own work. Sutra VSM sets up
the roles a well-run team has instead:

| System | Role | What it does in a run |
|---|---|---|
| **S5** | Policy | Asks you a few questions, then writes the project's identity: purpose, limits and what "done" means. |
| **S4** | Strategist | Looks ahead: what the work involves, whether to split it, and what could go wrong. |
| **S3** | Manager | Decides the structure, hands out the work, integrates the results and sends back what isn't good enough. |
| **S3\*** | Auditor | Independently checks finished work against the acceptance criteria. |
| **S2** | Coordinator | Stops units from clashing: who owns which file, what depends on what, and the shared board. |
| **S1** | Units | Do the actual work in a sandboxed workspace. A unit with big work becomes a whole VSM of its own. |

When something goes badly wrong (the budget runs low, a policy is broken, audits keep failing), an
**algedonic signal** goes straight to the top and the run pauses for your decision.

## What you get

- **A live VSM view:** the organisation as it forms, its units nested inside one another, each with its status,
  spend and messages.
- **A Flow view:** every step of the run as swim lanes (S5, S4, S3, S3\*, S2 and each unit), with plain-English
  captions, so you can see what happened and who contributed what.

  ![The Flow view](docs/images/flow-view.png)
- **Ask anything:** an ask bar that answers questions like "why did S3 split this?" or "what caused that signal?"
  from the run's own record, with links to the evidence.
- **Budgets you control:** dollars, turns and time per project. Sutra VSM keeps a reserve and stops before it
  overspends.
- **Your machine, your account:** everything runs locally through Claude Code on your own Claude subscription or API
  key. Projects are stored in `~/.sutra-vsm`.
- **Update notices:** a banner tells you when a new version is out and gives you the command to run.

> Sutra VSM is separate from Sutra Pro, which lives in this repo's `sutra-pro/` folder. It has its own data folder
> (`~/.sutra-vsm`) and port (8321), so both can be installed side by side.

---

## Using it day to day

| Command | What it does |
|---|---|
| `sutra-vsm` | Start the app and open the browser |
| `sutra-vsm --port 9000` | Use a specific port |
| `sutra-vsm --no-browser` | Start without opening a browser |
| `sutra-vsm --fake` | Demo mode: a stand-in that finishes any goal without calling Claude (no cost) |
| `sutra-vsm --version` | Show the installed version |
| `uv tool uninstall sutra-vsm` | Uninstall. Your projects stay in `~/.sutra-vsm` until you delete that folder. |

**Costs.** Every agent call uses your Claude account. Each project has a hard budget (presets: $2 / $10 / $40, with
matching turn and time limits). Each part of the work gets what it is expected to need, and one shared amount is kept
for whichever part runs over. Sutra VSM warns at low budget, and stops rather than overspend. The Flow view's captions and the ask bar have their own small meter, capped at $1 per project.

**Where things are.**
- **The app's data:** `~/.sutra-vsm` (Windows: `C:\Users\<you>\.sutra-vsm`).
- **A project's files:** its workspace folder.
- **The full event log:** `<workspace>/.sutra/sutra.db`.

### Troubleshooting

| What you see | Fix |
|---|---|
| `sutra-vsm: command not found` / `not recognized` | Open a new terminal window. The installer added `~/.local/bin` to your PATH, and only new windows see it. |
| The setup screen won't go away | In a terminal, run `claude`. If it asks you to log in, do so, `/exit`, then reload the page. |
| `no sutra-vsm release with a wheel found` | There's no release yet, or GitHub rate-limited you. Wait a few minutes and run the installer again. |
| The browser didn't open / the wrong page | Use the address printed in the terminal; the port may not be 8321. |
| A run paused with a red signal | That's an algedonic signal: budget, policy or repeated audit failure. Open it, read the reason and choose how to continue. |

---

## For developers

```sh
git clone -b v0.2 https://github.com/ParthBrijpuria/sutra_vsm_v2
cd sutra_vsm_v2
uv sync                                  # Python 3.12+ deps
(cd ui && npm ci && npm run build)       # the React UI, into ui/dist
uv run sutra-vsm                         # serves ui/dist from the checkout
uv run pytest -q                         # backend tests
```

For UI work, run `npm run dev` in `ui/` against a running backend, or open the UI with `?source=mock`.

**Layout**
- `sutra/` is the Python backend: the engine (an event-sourced SQLite log), the VSM roles, the Claude Code runner,
  the observer and the FastAPI API.
- `prompts/` holds the prompt for each role.
- `ui/` is the React UI.
- `tests/` holds the pytest suite.

**Read more**
- [BLUEPRINT.md](BLUEPRINT.md): how the whole system works.
- [DESIGN_DECISIONS.md](DESIGN_DECISIONS.md) and [docs/adr/](docs/adr/): why it works that way.
- [GLOSSARY.md](GLOSSARY.md): the vocabulary.
- [docs/observer.md](docs/observer.md): the Flow view and the ask agent.
- [docs/packaging.md](docs/packaging.md): packaging and releases.

**Releasing**
1. Bump `version` in `pyproject.toml`.
2. Push a tag `sutra-vsm-vX.Y.Z` that matches it. A `-rc.N` suffix makes a pre-release.

The `sutra-vsm-release` GitHub Action then builds the UI and the wheel, runs the tests, installs the wheel on Linux,
macOS and Windows, and attaches it to the GitHub release. The installers and the in-app update banner pick it up from
there.
