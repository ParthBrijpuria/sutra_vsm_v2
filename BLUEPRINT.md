# Sutra v1: build blueprint

How Sutra v1 gets built from the decisions in [DESIGN_DECISIONS.md](DESIGN_DECISIONS.md). Vocabulary follows [GLOSSARY.md](GLOSSARY.md); the deliberate design choices are in [docs/adr/](docs/adr).

## Roles

- **Orchestrator**: the main Claude thread (this conversation). It owns the contracts, starts and briefs the worker threads, reviews their work, resolves conflicts between them, and runs the integration.
- **Worker threads**: four T3 Code threads, all working **in this same folder** (no worktrees), each owning a fixed set of paths. The user can open and talk to any thread directly.
- **User**: approves each phase gate, answers product questions that threads escalate, and tests the result.

## Toolchain (verified on the user's machine)

| Tool | Version | Use |
|---|---|---|
| Claude Code CLI | 2.1.346 | every AI call (ADR 0001) |
| Python | 3.14 | engine (target `>=3.12`) |
| uv | 0.11 | Python environment and packaging |
| Node / npm | 26 / 11 | UI build only; not needed by end users |
| git | 2.56 | repo, workspace snapshots |

## Repository layout

Every path has exactly one owner. A thread only writes inside the paths it owns.

```
sutra_vsm_2/
├── BLUEPRINT.md, DESIGN_DECISIONS.md, GLOSSARY.md   ← orchestrator
├── docs/adr/                         ← orchestrator
├── docs/threads/<thread>.md          ← each thread's own progress log
├── pyproject.toml, uv.lock           ← orchestrator (threads request dependency changes)
├── sutra/
│   ├── core/          ← orchestrator: CONTRACTS (models, events, tool signatures, protocols)
│   ├── store/         ← Engine thread: SQLite event store, projections, replay
│   ├── orchestrator/  ← Engine thread: event loop, scheduler, budget ledger, signals, approvals
│   ├── api/           ← Engine thread: FastAPI REST + WebSocket + static UI serving
│   ├── runner/        ← Runtime thread: CLI runner protocol impl (Claude Code), fake runner
│   ├── mcp/           ← Runtime thread: Sutra MCP server, tool sets per role, permission bridge
│   ├── workspace/     ← Runtime thread: folder layout, sandbox hook, git snapshots, deliverable hosting/run
│   ├── vsm/           ← VSM thread: S2 code, S3/S3*/S4/S5/leaf role drivers, rubric, routing, intake, follow-ups
│   └── cli.py         ← Engine thread: `sutra` entry point and startup checks
├── prompts/           ← VSM thread: role prompt templates
├── ui/                ← UI thread: Vite + React app
├── tests/<area>/      ← each thread tests its own area; tests/e2e/ ← orchestrator
└── fixtures/          ← orchestrator: recorded event streams and fake CLI scripts shared by all threads
```

## Working rules for every thread

1. **Read first:** this blueprint, DESIGN_DECISIONS.md, GLOSSARY.md, the ADRs and `sutra/core/`.
2. **Stay inside your paths.** If you need a change elsewhere, ask its owner. If you need a contract change (`sutra/core/`, `fixtures/`, `pyproject.toml`), ask the orchestrator; don't edit them yourself.
3. **Build against contracts and fakes, not against other threads' code in progress.** The fake runner, recorded event fixtures and protocol interfaces in `sutra/core/` exist so the four threads never wait for each other.
4. **Commit only your own paths:** `git add <your paths>` then `git commit -m "<area>: ..."`. Never `git add -A`, never commit another thread's files, never rewrite history. If git reports `index.lock`, wait a few seconds and retry.
5. **Keep `docs/threads/<thread>.md` current:** done, in progress, blocked on, questions for the orchestrator.
6. **Tests come with the code.** `uv run pytest tests/<area>` (or `npm test` in `ui/`) must pass before every commit.
7. **Use the glossary words** in code names, UI text and logs (unit, leaf unit, contract, budget bundle, change request…).
8. **Nothing beyond this blueprint.** If something seems necessary, raise it instead.
9. **Saving Claude usage:** purely mechanical work may go to the Antigravity CLI (`agy`). **All logical work is done by Opus** (the user's rule), and every line agy writes is reviewed and committed by the thread itself.
10. **Never `git stash`, `git reset` or `git checkout -- .`** in this shared folder: it would take other threads' uncommitted work with it.
11. **Check before you Write a new file, and commit new files early.** Untracked files are not in git, so overwriting another thread's new file destroys it.

---

## Phase 0: Contracts and CLI spike

**Who:** the orchestrator alone, in this thread. **Goal:** make parallel work possible by fixing every interface the threads share, and replace assumptions about the CLI with verified facts.

### 0.1 Scaffold
- `pyproject.toml` (uv, Python `>=3.12`, package `sutra`, entry point `sutra = sutra.cli:main`), dependencies: fastapi, uvicorn, pydantic v2, aiosqlite, mcp (Python SDK), pytest, pytest-asyncio.
- `ui/` scaffolded with Vite + React + TypeScript + Tailwind + shadcn/ui so the UI thread starts from a working build.
- `.gitignore`, `docs/threads/`, `fixtures/`, empty packages for every area.

### 0.2 CLI spike (verified facts, written to `docs/cli-facts.md`)
Run real `claude` commands on this machine and record exactly how each of these works:
- headless `-p` with `--output-format json` and `stream-json`: where cost, token usage, turns and the session ID appear
- `--session-id` / `--resume` for persistent sessions per agent role; where session files live
- `--model`, `--max-turns`, `--append-system-prompt` / system prompt flags
- `--mcp-config` + `--strict-mcp-config` to attach the Sutra MCP server per session; whether the user's own connectors (Gmail, Slack) still load in headless mode
- `--allowedTools` / `--disallowedTools` / permission modes for each role's permission matrix (Q16)
- `--permission-prompt-tool` round trip: the request shape and the allow/deny response shape (Q33)
- PreToolUse hook configuration per session (settings file or flag) and blocking behaviour on Windows (Q22)
- `--add-dir` and cwd behaviour
- error and exit shapes for: rate or usage limit, auth missing, crash (Q54)
- running 4 headless processes at once

Anything that turns out impossible is written down with the fallback chosen, and DESIGN_DECISIONS.md is updated.

### 0.3 Contracts in `sutra/core/` (pydantic models; the source of truth)
- **Domain:** `Project`, `Unit` (id, parent_id, depth, state, goal, identity, checks per level), `UnitState` (Working, Delivered, Accepted, Final), project status (Intake, Running, Ready, Failed), `BudgetBundle` (cost_usd, turns, seconds: an estimate against the project's deadline).
- **Documents:** `IdentityStatement` + `Tascoi`, `Contract`, `AcceptanceCriterion`, `SplitProposal`, `RubricVerdict` (score per factor, verdict approve/reject, with "again" when the plan goes back to be corrected, and reason), `InterfaceSpec`, `BoardDecision`, `AuditResult`, `DeliverableManifest`, `FollowUp` (question or change request), `ChangeRequest`, `PolicyLayer` (organisation, goal brief, child identity) with a `narrows(parent)` check.
- **Event catalog:** one typed event per fact, for example `ProjectCreated`, `IntakeQuestionAsked`, `IdentityProposed`, `IdentityApproved`, `UnitCreated`, `ContractSigned`, `SplitProposed`, `SplitDecided`, `UnitStateChanged`, `InterfacePublished`, `BoardDecisionPosted`, `ConflictRaised`, `ConflictResolved`, `AuditCompleted`, `ReworkRouted`, `BudgetConsumed`, `BudgetReturned`, `AlgedonicSignalRaised`, `ApprovalRequested`, `ApprovalResolved`, `PermissionRequested`, `PermissionResolved`, `AgentCallStarted`, `AgentCallFinished`, `RateLimitPaused`, `RateLimitResumed`, `FollowUpReceived`, `FollowUpClassified`, `ChangeRequestQueued`, `WorkspaceSnapshotted`, `DeliverableManifestWritten`, `ProjectStatusChanged`. Each event carries `project_id`, `unit_id?`, `seq`, `ts`, `payload`.
- **Protocols:**
  - `AgentRunner`: start or resume a role session, send a turn, and get back the text, cost, usage and session ID. Swappable (ADR 0001).
  - `EventStore`: append, read, subscribe.
  - `RoleDriver`: given an event and the unit's state, return the decisions or commands to apply.
  - `WorkspaceManager`.
- **Sutra MCP tool signatures** for each role (Q34). This draft is finalised in Phase 0:

| Tool | Leaf | S2 (LLM) | S3 | S3* | S4 | S5 |
|---|---|---|---|---|---|---|
| `read_contract` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `report_progress` | ✓ | | | | | |
| `propose_split` / `report_limit` | ✓ | | | | | |
| `submit_deliverable` | ✓ | | ✓ (integrated) | | | |
| `post_to_s2` / `raise_conflict` | ✓ | | | | | |
| `publish_interface` | ✓ | | | | | |
| `resolve_conflict` | | ✓ | | | | |
| `sign_contracts` / `decide_split` / `route_rework` / `route_change` | | | ✓ | | | |
| `record_audit` | | | | ✓ | | |
| `record_analysis` (activities, axes, limits, impact) | | | | | ✓ | |
| `set_identity` / `settle_escalation` / `classify_follow_up` | | | | | | ✓ |
| `raise_signal` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `request_approval` | | | ✓ | | | ✓ |

- **API contract:** REST routes plus a WebSocket that streams events, written as an OpenAPI schema with TypeScript types generated into `ui/src/contracts/`.
- **Fixtures:**
  - `fixtures/events/*.jsonl`: realistic recorded event streams (a small project; a project with a depth-2 split, an audit rejection, an algedonic signal and a change request; a failed project).
  - `fixtures/fake_cli/`: scripted CLI responses for the fake runner.

### Phase 0 gate (user approves)
- `docs/cli-facts.md` complete, with DESIGN_DECISIONS.md updated wherever reality differed.
- The contracts import cleanly and round-trip the fixtures, and `uv run pytest tests/core` passes.
- The UI scaffold builds.

---

## Phase 1: Build the four areas in parallel

**Who:** four worker threads, started by the orchestrator at the same time. Each builds its area against `sutra/core` contracts, fixtures and fakes. **The orchestrator** reviews commits, answers questions, makes contract changes, and keeps the threads from drifting apart.

### Thread 1: Engine (`sutra/store`, `sutra/orchestrator`, `sutra/api`, `sutra/cli.py`)
- **Event store:** SQLite in `<workspace>/.sutra/sutra.db`, append-only `events` table, projections (projects, units, contracts, budgets, approvals), subscribe for live streaming, **full replay after a crash** (Q39).
- **Orchestrator loop:** event-driven, no timers (Q38). It turns events into role invocations through `RoleDriver`s, keeps a job queue with a **global concurrency cap** (default 4, Q18), and handles pause, resume and cancel for the whole project or a single unit (Q29).
- **Budget ledger:** carve cost and turns from the parent by estimate, keep the parent's protected amount, charge each call's reported cost and turns, check the project's deadline, return leftovers, pay rework from the child's leftovers and then the parent's shared contingency (Q9, Q24, Q31).
- **Limits and signals:** depth cap 3; the five algedonic triggers with thresholds from settings (Q21); approval queue for permissions, escalations, intake, change requests and signals, with the scopes once, unit, run (Q33).
- **Rate limits:** pause the whole queue, publish the resume time, resume automatically; retry failed calls twice with backoff (Q54).
- **Follow-up queue:** questions are answered immediately; change requests wait as cards until the project is Ready, then run in order (Q62).
- **API:** FastAPI REST + WebSocket event stream; serves the built UI; settings (models per role, caps, thresholds, policy text, budget presets: Q53); project list in `~/.sutra/projects.json` (Q48).
- **`sutra` command:** starts the server, opens the browser, checks that the Claude CLI is installed and logged in (Q46).
- **Tests:** replay determinism; budget arithmetic; queue and cap behaviour; each signal trigger; pause and resume; a scripted project end to end on the fake runner.

### Thread 2: Runtime (`sutra/runner`, `sutra/mcp`, `sutra/workspace`)
- **`ClaudeCodeRunner`:** implements `AgentRunner` with asyncio subprocesses, one persistent session per (unit, role) (Q15). Per-role model, allowed tools and MCP config (Q16, Q36). Parses JSON output into cost, usage and turns. Classifies errors (rate limit, auth, crash). Works on Windows first (Q47).
- **`FakeRunner`:** replays `fixtures/fake_cli` scripts deterministically, so the other threads can use it.
- **Sutra MCP server:** the tools from the Phase 0 table. Each session gets only its role's tools, identified by its unit and role, and every call is validated and written as an event (Q34).
- **Permission bridge:** a `--permission-prompt-tool` implementation that writes `PermissionRequested`, waits for the user's decision, and applies the once, unit or run scope. Only the requesting unit pauses (Q33). Outbound and irreversible tools always ask; reads are free (Q23).
- **Sandbox hook:** a PreToolUse hook that blocks file paths and shell commands outside the workspace and logs a policy-violation event (Q22).
- **Workspace manager:**
  - the `.sutra/`, `units/<nested>/` and `output/` layout (Q35)
  - file ownership per unit, as S2 needs it
  - git snapshots at intake approval, at Final, and at the start and end of each change request; diffs and rollback; a separate branch if the user already has a repo (Q60)
- **Deliverables:**
  - read `output/deliverable.json`
  - host web deliverables on localhost (Q51)
  - "Show in folder"
  - a Run button that runs the manifest command with streamed output, started only by the user's click (Q52)
- **Tests:** output parsing against recorded real CLI output from the Phase 0 spike, MCP tool validation, hook blocking, snapshot and rollback, and a smoke test with the real CLI that is skipped in CI.

### Thread 3: VSM logic (`sutra/vsm`, `prompts/`)
- **Role drivers** for S5, S4, S3, S3*, the leaf, and S2-LLM. Each one builds its prompt from a template, calls the `AgentRunner`, and turns the result (MCP tool calls) into commands.
- **Intake:** root S5 asks 0–5 clarifying questions, then the identity statement and TASCOI. Root S4 lists activities, axes and what stops one worker. Unless a split is called for, one worker does the job; otherwise root S3 proposes the first operational units and contracts and weighs them against one worker. The whole design then goes to the user for approval (Q26, Q42, Q55).
- **Splits:** the leaf proposes on intake or mid-work (Q20). The parent S3 approves, rejects or sends the plan back to be corrected (at most twice in a row): a split needs a limit that a split can solve, no simpler remedy and a sound plan, and is then weighed against one worker (Q8, Q25). A worker that something stops can also report it (`report_limit`), and S3 picks the simplest remedy. When a split is approved, the unit becomes a viable system with its own S2–S5 (Q10, ADR 0003). Child identity is generated and checked with `narrows()` (Q11).
- **S2 as code** (Q37): dependency graph (block and release, cycle detection), interface registry (shape checks, change notices), file ownership, decision board, publish/subscribe. A Haiku check on posts tagged `decision`. S2 proposes fixes and S3 decides when a contract would change. **Siblings are never revealed** (Q41, ADR 0002).
- **Audit and integration:** acceptance criteria fixed at contract time; S3* checks with tools first and an LLM judge otherwise (Q7). The parent S3 integrates the children's outputs and the parent S3* audits the result, with the children's checks as evidence (Q28). States move Working → Delivered → Accepted → Final, and rejections route down one level at a time (Q30, Q32).
- **Follow-ups:** S5 classifies each one as a question or a change request (Q57). Questions are answered from state and history. A change request gets an identity check, an S4 impact analysis, then routing one level at a time to an existing operational unit or a new one, so only units on that path wake up (Q58, Q64).
- **Failure analysis:** what failed, where and why, plus suggested fixes for the failure view (Q63).
- **Run report** and **deliverable manifest** requirements written into the root contract (Q45, Q50).
- **Prompt templates** in `prompts/<role>.md` with placeholders (Q43).
- **Tests:** each driver on scripted `FakeRunner` outputs; S2 graph and registry unit tests; the rubric's verdict parsing; `narrows()` property tests; routing tests on recorded trees.

### Thread 4: UI (`ui/`)
- **Stack:** Vite, React, TypeScript, Tailwind, shadcn/ui, React Flow + ELK.js, Motion, TanStack Query, Geist font (Q44a). Minimal and polished, inspired by AI-native products; light and dark themes.
- **Built entirely against `fixtures/events/*.jsonl`** through a mock event source, switching to the real WebSocket in Phase 2 with one config flag.
- **Shell:** left sidebar with New project at the top, then sections *Needs your approval* (pinned first), *Running*, *Ready*, *Failed* (Q61).
- **Intake flow:** chat-style clarifying questions, then the identity card (TASCOI and statement), then a preview graph of the first structure, then Approve / Edit / Cancel (Q55).
- **Organisation graph (centrepiece, Q49):**
  - top-down tree laid out by ELK, animating smoothly when splits happen
  - node cards showing state colour, checks per level, budget ring and S2–S5 activity dots
  - solid edges from parent to child; dashed interface edges routed through S2; message pulses; a red algedonic pulse travelling to the root; the active unit glows; approval badges
  - semantic zoom; click a node to open unit detail
  - **replay scrubber** that rebuilds the tree at any point in the event sequence
- **Unit detail panel:** contract, policy, budget bundle, S2–S5 activity, events, outputs, CLI transcript.
- **Approvals panel:** permissions (once / unit / run / deny), escalations, signals, change-request cards.
- **Event timeline, run controls** (pause, resume, cancel), **always-open chat box** for follow-ups (questions answered inline, change requests shown as queued cards; Q62).
- **Failure view** (Q63), **deliverables section** (Open link, Show in folder, Run with live output, run instructions; Q45, Q50–Q52), **run report** view, **diffs per change request with rollback** (Q60), and **Settings** (Q53).
- **Tests:** component tests on the fixtures; a Playwright smoke test that loads each fixture and scrubs through it.

### Phase 1 gate (user approves)
- Each area's tests pass, and each thread's log shows its scope as done.
- The UI plays every fixture convincingly, which the user reviews for look and feel.
- A scripted project runs end to end on the `FakeRunner` through the real engine and VSM drivers (headless, checked by the orchestrator).

---

## Phase 2: Integration with the real CLI

**Who:** the orchestrator leads; all four threads stay open to fix issues in their own areas.

- Wire the real pieces: Engine + `ClaudeCodeRunner` + MCP server + VSM drivers + UI over the live WebSocket.
- **Golden-path scenarios** in `tests/e2e/`, run with the real Claude CLI and small budgets:
  1. A small research report (no split)
  2. A small web app (depth-1 split, interfaces, integration, localhost deliverable)
  3. A goal that forces a mid-work split to depth 2
  4. A forced audit rejection at the parent level, routed down and fixed
  5. An outbound action triggering a permission prompt, answered with "allow for this run"
  6. Budget exhaustion, giving a failure view, then a fixing change request that resumes the project
  7. A question and a change request sent while running: the question answered immediately, the change queued and run once Ready
  8. Crash and restart mid-project, then replay and resume
- The orchestrator runs each scenario, records what broke, and sends each issue to the thread that owns the area. Contract changes happen only through the orchestrator.
- Prompt tuning for each role, based on real transcripts (the VSM thread, with the orchestrator reviewing).

### Phase 2 gate (user approves)
All eight scenarios pass on the user's Windows machine, and the user runs at least one project of their own from the UI.

---

## Phase 3: Hardening and shipping v1

**Who:** the orchestrator plus whichever threads own the remaining work.

- **Packaging:** the built UI goes inside the wheel; `pip install sutra` / `uv tool install`, then `sutra` starts everything. Startup checks give clear errors (Engine and Runtime threads).
- **Windows hardening:** paths, process trees (killing CLI processes on cancel), long paths, encoding (Runtime thread).
- **UI polish:** motion details, empty states, loading and error states, accessibility, dark mode (UI thread).
- **Prompt and rubric polish** from Phase 2 transcripts (VSM thread).
- **Docs:** README (install, first project, concepts with diagrams), settings reference, troubleshooting (orchestrator).
- **Final review:** a full review of the diff and a security pass on the sandbox hook and permission bridge (orchestrator).

### Phase 3 gate (the v1 release)
A fresh install on the user's machine runs a project from goal to deliverable without help.

---

## How the orchestrator runs the threads

- **Starting threads:** four T3 threads named `Sutra · Engine`, `Sutra · Runtime`, `Sutra · VSM`, `Sutra · UI`, all in this folder with no worktree, started together at the start of Phase 1. Each brief contains: its section of this blueprint, the working rules, the documents to read, the paths it owns, its first milestone, and how to reach the orchestrator.
- **Talking to the threads:** you can chat with any thread directly at any time. The orchestrator reads thread logs (`docs/threads/*.md`) and thread conversations at milestones, sends follow-up instructions, and passes cross-thread requests along.
- **Contract changes:** a thread asks; the orchestrator changes `sutra/core/` (and regenerates the UI types) and tells every affected thread.
- **Git:** one branch (`main`) in one working folder. Threads commit only their own paths, and the orchestrator pushes to GitHub at each gate once the token has write access.
- **Phase gates:** the orchestrator reports to the user at each gate with a demo and the test status, and the next phase starts only after the user approves.

## Main risks and how they're handled

| Risk | Mitigation |
|---|---|
| The CLI can't do something the design assumes (headless connectors, permission prompt tool, hooks on Windows) | The Phase 0 spike verifies every assumption before any thread depends on it, and the fallback is recorded |
| Threads in one folder step on each other | Strict ownership of paths, commits limited to own paths, contracts owned only by the orchestrator, fakes so no thread waits on another |
| Contracts drift during Phase 1 | A single source in `sutra/core/`, with UI types generated from it and fixtures checked by the contract tests |
| Real agent runs are expensive or non-deterministic | Most tests use the `FakeRunner` and recorded fixtures; real-CLI end-to-end tests use small budgets and run only in Phase 2 |
| Cost of a full S2–S5 in every unit | S2 is mostly code; cheaper models where judgement matters less; depth cap 3; budgets carved from the parent |
| Rate limits during parallel development and testing | Concurrency cap, whole-queue pause, and short real-CLI scenarios |
