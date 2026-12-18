# Packaging and shipping Sutra VSM (v0.1.0)

Grilled with the user on 2026-12-18. Goal: ship Sutra VSM today as a local web app that teammates install on
Mac or Windows with one line (or one prompt to Claude), into its own folder of the original repo
`sankalpasawa/sutra`, without touching anything else there. Merging into the Sutra Pro desktop app comes later.

## Decisions

1. **Separate app.** In `sankalpasawa/sutra` it lives in `sutra-vsm/` (sibling of `sutra-pro/`), with its own
   tags `sutra-vsm-vX.Y.Z` and its own workflow `.github/workflows/sutra-vsm-release.yml`. Nothing else in that
   repo changes. One channel only (no beta).
2. **Web form.** The user installs a Python package; `sutra-vsm` starts the local server and opens the browser,
   as today. No Electron yet.
3. **Names.** Distribution and command: `sutra-vsm`. Version `0.1.0`. The import package stays `sutra`.
4. **No clash with Sutra Pro** (teammates have it installed): different command, distribution name, data folder
   and port. Sutra Pro uses `sutra-pro`, `~/.sutra-pro`, port 8780.
5. **Data folder** `~/.sutra-vsm` (override: `SUTRA_VSM_HOME`). On first start, if it doesn't exist and
   `~/.sutra` does, copy (never move) `~/.sutra` into it, so the developer's existing projects still show.
   A fresh install starts empty. The per-workspace `.sutra/` folder keeps its name (renaming would orphan
   existing projects).
6. **Port** 8321 by default. If it's taken, use the next free port and print the URL.
7. **Claude check on first launch.** The server reports whether the `claude` CLI is installed and logged in;
   the UI shows setup steps instead of failing mid-run. Each user's own Claude account pays, as today.
8. **Build in CI, like professional projects.** Git holds source only; no built UI in git. A GitHub Action on a
   `sutra-vsm-v*` tag builds the UI, runs the tests, builds the wheel with the UI inside it, smoke-installs it
   on Linux, macOS and Windows, and attaches the wheel and its `.sha256` to the GitHub Release. Model it on
   Sutra Pro's `sutra-pro-release-wheel.yml`. Tested first on our own repo with a pre-release tag.
   Fallback only if the Action can't be made to work today: commit the built UI.
9. **Install.** One line per OS, from the repo's raw files:
   - Mac/Linux: `curl -fsSL <raw>/sutra-vsm/install.sh | sh`
   - Windows: `irm <raw>/sutra-vsm/install.ps1 | iex`
   Each installs `uv` if missing, finds the latest `sutra-vsm-v*` release, runs
   `uv tool install --force --python 3.12 <wheel url>`, fixes PATH (`uv tool update-shell`), checks for
   `claude`, and prints how to start. Re-running it upgrades.
10. **Update notice.** The server checks the repo's `sutra-vsm-v*` releases at start and every 6 hours (silent on
    failure; off with `SUTRA_VSM_NO_UPDATE_CHECK=1`). The UI shows a banner "Sutra VSM X is available" with the
    one-line upgrade command for the user's OS and a copy button. Releases only, never plain pushes.
11. **README** with proper steps for humans plus a section an AI agent can follow end to end, and a
    paste-into-Claude prompt; `INSTALL.md` written for agents (exact commands per OS, common errors and fixes).
12. **What goes in `sutra-vsm/`:** the product only: `sutra/`, `ui/` source, `prompts/` (or wherever they end
    up inside the package), `tests/`, `pyproject.toml`, `uv.lock`, install scripts, README, INSTALL.md, LICENSE
    if any. Not: our design and planning docs, `docs/threads`, e2e artifacts, scratch files.
13. **v0.1.0 includes the observer.** Packaging work runs in parallel and must not touch observer code; the PR
    goes up once the observer has landed on main.

## Contracts

- `sutra-vsm --version` prints the version.
- `GET /api/version` → `{"version": "0.1.0"}`.
- `GET /api/setup` → `{"claude_installed": bool, "claude_version": str|null, "logged_in": bool|null,
  "ready": bool, "steps": [str]}` (steps: what to do when not ready, per OS).
- `GET /api/update` → `{"current": str, "latest": str|null, "newer": bool, "release_url": str|null,
  "upgrade_command": str|null}` (command for the server's OS). Repo configurable for testing
  (`SUTRA_VSM_UPDATE_REPO`, default `sankalpasawa/sutra`).
- The wheel contains everything the app reads at runtime (built UI at `sutra/api/static`, prompts, any data
  files). Proof: install the wheel into a fresh venv outside the repo, run it, open a project page.

## Work split

- **Runtime thread:** items 3–6, 8–10 (backend side), the contracts above, the wheel contents, the release
  workflow, the install scripts, testing on our repo (pre-release tag, real install on this Windows machine
  from the release, CI covering macOS).
- **UI thread (after the observer UI):** the setup screen, the update banner with copy button, the version in
  the sidebar footer.
- **Orchestrator:** README, INSTALL.md, clean-install check, the port into `sankalpasawa/sutra` and the PR.
