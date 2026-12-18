# Engine thread log

Owns `sutra/store/`, `sutra/orchestrator/`, `sutra/api/`, `sutra/cli.py`, `tests/store/`, `tests/orchestrator/`, `tests/api/`.

## Plan

### Milestone 1: event store, projections, replay
1. `sutra/store/sqlite.py`: `SqliteEventStore` implementing `core.protocols.EventStore`.
   - One SQLite file per workspace (`<workspace>/.sutra/sutra.db`), WAL mode, through aiosqlite.
   - Append-only `events(project_id, seq, type, unit_id, ts, data)` with `PRIMARY KEY(project_id, seq)`.
     No UPDATE or DELETE anywhere. `seq` is assigned inside the write transaction (max+1 per project), under an asyncio lock.
   - `read(project_id, after_seq)`, `subscribe(project_id | None)` through per-subscriber asyncio queues,
     published only after the commit.
   - `StoreHub`: several stores (one per workspace) behind one `subscribe(None)` for the API.
2. `sutra/store/projection.py`: a pure, deterministic fold `ProjectState.apply(event)` over the core events.
   - Projects (status, paused, root unit), units (tree, depth, kind, state, checks, paused, blocked), contracts, policies.
   - Budgets per unit (`UnitBudget`: allocated, reserve, delegated, spent), approvals (pending and resolved, with
     scope), signals, interfaces, board decisions, conflicts, follow-ups and change requests, calls in flight.
   - Projections are rebuilt in memory by replaying the log: that is the crash recovery (Q39). The fold is the only
     place state is derived, so the live state and a replay can't disagree.
3. Budget fold rules (for the ledger in milestone 2):
   - `BudgetAllocated(unit, from=P, amount, reserve)`: unit.allocated += amount, unit.reserve = reserve; P.delegated += amount.
   - `BudgetConsumed(unit, amount)`: unit.spent += amount.
   - `BudgetReturned(unit, to=P, amount)`: unit.allocated -= amount; P.delegated -= amount.
   - `ReserveDrawn(unit, from=P, amount)`: P.reserve -= amount, P.delegated += amount; unit.allocated += amount.
   - `BudgetToppedUp(root, amount)`: root.allocated += amount.
4. Tests (`tests/store/`): append and seq, read after, subscribe live, reopen the file and get the same events,
   load each `fixtures/events/*.jsonl` and check the projected tree, states, checks, budgets and approvals;
   replay determinism (fold of a replay equals the live fold, at every prefix).

### Milestone 2: orchestrator (fakes only)
Event-driven loop, job queue with the global concurrency cap, budget ledger, depth cap, five algedonic triggers,
approval queue (once / unit / run), pause/resume/cancel, rate-limit pause and retries, follow-up queue.

### Milestone 3: API, settings, `sutra` command
FastAPI routes and WebSocket exactly as `sutra/core/api.py`, `~/.sutra/settings.json` and `~/.sutra/projects.json`,
startup check for the Claude CLI.

## Done
- Read the blueprint, design decisions (incl. F1–F5), glossary, ADRs, CLI facts, `sutra/core`, fixtures.
- **Milestone 1** (`uv run pytest tests/store`: 21 passed).
  - `sutra/store/sqlite.py`: `SqliteEventStore` (WAL, append-only enforced by triggers, seq assigned in a
    `BEGIN IMMEDIATE` transaction so a second process appending to the same file stays consistent,
    `append_many` all-or-nothing, publish after commit), `StoreHub`, `stream_from` (backlog then live, no gap or duplicate).
  - `sutra/store/projection.py`: `ProjectState` fold over every core event type: project, units/tree, policies and
    policy chain, contracts, analyses, pending splits and verdicts, interfaces, blocked units, boards, conflicts,
    audits and failures in a row, rework reasons, budgets, signals, approvals and standing permission grants
    (unit/run), calls in flight, rate-limit state, follow-ups, change requests, snapshots, manifest, failure, report.
  - `sutra/store/project_log.py`: `ProjectLog` = store + live projection; `open` replays (crash recovery).
  - Tests load every fixture through the real store, close, reopen, replay, and check tree, states, checks, budgets
    (carve, reserve draws, top-up), approvals, grants, follow-ups and change requests; mid-stream prefixes; replay
    determinism at every prefix; append-only; two connections on one file.

- **Milestone 2** (`uv run pytest tests/store tests/orchestrator`: 62 passed), on fake drivers and a scripted runner.
  - `orchestrator/engine.py`: `Engine` (all open projects, the shared runner, the global concurrency `Limiter`,
    the rate-limit pause, connector discovery cache) and `ProjectOrchestrator` (one consumer per project: apply
    event → engine reactions → wake drivers whose `triggers()` include the event, one job per (driver, unit);
    one turn at a time per (unit, role) session; a gate parks jobs while paused, cancelled, rate limited or waiting
    on a signal decision).
  - `orchestrator/metered.py`: `EngineUnitRunner` implements `core.views.UnitRunner.call(role, system_prompt, turn)`
    over `MeteredRunner`: budget check (cost, turns, wall-clock deadline) with the call's `max_cost_usd` set to what
    is left, the cap, `AgentCallStarted/Finished` (with `turn.purpose`) + `BudgetConsumed`, 2 retries with 2 s/8 s
    backoff, AUTH/BUDGET not retried, rate limits pause every project's queue until the resume time and don't use
    up retries.
  - `orchestrator/sessions.py`: the session spec: deterministic uuid5 session id per (project, unit, role); cwd = the
    unit's folder; model from Settings; `ROLE_BUILTIN_TOOLS`/`ROLE_TOOLS`; reads and in-workspace edits pre-approved,
    S3* may run Bash/PowerShell checks without asking; connectors not on a leaf unit's allowlist (and all of them for
    meta-system roles) go to `disallowed_tools`; `sandbox_root` = workspace. Resume iff the projection has seen the
    session take a turn (or a call cut off by a restart).
  - `orchestrator/ledger.py`: carve (from `available`, child keeps 15%), charge, return leftovers on Accepted, rework
    draw (shortfall of 15% of the contract, from the parent's reserve), grant after a low-budget signal (25% of the
    unit's allocation from the parent's reserve), split fit.
  - `orchestrator/signals.py`: low budget (below threshold or exhausted/deadline, once until the unit gets more),
    policy violation (hook blocks, widening child identities), repeated audit failure (at N), limit exceeded (depth
    cap or budget, on `split_proposed`: the parent's S3 is not woken). S3–S4 deadlock comes from VSM (`raise_signal`);
    any signal without an approval gets one.
  - `orchestrator/guards.py`: every driver event passes through: depth cap, carve within the parent's available,
    reserve forced to `reserve_fraction`, child policy must `narrows()`, engine-only events refused (drivers may set
    a project Failed, never Running/Ready). A refused unit takes its earlier events in the batch with it.
  - `orchestrator/splits.py`: the engine applies an approved split (or S3's counter), the approved intake design, and
    a change routed to a `new_child`: UnitKindChanged, UnitCreated (policy = parent's narrowed to the child's goal),
    BudgetAllocated, ContractSigned, InterfaceRegistered with child keys rewritten to unit ids.
  - Reactions: design proposed → design approval; design approved → snapshot + Running + first structure; root Final →
    (change request end) snapshot + Ready; Ready → approval for the head of the change-request queue; approved →
    top-up + snapshot + ChangeRequestStarted + Running; signal choices `grant` (reserve draw) / `stop` (cancel + Failed).
  - Crash recovery: replay; open calls closed (`interrupted: Sutra restarted`); events after the dispatch cursor
    reacted to again; unfinished jobs (`jobs` table) re-run and resume their sessions.
  - `store`: `StoreHub` is a full `EventStore` routed by project, for `ClaudeCodeRunner(engine.hub)`; appends are
    shielded from cancellation.

- **Contract follow-ups** (66 passed): `ChildIdentityWritten` is projected after the guard re-checks `narrows()`
  against the parent and that `written_by` is the parent (else refused, POLICY_VIOLATION signal); a child's leaf
  calls wait (parked) until it exists. Every `DesignProposed` gets a design approval; on approval the engine signs
  `ContractSigned(u-root, design.contract)` and applies the structure only when it is set.

- **Milestone 3** (`uv run pytest tests/store tests/orchestrator tests/api`: 81 passed; real `sutra` smoke-run OK).
  - `api/app.py`: `create_app(Services)` with every route in `sutra/core/api.py`; engine refusals → 409, unknown ids →
    404, missing optional services → 501. `POST /api/projects` refuses a workspace that already holds a project.
    PATCH/DELETE change requests → `ChangeRequestEdited`/`ChangeRequestWithdrawn` (queued only; withdrawing closes
    its pending approval). Rollback only to one of the project's snapshots (+ `WorkspaceRolledBack`). Deliverables:
    open (Runtime's localhost hosting), reveal (entry point must stay inside the workspace), run (only this route,
    `user_initiated=True`). Transcript = the CLI's session files for the unit's (deterministic) session ids. Report =
    the run report file inside the workspace. Settings PUT persists and updates the live concurrency cap.
  - WebSocket `/api/stream?project=&after=`: subscribe, send the backlog, `backlog_done`, then live events (no gap,
    no duplicate); unknown project → close 4404; no project → live events of every project.
  - Serves the built UI (`sutra/api/static` when packaged, else `ui/dist`) with single-page-app fallback.
  - `api/home.py`: `~/.sutra/settings.json` and `~/.sutra/projects.json` (atomic writes; `SUTRA_HOME` overrides).
    Registered projects are reopened (replay + recovery) at startup.
  - `api/health.py` + `cli.py`: `sutra [--host] [--port 8321] [--no-browser] [--skip-check]`: checks the CLI
    (`shutil.which` + `claude --version`) and a login, refuses to start otherwise, wires `ClaudeCodeRunner(engine.hub)`,
    `GitWorkspaceManager`, deliverable hosting/runner and the VSM drivers, then opens the browser.

- **Phase 1 gate requests** (`uv run pytest tests/store tests/orchestrator tests/api`: 84 passed, 2 xfailed).
  - VSM Q8: `target_unit` may return `str | list[str] | None`; one job per listed unit (deduped, unknown units
    skipped). Test: `test_target_unit_may_wake_several_units`.
  - `ConflictResolved.replaces`: the projection drops those decision ids from every board, so `UnitView.board` and
    `own_board` no longer show superseded decisions. Test: `test_superseded_board_decisions_leave_the_views`.
  - **Gate e2e done** (`tests/orchestrator/test_gate_e2e.py`): the real `Engine` + `sutra.vsm.drivers.default_drivers()`
    + Runtime's `FakeRunner`, with tool calls going through `SutraToolHandlers(engine.hub)` and the real
    `publish_interface` check. Passing: intake questions → answers → identity → S4 activities → S3 first structure
    → design approval (snapshot "intake approved") → split into `u-backend`/`u-frontend` with interface `i-api`
    (keys rewritten) → parent S5 writes both child identities (narrowing) → S2 blocks the frontend → backend
    publishes the interface (valid) → frontend unblocked → both leaves `submit_deliverable`. The test also checks
    that sessions start fresh once and resume afterwards, and that every call is metered to its unit. The script is
    used up exactly.
- **Gate e2e green** (after VSM milestone 3, 8e7ba49/c6bbda4; full `uv run pytest -q`: 422 passed, 6 skipped, the
  skips being the opt-in real-CLI tests). `tests/orchestrator/test_gate_e2e.py`, with no xfail left:
  - The script now has VSM's real turns: S3* `audit` (an `AuditResult` with one result per criterion; the root's are
    `a1` + `root-manifest` + `root-usage`), root S3 `integrate` (`{summary, paths}`), and `route rework`
    (`{fix_here, assignments}`). The leaf `rework` turn resubmits. The test writes the files the sessions would have
    written, including a valid `output/deliverable.json`.
  - `test_gate_intake_design_split_and_leaf_work`: intake → split → identities → interface → submissions; sessions
    and metering.
  - `test_gate_audits_integration_ready`: child audits → one integration → root audit → children
    Delivered → Accepted → Final, Ready, "final" snapshot, manifest recorded, run report on disk, leftovers returned.
  - `test_gate_rework_path`: the root audit fails blaming the frontend → `route rework` → `ReworkRouted(u-root →
    u-frontend)` → leaf rework → frontend re-audited → second integration → root passes → Ready.
  - No VSM bugs found.

- **Phase 2, Engine's part** (full `uv run pytest -q`: 454 passed, 14 skipped, 2 xfailed (VSM's)).
  - **Real wiring:** `sutra` already started the engine, `ClaudeCodeRunner(engine.hub)` (which runs the MCP relay
    in-process), VSM's `default_drivers()`, the built UI from `ui/dist` on the same port, and the live WebSocket.
    New: `sutra --fake [SCRIPT]` uses Runtime's `FakeRunner`, with tool calls going through
    `SutraToolHandlers(engine.hub)` and `check_sessions=False`, because after a restart the fake has forgotten the
    sessions the engine resumes. It skips the CLI check. `SCRIPT` is a JSON path or a fixture name (default
    `small`).
  - **Out of budget fails the project (Q21, Q63):**
    - The low-budget signal still asks first.
    - Once it is decided and the unit has nothing left (denied, "continue" at the root, or a grant the parent's
      reserve couldn't cover), the engine appends `ProjectCancelled` + `Failed` with the reason
      `Out of budget: <unit> (<why>)`. Before this, the unit just stalled in Running.
    - A call that hits its cost ceiling and leaves the unit exhausted goes through the same path, resuming its
      session after a grant. A per-call ceiling alone is not exhaustion.
    - This also applies during intake.
    - Any-time calls (follow-up answers, the failure analysis) skip the budget check, with a ceiling of at least
      $0.25, and are still charged.
    - A driver that fails because its unit was cancelled is no longer recorded as an engine error.
  - **Change requests reopen a failed project (Q63):** the queue also runs from Failed, but not after a failure at
    intake, where there is no design to fix. Approving a change request tops up the budget, takes a snapshot,
    starts it and sets Running; starting it clears the cancellation.
  - **e2e harness `tests/e2e/live.py`** (the orchestrator decided both harnesses stay; `harness.py` is VSM's
    in-process driver):
    - Runs the real `sutra` command in a subprocess with a temporary `SUTRA_HOME` and workspace, and drives it over
      REST like the UI does.
    - The `live` fixture runs `[fake]` always and `[real]` only when `SUTRA_REAL_CLI=1`.
    - Hard cost cap: $1.50, or `SUTRA_E2E_COST_CAP`. Crossing it cancels the project and fails the test.
    - `Approver`: intake answers, design, permission scope, a choice per signal trigger, change requests.
    - `srv.kill()` kills the whole process tree, like a crash.
    - On failure it saves to `.sutra/e2e-artifacts/<test>/`: the event log read straight from SQLite, the server
      log, the fake scripts, the CLI transcripts of every session (real mode) and the run report.
    - The module docstring documents its API for VSM and Runtime. VSM already uses it (`test_scenarios_live.py`).
    - `test_live_harness.py` tests the cost cap.
  - **Scenario 6** (`test_scenario_6_budget.py`): exhaustion → low-budget signal (continue) → `Out of budget` →
    failure analysis and run report → the suggested fix sent as a change request with a top-up → Running → Ready,
    change request completed. Passes in fake mode, three runs in a row.
  - **Scenario 8** (`test_scenario_8_crash.py`): kill mid-turn → restart on the same home → replay → the
    interrupted call is closed with `interrupted: Sutra restarted` → only the unfinished turn reruns, resuming its
    session → Ready. Finished work isn't repeated, and the log stays one unbroken sequence. Passes in fake mode,
    three runs in a row. Neither scenario has been run for real yet; the orchestrator runs those.
  - Incident: at 19:08 I overwrote VSM's untracked `tests/e2e/harness.py` with a Write. I reported it at once,
    and VSM re-created it from its transcript. Separately, VSM's commit e46a83f swept in my staged
    `test_scenario_8_crash.py` (fine, the content is mine). I now check paths before writing and stage and commit in
    one command with a pathspec.

- **Session race and mid-work split paths** (from VSM's scenario 3; full suite: 465 passed, 14 skipped, 2 xfailed).
  - Resume was decided from `state.sessions`, which is only updated when the consumer applies `AgentCallFinished`,
    so a back-to-back turn in the same session could start fresh ("Session ID … is already in use"). Fixes:
    - (a) `ProjectOrchestrator.started_sessions` records each session the moment its call returns; resume is
      decided from it plus the replayed `state.sessions`. `MeteredRunner` also waits until its own
      `AgentCallFinished` is applied before returning.
    - (b) A call into another role's session (S3 asking S4) takes that session's lock for the call. The job lock
      stays on the driver's own session, and both use the same lock table.
    - (c) "already in use" is retried at once as a resume (once, not counted as a retry). A resume that finds no
      conversation still falls back to a fresh start.
    Tests: `test_back_to_back_jobs_resume_the_session_they_share` (FakeRunner with session checks, 12 turns),
    `test_a_call_to_another_role_waits_for_that_session`, `test_session_already_in_use_is_retried_as_a_resume`.
  - The race fix exposed a second engine bug in scenario 3: an approved mid-work split was applied from the raw
    `SplitProposed` proposal, which VSM normalises only for judging. Its interface was registered at `questions.json`,
    so the publish was invalid and the consumer stayed blocked. `splits.split_events` now applies the proposal
    well-formed:
    - interface paths go to `<parent folder>/_interfaces/<id>/<file>`;
    - providers and consumers named by key, title or `child:<title>` become unit ids;
    - contracts get their provides and consumes.
    This is idempotent for already-normalised proposals. Test: `test_raw_mid_work_split_is_applied_well_formed`.
  - Scenario 3 still needs a one-line fix in VSM's script (`tests/e2e/scenarios.py`): `S3_QUESTIONS` should be
    `units/root/u-practice/_interfaces/i-questions/questions.json`. Unit folders are `<parent>/<unit id>`, as in
    the fixtures. With that change and these engine fixes, scenario 3 runs to Ready, uses its whole script and
    passes its check (verified locally with a patched copy). Its strict xfail will then report XPASS and can be
    removed.

- **UI findings against `sutra --fake`** (full suite: 473 passed, 14 skipped, 2 xfailed).
  - **`sutra --fake` completes any goal:** a bare `--fake` now uses `sutra/orchestrator/demo.py`'s `DemoRunner`
    instead of a fixed script. `--fake SCRIPT` still replays a FakeRunner script.
    - It answers each turn from its role, its purpose and the project's event log. Each project gets one intake
      question, a split into Groundwork and Deliverable joined by interface `i-notes`, leaf work through the real
      tool handlers (files written, interface published, submit), audits per contract criterion, and root
      integration with `output/result.md` and `output/deliverable.json`.
    - It also handles questions, change requests (routed with `extra_budget`), rework (fixed in the integration)
      and failure analysis.
    - Any other schema gets a minimal schema-valid instance.
    - Turns cost $0.01 and take 0.3 s, so the UI shows activity.
    - Tests: two goals through intake, Ready, a question and a change request with the real VSM drivers. Also a
      real `sutra --fake` subprocess driven to Ready over REST.
  - **`DriverFailed` and retry (a7b3682):**
    - A driver that raises appends `DriverFailed(unit, role, trigger_seq, error)` after its job is marked failed.
      Drivers of cancelled units are excluded. It still goes to `orch.errors` too.
    - `POST /api/projects/{id}/units/{uid}/retry` → `retry_driver`: checks the failure, refuses a second retry,
      appends `DriverRetried`, reopens the failed job row (so a crash re-runs it) and runs the trigger event again
      for only the driver(s) of that role whose job failed. Two drivers can share a role, so this goes by the jobs
      table: the new store helpers `failed_jobs` and `reopen_job`.
    - The projection keeps `driver_failures`, cleared on retry.
  - **Deliverable runs:**
    - The run route now returns the runner's own run id, the one its output chunks carry. Before, it minted a
      different id.
    - `POST …/deliverables/runs/{run_id}/stop` and `GET …/runs/{run_id}/log` are added (404 for another project's
      run or an unknown run).
    - `run_output` WebSocket frames: `Services.publish_run_output` is the runner's `on_output`. Each stream
      forwards chunks of its own project's runs, or all runs when it has no project. The runner now writes
      run started/finished events through the hub.
    - Test with the real `DeliverableRunner`: output streamed with the right id, the log saved, and a long run
      stopped.
  - **Engine fix the demo exposed:** a granted low-budget signal now draws 25% of the unit's *contract* budget, not
    of its current allocation. After an accepted unit returns its leftover, its allocation equals what it spent,
    so a reopened unit's grant could round down to 0 turns and fail the project. Test:
    `test_grant_after_leftover_return_is_a_share_of_the_contract`.
  - **For VSM, FYI:** a change routed to an existing, already-accepted child without `extra_budget` starts with an
    empty budget, because its leftover went back. It then needs a low-budget grant (now enough), or the project
    fails. S3's route-change prompt or check may want to require `extra_budget` for such children.

- **Deliverable Run, from UI's findings (ui.md, 3c96f29):**
  - **The demo deliverable has a Run.** The DemoRunner's manifest now lists a second item, "Ticker" (script,
    `output/ticker.py`). Its `run_command` is one line, `"<sys.executable>" -c "...print('tick', i)...sleep(0.25)
    for 40"`: it prints every 0.25 s for 10 s and exits 0, using the full interpreter path, so it works through
    cmd.exe with no Python on PATH. Tested with the real `DeliverableRunner` (ticks stream, the run can be stopped).
  - **Run means "start it".** The run route uses the `run_command`, else the `serve_command` (`kind="serve"`);
    neither gives 409 "has no run or serve command". It now returns `{"run_id", "kind", "url"}`. `url` is set for
    served items: the manifest has no URL field, so it is the first localhost URL in the entry point, description
    or serve command, else a port in the serve command or description (`--port N`, `-p N`, `PORT=N`, `port N`,
    `http.server N`), else null. Tests with the fake and the real runner.
  - **Multi-line commands (Windows):** the run route refuses with 409 any run, serve or setup command that spans
    lines ("put each step in setup_steps"), and starts nothing. I chose refusing over a temp `.cmd` file: a `.cmd`
    file runs every line even after one fails, changes quoting and `%` handling, and needs cleanup, while
    `setup_steps` already gives one step per line with stop-on-failure. The route check is a safety net: the
    agent should hear about it at manifest validation (VSM's `read_manifest` / `check_manifest`), so the
    rework loop fixes it before Final. Asked VSM through the orchestrator.

- **Output layout (VSM 2ad1433):** the DemoRunner, the gate e2e and scenarios 6 and 8 write the root's output
  to `units/root/output/` (manifest included; entry points `output/...`, relative to the root's folder). A root
  that does the work itself writes its file there too. Children keep writing in their own folders. The demo and
  gate tests check the published `<workspace>/output/` copy. VSM was told in vsm.md that its transitional
  fallback can go.

- **Fewer signals (from the real s2-webapp run: 13 policy and 4 low-budget approvals):**
  - **Blocked tool calls:** every `PolicyViolationBlocked` is still recorded, and the block still reaches the
    agent as the tool's error. A `policy_violation` signal is raised only when (`signals.policy_violation`):
    - the unit has had 3 blocks within its current turn (the unit's oldest call in flight), or 5 in all; both
      are counted from the human's last decision on one of its policy signals, so "continue" restarts the
      count; or
    - the blocked action is clearly dangerous: `signals.dangerous` finds an outbound action (network path,
      URL, curl/wget/Invoke-WebRequest/ssh/scp, git push, publish) or a destructive one (rm/del/rmdir/
      Remove-Item/format, `-rf`, reg delete, git reset --hard). It matches command words, not path segments.
      None of the 13 blocks from the real run counts as dangerous.
  - **One pending signal per (unit, trigger)**, for every trigger the engine raises, low_budget included
    (`_signal_events`). That covers signals already appended but not yet applied, and duplicates in one batch.
    Agent- or driver-raised `AlgedonicSignalRaised` events still get their approval.
  - Tests: three blocks in one turn, five over a unit's life, outbound at once, nothing while one is
    pending, the count restarting after "continue", one pending low_budget per unit, and the classifier.
  - **The run's 4 low-budget signals were not concurrent:** each was granted before the next was raised. A
    grant of 25% of the contract's budget was spent within a minute, and the unit went low again. De-dup
    alone doesn't stop that (see Questions).

- **Repeat low-budget asks (Q-E11 decision):** grants stay at 25% of the contract budget. When a unit is
  asked again within 30 minutes of a grant to it (`signals.REPEAT_WINDOW`), the signal's detail adds:
  grants so far and their total; spend since the last grant and over what time; the rework count (failed
  audits) with the last failing criterion and its evidence. "stop" becomes the first option (`stop, grant, deny`
  or `stop, continue`). Test: `test_repeat_low_budget_ask_shows_the_grants_and_puts_stop_first`.

- **After VSM d148b41 and core 2e0d1bf:**
  - **Gate:** `test_gate_second_root_failure_brings_s4_advice`: a second root audit failure brings S4's
    "audit failures advice" before root S3's second routing, and the advice reaches root S3's prompt. The other
    gate tests don't reach it (one root failure).
  - **`AgentTurn.ephemeral`:** `EngineUnitRunner` runs it without the session lock. `MeteredRunner` gives it a
    new random session id per attempt, never resumes it, and keeps it out of `started_sessions`. The projection
    records a (unit, role) session only for calls on the unit's deterministic session id: `session_id()` moved
    to `sutra/store/session_ids.py`, and `sutra.orchestrator.sessions` re-exports it. Budget stays on the unit.
  - **Contract reviews:** `contract_review_requests` and `contract_reviews` per child, plus `reviews_of()` and
    `review_pending()` in the projection. Not in UnitView yet (VSM counts from history; offered in vsm.md).
  - Tests: one-off sessions (fresh ids, never resumed, the unit pays, its own session untouched), a retry starting
    another one-off session, no wait on a busy role lock, review counts.

- **Process-kill audit (orchestrator, re the 15:35–15:38 UTC deaths of the real s2 run and the :8790 demo
  server).** Every kill command in my session transcript (all Bash/PowerShell calls searched for taskkill,
  Stop-Process, kill, Get-Process, Get-NetTCPConnection):
  - **12:56 UTC, one kill by port.** After smoke-testing `sutra` that I had started myself on port 8399:
    `Get-NetTCPConnection -LocalPort 8399 -State Listen | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }`.
    It targeted only my own server's port, but it was by port, not by a PID I had recorded, so it breaks the rule
    below. Nothing else of anyone's listened on 8399.
  - **Nothing else.** No taskkill, Stop-Process or kill by name, filter or command line, at any time; nothing at
    all between 15:30 and 15:40.
  - **What ran in that window:** two full `uv run pytest -q` runs (about 15:33:00–15:34:15 and 15:36:50–15:38:35),
    which run every thread's tests. In Engine's own files the only kill is `tests/e2e/live.py`
    `SutraServer.kill()`: `taskkill /F /T /PID <pid>` of the `sutra` subprocess that test started (scenario 8). It is
    skipped if that process has exited, and the Popen handle keeps its PID from being reused. Other threads' tests
    in the same runs start and kill processes too: Runtime's ProcessJob and kill-tree tests, VSM's e2e harness.
    Also two `git worktree` test runs under %TEMP% at about 15:24 (no kills).
  - **Rule adopted:** I kill only process trees I started, by the PID I recorded when I started them. Never by
    name, port, image filter or command-line match. A background server I start for a smoke test gets its PID
    written down at start (e.g. `$!` or `Start-Process -PassThru`) and is stopped by that PID.

- **Loop guards (from real s3 run 1: VSM's stuck escalation answered "continue" 580 times):**
  - **Harness (`tests/e2e/live.py`):** `Approver.max_same` (5) and `max_total` (60). A sixth approval of the same
    kind and title for one unit, or the 61st approval in a run, is not answered. The project is cancelled and the
    test fails at once with `ApprovalLoop`, showing the count, the latest detail and the last 12 events. Tests
    drive `Project.tick` against a stub server that re-asks after every answer.
  - **Engine (`ProjectOrchestrator._runaway`, in `append`):** more than `RUNAWAY_EVENTS` (50) events appended
    within `RUNAWAY_SECONDS` (10 s) with no `AgentCallStarted` in between logs a warning. It also raises a root
    `limit_exceeded` signal ("Sutra held a runaway loop": count, top event types, units; options continue/stop).
    A pending root signal holds every driver job at the gate, so the loop stops at once. "stop" fails the project.
    I chose a signal over a pause because it says why and offers stop. Only events this process appends are
    counted, never replayed history. Tests: a self-feeding driver is held after about 50 events and can be
    stopped; a loop with an agent call each round and events spread over time are not flagged.

- **Held units (core a941f96):**
  - **Projection:** `held: dict[unit_id, UnitHeld]`, set on `unit_held`, popped on any `unit_released`.
    `needs_attention()` = pending approvals + held units; `ProjectSummary.needs_approval` uses it, so a project
    with a held unit doesn't look idle.
  - **Routes:** `POST /api/projects/{id}/units/{uid}/note {note}` → `UnitReleased(by="note", note)` (the note is
    trimmed; 422 if empty or blank). `POST .../units/{uid}/stop` → `UnitReleased(by="stop")`. Both give 409
    unless the unit is held, and 404 for an unknown unit (`ProjectOrchestrator.release_unit`). The engine does
    nothing else on a release; VSM's drivers react.
  - **Harness:** a held unit fails the run at once with `UnitHeldFailure` and the unit's reason. The harness
    never stops a unit. The exception is a scenario that gives a note (`Approver.held_notes[unit]` or
    `held_note`): the harness sends it once per hold. A unit held more than `max_same` times for the same
    reason is an `ApprovalLoop`.
  - **DemoRunner:** no change. Its turns never get stuck, so it never causes a hold.
  - Tests: the API (409, 422, note, stop, needs_approval); the harness (fail fast, a note sent once, a repeated hold).

- **Flaky s4 [fake] (live harness):** the saved failure had reached Ready correctly. The cause is a race on
  the run report: the root's passing audit writes it, then VSM's ReportDriver rewrites the same file when the
  project becomes Ready (`write_text` truncates first). The scenario's check read the file between the Ready event
  and the rewrite's `run_report_written`, so it could see it half-written. `Project.wait_for` now keeps polling,
  when its predicate holds at Ready, until a `run_report_written` newer than the Ready event has arrived. That is an
  event, not a delay, bounded by the wait's own timeout. Test: `test_waiting_for_ready_also_waits_for_the_report_
  written_after_it`. Full suite 3 times: 701, 705, 705 passed (others were adding tests). VSM: writing the report
  atomically (temp file + replace) would also protect the `/report` route.
- **Turns behave like cost (real s3 run 2: "Root (no turns left)" with $3.18 unspent):**
  - **What happened:** a grant of 35 turns to the practice unit came from the root's 39-turn reserve and left
    the root 5 turns. Low-budget detection only ran on `budget_consumed`, and measured against the whole
    allocation (260 turns, mostly carved out for children). Then one integrate call took 13 turns.
  - **`ledger.low_budget(state, unit, threshold) -> Low | None`**, for cost, then turns:
    - it measures against the unit's own pool: spent + left + the reserve it granted to children;
    - low when under the threshold share (10%), when what is left is less than its biggest call so far, or,
      for turns, under `TURNS_FLOOR` (8, or a quarter of a small pool).
    The signal names the dimension: "K0 has 4 of its 50 turns left (8%)", "...; its biggest call took 30 turns".
    A grant draws 25% of the contract on every dimension, turns included, as for cost.
  - **Parents are checked after giving budget away** (`reserve_drawn`, `budget_allocated` from them), not only
    when they spend.
  - **Grants are capped at half of what is left of the parent's reserve** (`GRANT_RESERVE_SHARE`). The reserve
    also pays for the parent's integration, audits and rework.
  - Tests: low on turns with plenty of money, then a grant adds turns; a call bigger than what is left; the cap,
    and the parent asked at once when a grant leaves it low.
  - Open (see Questions): the root has no parent to grant from, so its low signal can only continue or stop.
- **Root grant on low turns or time (Q-E12, core 57bb4d1).**
  - When the root is low on turns or seconds but not on cost, its signal offers grant / continue / stop. The
    detail ends "Money is left: grant N more turns and M more minutes (cost stays as set)?".
  - A grant appends `BudgetToppedUp(root, amount, change_request_id=None, reason=ROOT_TOP_UP_REASON)`, where amount
    is 25% (`ROOT_TOP_UP_SHARE`) of the root's first allocation in turns and seconds, with cost 0.
    `repeat_context` counts these top-ups too, so a repeat ask within 30 min gets context and stop first.
  - A root that is low on money still offers only continue / stop.
- **Real-mode hardening of scenarios 5, 6 and 8** (VSM's review, before the orchestrator's real runs):
  - live.py gets `Project.unrecovered_failures()`: a failed call not followed by an ok call of the same
    (unit, role), plus `DriverFailed`. Interrupted calls are ignored.
  - **s5:**
    - asks at least once, all on the root for Bash or PowerShell; all resolved approved with scope run;
    - none denied, and no tool asked twice (a "run" grant is per tool name, so Bash then PowerShell is two asks);
    - fake mode still asks exactly once;
    - no unrecovered failure, instead of every call ok.
  - **s6:**
    - the approver says "deny" (continue at the root; a child really fails even if a real run splits);
    - the real brief keeps one unit, the top-up is $1.00 / 100 turns / 2400 s, and the cap is ≥ $2.50 unless
      `SUTRA_E2E_COST_CAP` is set;
    - the signal comes before the failure. This holds: MeteredRunner raises low_budget (reason "no cost budget
      left") and waits for the decision before `fail_out_of_budget`, even when one turn jumps from above the
      threshold to zero.
  - **s8:**
    - the kill lands 6 s into a leaf turn (`MID_TURN_S`), with a longer goal (a 40-line poem and 20 facts);
    - it fails clearly if the project ends first;
    - it refreshes right before the kill, and asserts that the restart closed a leaf call as "interrupted".
- **The live harness retries a failed driver once** (real s8 run 1 stalled on a `DriverFailed`):
  - `tick` posts `/units/{uid}/retry` with the failure's seq, as the UI's Retry does, up to
    `Approver.driver_retries` (1) per (unit, role);
  - a further failure of that driver, or one that isn't retryable, cancels the project and raises `DriverFailure`
    with the error and the last 12 events;
  - stub tests: retried once and recovered; failed again; not retryable.
- **Real s6 runs out of turns, not money** (real s6a fitted its $0.35 on haiku: $0.09, Ready):
  - The budget is $1, 15 turns and 1800 s. No call is cut off by the budget, so the leaf's first call (about
    20 turns) overshoots, and the next call (the root audit) is blocked with "no turns left". That doesn't
    depend on the model or its price.
  - Real mode asserts the reason ends with "(no turns left)". The top-up is $0.50, 150 turns and 2400 s; it
    pays back the overshoot first.
  - The low-turns signal at the root offers grant / continue / stop; the Approver's "deny" becomes "continue".
  - `Project.wait_status(FAILED)` fails at once if the project reaches Ready (stub test).
- **One agent call at a time per unit** (real s6b reached Ready on 25 of its 15 turns):
  - The leaf submitted through its tool mid-call, and the S3* audit call started at once. The leaf call's 13
    turns weren't charged yet, so the budget check let the audit through, and neither call saw the other.
  - I chose to serialise per unit: `ProjectOrchestrator.unit_call_slot` is held from the budget check until the
    call's charge is applied. So a unit's audit (and the rework routing that follows it) starts only after
    its in-flight call has ended, and every check sees what the earlier calls really used.
  - Any-time calls (follow-up answers, the failure analysis) don't take the slot. Parallel work across units
    is unchanged; only one unit's own roles wait for each other. No tool handler makes an agent call, so a
    call can't wait on a call of its own unit; a leaf waiting on a permission holds its unit's other roles.
  - The low-budget pool is now the unit's own share (allocated - delegated + reserve it granted), not
    left + spent: an overspent unit showed "0 of its 21 turns" for a 15-turn allocation.
  - Regression test from s6b's numbers: 8 turns used, the leaf submits mid-call and takes 13; the audit waits
    for it, the signal says "0 of its 15 turns", "continue", then Failed "Out of budget: Root (no turns left)".
- **S3* no longer pre-approves Bash/PowerShell** (from runtime.md): with `CHECK_RUNNERS` gone, an S3* `git push`
  or `curl -X POST` reaches the PermissionBridge like any other role's. The bridge still lets ordinary commands
  (tests, builds) through without asking. Tests: no role's spec pre-approves a shell tool; an S3* `uv run pytest`
  is allowed at once and an S3* `git push` asks and can be denied.
- **Q-E5 done: a follow-up's top-up is durable.** Core `FollowUpReceived.budget: BudgetBundle | None = None` (the
  orchestrator allowed this core edit); the projection keeps it on `FollowUpView.budget`, and approving the change
  request tops up by it (the Small preset only when none was sent). The in-memory `_top_ups` is gone. Restart test:
  follow-up with a top-up, restart before the approval, approve → that exact top-up. `fixtures/events/split.jsonl`
  gained `"budget": null` on its two `follow_up_received` lines so the core round-trip test still passes.
- **`Engine.request_permission` removed** (runtime.md): Runtime's PermissionBridge is the only asker. The scope test
  now asks through the bridge (once / unit / run).
- **Open any output file in its default app** (user feature; helper in Runtime's `deliverables.py`, by permission).
  See "Notes for other threads" for the route shapes. `open_with_default_app(path)`: Windows `os.startfile`, macOS
  `open`, Linux `xdg-open`, no shell, stdio to DEVNULL; a folder opens in the file manager. It refuses files whose
  default app would run them: an explicit suffix denylist (`RUNS_INSTEAD_OF_OPENING`), plus PATHEXT on Windows and
  the executable bit on macOS/Linux. Injected as `Services.open_file` (tests pass a list's append).

## Notes for other threads
- **VSM, which unit a driver job is for:** by default the event's `unit_id` (the root for project-level events).
  A driver may define `target_unit(event, state) -> unit_id | list[unit_id] | None` (state =
  `sutra.store.ProjectState`) to pick another unit, e.g. the parent for `split_proposed`, or every recipient of a
  routed `S2MessagePosted` (one job each); `None` skips the event. `LeafDriver` can now return `delivered_to`.
- **VSM, what the engine does so drivers don't:** applies approved splits/counters and the approved design (don't emit
  `UnitCreated`/`BudgetAllocated` for them), routes `ChangeRouted(new_child)` into a new unit, opens approvals for
  signals and the design, sets Running/Ready, runs the change-request queue, draws reserves for rework and grants.
  Drivers *may* emit `BudgetAllocated` from a parent to an existing child (e.g. budget for a routed change); it is
  guarded. Event timestamps are re-stamped by the engine.
- **Checks reset on Working.** When a unit moves back to Working (rework or a change request), the projection clears
  its checks, so a reworking unit shows no stale ticks. UI: please fold the same way (or tell me if you'd rather not).
- `UnitBudget.available` (core) excludes the reserve; `sutra.store.remaining(budget)` = allocated - delegated - spent.
- A second `BudgetAllocated` to the same unit adds to its allocation and its reserve.
- **UI, budget failure:** a root that runs out of money offers "continue / stop" (it has no parent to grant from).
  A root low on turns or time (money left) also offers "grant": `BudgetToppedUp` with `change_request_id=None`.
  Either way the project fails; "continue" gives the reason `Out of budget: …`. A child offers "grant / deny".
  The failure view's fixes can be sent as change requests while the project is Failed.

- **UI, opening output files** (all local-only, like the rest of the API; errors are `{"detail": "<plain reason>"}`):
  - `POST /api/projects/{pid}/files/open` with `{"path": str, "unit_id": str | null}` → `{"ok": true}`. Opens the file
    in its default app (a folder in the file manager).
  - `POST /api/projects/{pid}/files/reveal`, same body → `{"ok": true}`. Show in folder, for any file.
  - `path` is as the UI shows it: with `unit_id`, relative to that unit's folder (the leaf's `output/quiz.md` →
    `units/root/output/quiz.md`); without, relative to the workspace root (published `output/…`).
  - 409: outside the workspace, under `.sutra`, or (open only) a file that would run: "this file would run, not
    open; use Show in folder or Run". 404: missing file or unknown unit. 422: empty path. 501: no opener configured.
  - `POST /api/projects/{pid}/deliverables/{index}/open`: hosted items still return `{"url": "http://127.0.0.1:…"}`;
    any other item now opens in the default app and returns `{"url": null, "opened": true}` (409/404 as above).
    `{"url": null, "opened": false}` only when no opener is configured.
- **UI, the role panel and live steps (docs/vsm-view.md, step 2).** All JSON, errors `{"detail": "<reason>"}`:
  - `GET /api/projects/{pid}/units/{uid}/calls?role=leaf|s2|s3|s3*|s4|s5` (role optional) → `{"calls": [CallRecord]}`,
    oldest first. CallRecord: `call_id, unit_id, role, purpose, model, session_id, started_at, finished_at|null,
    duration_ms|null, turns|null, cost_usd|null, ok|null` (null while running)`, error, started_seq,
    finished_seq|null, events_to_seq`. The call's **Events** are this unit's events with
    `started_seq <= seq <= events_to_seq`: what its tools appended while it ran, and what its driver submitted
    after it, up to the unit's next call. Calls on a unit run one at a time (any-time calls aside), so that range
    is the call's own. 404 unknown unit, 422 bad role.
  - `GET /api/projects/{pid}/calls/{call_id}/steps` → `{"steps": [AgentStep]}` (core `AgentStep`, Runtime's store).
    Within a call, order by `index`, not `ts` (two steps can share a ts). 404 unknown call.
  - `GET /api/projects/{pid}/steps?since_ts=&until_ts=&unit_id=&limit=` → `{"steps": [AgentStep], "truncated": bool}`,
    `since_ts <= ts < until_ts` (ISO 8601, either end open), oldest first, `limit` default 5000 (max 20000).
    The scrubber's backlog.
  - `GET /api/projects/{pid}/calls/{call_id}/transcript` → `{"call_id", "session_id", "scope": "call", "found": bool,
    "items": [FeedItem]}`. Items are Runtime's normalised feed (`role` user|assistant|system, `kind` text|tool, `text`,
    `ts`; tools also `tool`, `ok`, `detail`), limited to this call's part of the session: the transcript lines
    stamped between its AgentCallStarted and AgentCallFinished (open-ended while it runs). `found: false` when
    the CLI's transcript isn't there (`sutra --fake`, or another machine).
  - `GET /api/projects/{pid}/calls/{call_id}/prompt` → `{"call_id", "unit_id", "role", "system_prompt",
    "system_prompt_hash", "message", "json_schema"|null, "resume", "session_id"}`: exactly what this call was sent
    (**Instructions** = system_prompt, **Message** = message). Recorded per call from now on; calls made before
    this change get 404 with a reason.
  - **Deprecated:** `GET /units/{uid}/transcript` now returns `items` (normalised, each with `session_role`; the
    unit's own role sessions only, not one-off ones) next to the old raw `lines`, plus a `deprecated` note. Move to
    the per-call route; I'll drop `lines` once UI says it has.
  - **Stream:** `/api/stream` sends `{"kind": "agent_step", "agent_step": AgentStep}` frames live (never events, no
    seq). On (re)connect, after `backlog_done`, it first sends the steps so far of the calls running now; older
    steps come from the `/steps` range route (not the websocket backlog). Each (call_id, index) is sent once per
    connection.
  - `sutra --fake`: the demo runner emits three made-up steps per call (a "Demo: working on …" line, a tool, its
    result), so live step lines can be built without the real CLI.
- **Intake redesign (docs/intake-redesign.md), for UI.** Shapes are in `sutra/core/api.py` and `documents.py`:
  - `POST /intake/answers` takes `{answers: [str], notes: str}`. `""` or a missing answer means "use the default".
    The engine records the question's `default` (or "(no preference; use your judgement)"), so `intake_answered`
    always holds text. `notes` is "Anything else?" (`intake_answered.notes`).
  - `GET /api/projects/{id}/design` returns `DesignView`, or 404 before a design exists:
    - `approval_id` (the pending design approval, or null);
    - `design` (the `design_proposed` event, with `warnings`);
    - `structure`, the proposal in the editable shape `{split, units: [{title, goal}]}` (the editor's start);
    - `budget`, the project's current total;
    - `warnings: [{warning: {code, text, fixes}, actions: [{fix: {kind, label, budget?, units?}, request}]}]`.

    `request` is a ready `DesignDecisionRequest`; POST it to `/design` as it is to apply the fix:
    - `raise_budget` approves with the new total;
    - `use_units` is a redesign with the note "Divide the work into N units.";
    - `sutra_decides` is a redesign with `sutra_decides: true`, where S3 is not bound by the user's structure.
  - `POST /design` takes `{approved, edit_notes?, structure?, budget?, sutra_decides?}`:
    - With `approved` and a `structure`:
      - `split: false` means the root does the work itself; work starts at once.
      - An unchanged structure applies as designed.
      - A changed split sets `design_decided.structure`. Status turns Running. Root S3 writes the contracts and
        appends `structure_written {structure: SplitProposal, contract?}`, then the engine signs the root contract
        and creates the units. Show "writing contracts" in between; there is no second approval.
      - A split with fewer than 2 units, or with blank or repeated titles, returns 409.
    - `budget` is the new project total. The engine appends `budget_topped_up` (reason "raised at the design
      approval") before `design_decided`, and on a split design root S3 rewrites the contracts for the new budget.
  - The design approval's `detail` ends with "(N warnings)" when there are any.
- **Attachments (docs/attachments.md):**
  - Upload: `POST /api/uploads`, multipart `file`, optional form field `annotates=<upload_id>`, returns `UploadInfo`.
  - Sending: `attachments: [upload_id]` (at most 10) on project create, intake answers, design, follow-ups and
    approvals.
  - The event: `attachments_added {message_ref, files: [AttachedFile]}` goes just before the message's own event.
    `message_ref` is `goal`, `intake`, `follow-up:<id>` or `approval:<id>`.
  - Where the files go: `<ws>/inputs/<YYYY-MM-DD-HHMMSS>/`. Units may read them, and the sandbox refuses writes
    there.
  - Serving: `GET /files/raw?path=` (read-only, `CSP: sandbox`). `/files/open` takes `unit_id: null` for `inputs/`
    paths.
  - Office conversion: python-docx, openpyxl and python-pptx (added to pyproject).

## In progress
- Nothing. Phase 2 Engine items done (real runs of scenarios 6 and 8 are for the orchestrator).

## Blocked on
- Nothing.

## Questions for the orchestrator

### Q-E1 (resolved in 0e7898c: `sutra.core.views`): the read model handed to role drivers
Proposal: add to `sutra/core/protocols.py` (or a new `sutra/core/views.py`):

```python
class InterfaceView(Model):
    spec: InterfaceSpec
    published: bool = False
    path: str | None = None          # where it was published
    problems: list[str] = []

class UnitView(Model):
    """The engine's read model for one unit, built from the event log. Engine-side: it includes
    sibling and author ids that drivers must NOT put into a unit's prompt (ADR 0002)."""
    project: Project
    unit: Unit
    contract: Contract | None
    policy: Policy                    # this unit's child identity (or root policy)
    policy_chain: list[Policy]        # organisation, goal brief, then each ancestor's child identity, then own
    identity: IdentityStatement | None    # root only (intake)
    analysis: S4Analysis | None       # latest S4 analysis recorded on this unit
    budget: UnitBudget
    budget_total: BudgetBundle        # allocated, for fractions
    board: list[BoardDecision]        # decisions in force on the parent's board (what this unit must respect)
    own_board: list[BoardDecision]    # decisions on this unit's own board (its S2's, if viable)
    children: list[Unit]              # direct children (empty for a leaf unit)
    child_contracts: dict[str, Contract]
    provides: list[InterfaceView]     # interfaces this unit must publish
    consumes: list[InterfaceView]     # interfaces delivered to it (provider id kept for S2 only)
    open_conflicts: list[Conflict]    # conflicts on this unit's own S2
    pending_split: SplitProposal | None
    audit_failures_in_row: int        # for S4 wake-up after 2 and the signal at N
    rework_reason: str | None         # latest ReworkRouted reason, if the unit is reworking
    depth_cap: int
    recent_events: list[Event]        # last 50 events for this unit, oldest first
```

The engine builds a fresh `UnitView` from its projection for each `handle` call, so drivers stay pure
functions of (event, view). Happy to adjust field names to whatever VSM prefers.

### Q-E2 (resolved: Runtime's in-process `ToolRelay`; engine passes `engine.hub`): how do MCP tool calls reach the engine's event log?
Runtime's `SutraToolHandlers` append through an injected `EventStore`, and the MCP server runs as one process per
CLI session. If that process opens the SQLite file directly, seq stays correct (I made appends cross-process safe),
but the engine process gets no live notification, and the orchestrator is event-driven. Permission prompts in
particular must reach the engine while the CLI is waiting.
**Proposal:** the engine exposes an internal, localhost-only `POST /api/internal/events` (and a long-poll
`GET /api/internal/approvals/{id}` for the permission bridge to wait on), authenticated by a per-run token passed in
the MCP server's args. Runtime's MCP server process gets an `HttpEventStore` client implementing `EventStore`.
Alternative if you prefer: the MCP server runs in-process in the engine (HTTP/SSE transport instead of stdio).

### Q-E3 (resolved in 0e7898c): events for editing and withdrawing a queued change request
`sutra/core/api.py` has `PATCH` and `DELETE /api/projects/{id}/change-requests/{cid}` (queued only), but the event
catalog has no event for either. Proposal: `ChangeRequestEdited(change_request_id, text)` and
`ChangeRequestWithdrawn(change_request_id)`. Until then I'll return 501 from those two routes.

### Q-E5 (done: `FollowUpReceived.budget`, see Done): a change request's budget top-up is not in the event log
`FollowUpRequest.budget` (the top-up, Q59) arrives with the follow-up, but `FollowUpReceived` has no field for it,
so the engine keeps it in memory until the change request is approved; after a restart it falls back to the Small
preset. Proposal: add `budget: BudgetBundle | None = None` to `FollowUpReceived`.

### Q-E6: streaming a deliverable's Run output
`POST /deliverables/{index}/run` returns a `run_id`, but the contract has no way to get the output (no route, no event,
no stream message). Proposal: a `GET /api/runs/{run_id}` WebSocket (or SSE) streaming `{line}` frames and a final
`{exit_code}`. Runtime's `RunHandle.lines()` already provides the lines.

### Q-E7 (resolved: VSM's `default_drivers()` exists and is used by the CLI and the gate test): VSM's driver list
`sutra.cli` loads `sutra.vsm.drivers.default_drivers()` (falls back to none, with a warning). Please ask VSM to expose
that function. Drivers may define `target_unit(event, state)` (see Notes).

### Q-E8 (resolved: a bare `--fake` now uses the DemoRunner): the default `sutra --fake` script is out of date
`fixtures/fake_cli/scripts/small.json` (yours) no longer matches the drivers. Its S4 step expects the purpose
"activities and complexity drivers", but the driver now sends "activities", so a bare `sutra --fake` stops at
intake with `NoScriptedStep`. Please update it, or make VSM's gate script the default (for example, copy
`tests/orchestrator/test_gate_e2e.py`'s `FULL` script there as JSON). The `--fake` default name is easy to change.

### Q-E12 (decided, core 57bb4d1; wired, see Done): a root that is low on turns (or time) while money remains
The root has no parent's reserve to draw from, so its low_budget signal offers only continue/stop, and the
project fails at 0 turns even with most of its money unspent. Turns and seconds are proxies; cost is what the user
set. Proposal: when the root is low on turns or seconds but not on cost, offer "grant", which adds 25% of the
root's original turns (and seconds) without touching cost. It needs an event for a top-up that isn't a change
request: `BudgetToppedUp.change_request_id` is required today. Core is yours: either make `change_request_id`
optional or add `BudgetExtended(unit_id, amount, reason)`, and I'll wire the grant.

### Q-E11 (decided: keep 25%, give the human context and put stop first): repeated low-budget asks after small grants
In the real s2-webapp run, the frontend was granted 25% of its contract budget 3 times in about 90 s, and
was asked a fourth time. Each grant was spent within a minute (the unit was in rework). Options: grant a larger
share when the unit was already granted once (e.g. 50%); or, for the second and later asks within one turn,
show the human the unit's spend rate and its rework count, so they can stop instead. I haven't changed it:
the grant size is a policy decision.

### Q-E10: carry the judged proposal in `SplitDecided`
VSM normalises a split proposal before judging it, but `SplitDecided` doesn't carry it, so the engine applies the
raw `SplitProposed` proposal and has to make it well-formed again itself (it does now). Cleaner: add
`SplitDecided.proposal: SplitProposal | None` (the normalised proposal that was approved). The engine would apply
it when present, and there would be one source of truth.

### Q-E9: an `e2e` marker
I can't edit `pyproject.toml` or the shared `tests/e2e/conftest.py`, so the live tests use `[fake]` and `[real]`
params with a `skipif` on `SUTRA_REAL_CLI` instead of a registered marker. If you want `-m e2e`, register it in
`pyproject.toml`, and I'll add `pytestmark = pytest.mark.e2e` to my files.

### Note: the "logged in" check is a heuristic
No free, verified CLI status command, so `health.py` checks `~/.claude/.credentials.json`, `~/.claude.json` or
`ANTHROPIC_API_KEY`/`CLAUDE_CODE_OAUTH_TOKEN`. An auth error on a real call is still classified by the runner.
Worth adding a verified check to `docs/cli-facts.md` if one exists.

## Observer (docs/observer.md)

- `sutra/observer/`: `steps.py` (pure step/lane/link builder), `store.py` (`.sutra/observer.db`), `runner.py`
  (`ClaudeObserverRunner`, outside MeteredRunner and the ledger), `tools.py` + `mcp_server.py` (read-only
  `sutra-observer`), `service.py` (`Observer`: caption job on `AgentCallFinished` from the hub's live feed, one per
  project, coalescing; backfill on the first `/flow`; meter and cap; ask). VSM owns `documents.py` and `agents.py`.
- Routes: `GET /observer/flow?level=`, `GET /observer/calls/{call_id}/summary` (`{pending: true}` until captioned),
  `GET /observer/threads?place=run|call:<id>` → `{messages}`, `POST /observer/threads {place, question,
  selected_step_id?}` → the answer message (409 capped, 503 no observer runner, e.g. `--fake`),
  `POST /observer/cap {add_usd}` → meter.
- WS `/api/stream`: raw frames `{"type": "observer", "kind": "captions"|"cards"|"summary"|"meter", "project_id", ...}`:
  captions `{captions: [{step_id, importance, caption}], captioned_through_seq}`, cards `{cards: [{lane_key, line}]}`,
  summary `{call_id, summary}`, meter `{meter}`.
- Thread messages: `{role: "user"|"assistant", text_md, evidence, as_of_seq, cost_usd, ts}`.
