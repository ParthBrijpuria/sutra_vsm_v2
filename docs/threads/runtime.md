# Runtime thread log

Owns `sutra/runner/`, `sutra/mcp/`, `sutra/workspace/`, `fixtures/fake_cli/scripts/`, `tests/runner|mcp|workspace/`.

## Done
- **Phase 2, Runtime part (2026-12-16).**
  - **Retries:** Engine's `MeteredRunner` already retries per `Settings.call_retries` (2 s / 8 s backoff; auth and budget errors not retried; rate limits pause the queue). So **the runner does not retry**, which would double up the attempts. Instead, `run_turn` is made safe to retry:
    - A first turn whose session already exists (`is already in use`, because an earlier attempt created it) resumes it.
    - A resume the CLI can't find (`No conversation found`) starts the session again.
    - Both are recorded under `recoveries` in `session.json`. Error texts verified on the real CLI.
  - **Timeouts:** `ClaudeCodeRunner(call_timeout_seconds=4 h by default)`. On expiry the whole process tree is killed (tested on a grandchild) and the turn returns `crash` "timed out…". Cancel already killed the tree.
  - **Large outputs:** a 5–6 MB result parses, both in the parser and through the subprocess.
  - **Error classes:**
    - The real not-logged-in shape (`api_error: "no_credential"`) is `auth`.
    - 529 or "overloaded" is `rate_limit` with a 30 s pause; 429 or rate/usage-limit text is `rate_limit` with 60 s or the parsed reset time.
    - **Every failed call's raw output is saved** to `.sutra/sessions/<sid>/errors/NNNN.json`, so the first real rate-limit error will be captured for `docs/cli-facts.md`.
  - **Resume cwd (finding, added to cli-facts):** in 2.1.346 a resume from another cwd works, and the transcript stays under the creating cwd. The runner still uses `spec.cwd`; transcript lookup falls back to a search by id.
  - **Transcripts:** each session keeps `.sutra/sessions/<sid>/session.json` up to date. It holds the session id, project, unit, role, model and cwd, plus **`transcript_path`**, `transcript_exists`, `turns_run`, `last_ok` and `recoveries`. `ClaudeCodeRunner.transcript_path(spec)` and `sutra.runner.claude.find_transcript(session_id, cwd)` return the JSONL path; Engine's transcript route can use them. Verified on the real CLI.
  - **Cost:** the strict MCP config, `--setting-sources project` and `--disable-slash-commands` were already on every call. New: when a role has no built-in tools (S2), the runner uses `--system-prompt-file` and so replaces Claude Code's default coding prompt instead of appending to it.
  - **`FakeRunner` permission prompts:** a scripted `{"tool": "permission_prompt", "input": {tool_name, input, tool_use_id}}` goes through the real `PermissionBridge`, as the CLI's prompt does. It waits for the user, can be cancelled, and a deny lands in `permission_denials`. The bridge is built automatically from `tool_handlers.store`.
  - **Scenario 5** (`tests/e2e/test_scenario_5_permission.py`) runs on Engine's live harness (`tests/e2e/live.py`): a `sutra` server subprocess followed over the API, with `Approver(permission_scope="run")`.
    - `[fake]` (passes): `sutra --fake`, so tool calls and permission prompts go through the server's own `SutraToolHandlers` and `PermissionBridge`. The leaf's first turn POSTs the report, which asks once; the Approver answers "run". The root audit fails, the leaf's `rework` turn POSTs again, and it is **not asked**.
    - `[real]` (`SUTRA_REAL_CLI=1`, **not run by me**): an HTTP inbox the test runs on 127.0.0.1, and a goal that POSTs twice with `curl -X POST` / `Invoke-RestMethod -Method Post`. Budget $1.5, under live.py's cost cap. The test also asserts the inbox got at least two posts.
    - Both modes check: Ready, exactly one permission request, resolved with scope run, and every call ok.
  - `small.json`'s S3 step now returns VSM's `FirstStructure` (`root_goal`, `root_acceptance`, `split: false`).
  - Real-CLI smoke tests: 6/6 pass, now including a check that the transcript is recorded.
- **Orchestrator items (2026-12-16):**
  - `test_real_mcp_server_process` is hardened.
    - It waits until the relay (on an OS-chosen free port) accepts connections, then starts the server with an explicit cwd and `PYTHONPATH`.
    - Startup (the MCP handshake) has a 60 s limit and the whole test a 120 s limit.
    - It retries once, and only when startup failed; a wrong answer after startup fails at once.
    - `stdio_client` kills the server's process tree on exit, including after a timeout.
    - The full `uv run pytest -q` ran 3×. The relay test passed every time. Run 1 had 2 VSM prompt-test failures that didn't recur.
  - **`publish_interface` now calls VSM's `sutra.vsm.interfaces.check_interface`** through `sutra/mcp/interfaces.py`.
    - That adapter loads the project's events and its workspace (from `project_created`) and runs the check off the event loop.
    - It is the default validator of `SutraToolHandlers`, so fake and real runs behave the same.
    - VSM is imported lazily. If it can't be imported, the publish is rejected ("interface check unavailable"), never silently accepted.
    - The injected validator's signature is now `(ToolContext, interface_id, path)`.
    - Tested against `split.jsonl`: a valid publish passes, a missing file and a wrong provider fail with VSM's messages. **Note:** VSM's `interfaces.py` was uncommitted when I tested; the test skips if it's absent.
- **Run button per 54aab3c (2026-12-16).** `DeliverableRunner(store, on_output=callback)`:
  - `start(workspace, item, user_initiated=True, project_id=…, index=…, kind="run"|"serve")` writes `deliverable_run_started {run_id, index, command}` (the run or serve command; setup steps show up in the output as `$ …` lines) and returns a `RunHandle`.
  - Each stdout or stderr line goes to `on_output(RunOutput(run_id, stream, text))`. The text keeps its `\n`. **The callback may be sync or async**, and its exceptions are swallowed so a broken listener can't stop a run. Output chunks are never events.
  - The full log goes to `.sutra/runs/<run_id>.log`. `DeliverableRunner.read_log(workspace, run_id)` serves the `GET …/log` route.
  - At the end it writes `deliverable_run_finished {run_id, exit_code, log_path}`. `exit_code` is `None` when the user stopped the run.
  - `stop(run_id)` kills the process tree and waits for the finished event (tested: a grandchild process dies).
- **Milestone 3 (2026-12-16): workspace manager + git snapshots + deliverables.**
  - `sutra/workspace/manager.py`, `GitWorkspaceManager(workspace, project_id)` implements `WorkspaceManager`.
    - `unit_path(id, ancestry)` gives `units/root/...`, matching the fixtures. `ensure_layout()` creates `.sutra/`, `units/root/` and `output/`.
    - **Snapshots use git plumbing with Sutra's own index file (`.sutra/git-index`) on the branch `refs/heads/sutra/<project id>`.** In a repo the user already has (even when the workspace is a subfolder of it), their HEAD, index, branches and files are never touched; tests check this. Without a repo, one is created with the Sutra branch checked out.
    - Snapshots leave out `.sutra/`, `node_modules`, `.venv`, `__pycache__`, `dist` and `build`. An unchanged tree returns the previous commit.
    - `diff()` gives paths relative to the workspace.
    - `rollback()` takes a safety snapshot first (so a rollback can be undone), deletes files added since the target, restores everything else, and never touches `.sutra/`.
    - It writes no events. The engine records `workspace_snapshotted` / `workspace_rolled_back` with the commit it gets back.
  - **File ownership, for S2:**
    - `owner_of(path, unit_paths, interface_providers)`: `<folder>/_interfaces/<id>/…` belongs to that interface's **provider** (ADR 0002 layout). Any other path belongs to the deepest unit folder that holds it, and `output/` has no owner.
    - `interface_path(parent_folder, id, file)` builds the interface path, and `load_unit_paths(events)` / `load_interface_providers(events)` build the maps.
    - The sandbox lets any unit write and read anywhere in the workspace except `.sutra/`. So providers can publish to `_interfaces/` and consumers can read it (tested). Ownership is information for S2, not enforced by the hook.
  - `sutra/workspace/deliverables.py`:
    - `read_manifest()` validates `output/deliverable.json`, giving clear `ManifestError`s. Entry points must stay inside the workspace.
    - `DeliverableHosting.host()` serves static and web deliverables that have an HTML entry point on a `127.0.0.1` link and runs nothing the agents wrote. A `serve_command` only runs through the Run button.
    - `show_in_folder()` uses `explorer /select,` / `open -R` / `xdg-open`.
    - `DeliverableRunner.start(..., user_initiated=True, kind="run"|"serve")` runs the setup steps, then the command, in the workspace. It streams merged output lines through `handle.lines()` and stops at the first failing step. `cancel()` kills the process tree. **It raises `PermissionError` unless `user_initiated=True`** (Q65), and only the Run-button API route should pass that.
  - `sutra/runner/procs.py`: process-group start and tree kill, shared by the runner and the Run button.
- **Orchestrator follow-ups (2026-12-16):**
  - `propose_split` passes the new `interfaces` field through.
  - The MCP server's signature builder no longer breaks on fields that have both a `default_factory` and a description. That crash ("Connection closed") was the cause of the `test_real_mcp_server_process` failures. The test now shows the server's stderr if it fails, and a new in-process test builds the server for every role, so contract drift fails deterministically. The whole repo suite passes twice in a row.
  - `small.json` now has the S3 "first structure" step (c4). Its structured output is `{"contract": Contract, "structure": SplitProposal | null}`, mirroring `design_proposed`. **VSM:** if your S3 schema differs, tell me and I'll match it.
  - `FakeRunner` matches `purpose` exactly against `AgentTurn.purpose` when it is set, and falls back to a prompt substring when it is empty.
  - Delegated to agy: nothing. The milestone 3 work was logic (git semantics, process control, hosting), and the small explicit-case tests weren't worth a handoff.
- **Milestone 2 (2026-12-16): `ClaudeCodeRunner`, MCP server, permission bridge, sandbox hook.** Verified against the real CLI (6 smoke tests, Haiku, about $0.01 for the whole file).
  - **How it fits together.** The engine constructs `ClaudeCodeRunner(store)` and nothing else. The runner starts a loopback `ToolRelay` (`sutra/mcp/relay.py`) inside the engine process. The CLI-spawned helpers (the MCP server `python -m sutra.mcp.server` and the hook `python -m sutra.workspace.hook`) forward over 127.0.0.1 to that relay, so **every event is written by the engine's own `EventStore`** (one writer, live subscriptions work). Each session gets a random token registered to its (project, unit, role); calls are attributed by token, never by what the model says.
  - `sutra/runner/claude.py`, `ClaudeCodeRunner`:
    - Every call passes `--strict-mcp-config --mcp-config <session>/mcp.json --setting-sources project --disable-slash-commands`, plus `--settings <session>/settings.json` (the hook) when `spec.sandbox_root` is set.
    - It also passes `--allowedTools` (the spec's list plus `mcp__sutra__<t>` for each `sutra_tools` entry), `--disallowedTools` (the spec's list), `--permission-prompt-tool mcp__sutra__permission_prompt`, `--json-schema`, `--max-budget-usd` and `--effort`.
    - `--session-id` starts a session and `--resume` continues it, always run from `spec.cwd`.
    - **The prompt goes in on stdin and the system prompt from a file** (`--append-system-prompt-file`). The npm `claude.CMD` shim is bypassed: the runner calls `bin/claude.exe` directly. So no prompt text passes through `cmd.exe`, which avoids its 8191-character limit and its `& | % "` escaping. Verified on the real CLI, including non-ASCII text.
    - Session files live in `<sandbox_root>/.sutra/sessions/<session id>/`, or in `state_dir` if one is given. Agents can't touch `.sutra/`: the hook blocks it.
    - `cancel()` kills the whole process tree (`taskkill /T /F`; the process group on POSIX) and the turn returns `error="cancelled"`. A test checks that a grandchild process dies.
    - `discover_connectors()` reads the stream-json init line and then kills the process, so it costs nothing. It is verified on the real CLI.
    - `connector_disallow_list(discovered, allowlist)` gives the `--disallowedTools` entries for F1.
    - `MCP_TOOL_TIMEOUT` is set to 7 days, so a permission prompt waiting on the user doesn't time out. **This is unverified:** I haven't seen what the default timeout is.
  - `sutra/mcp/server.py`: a stdio MCPServer exposing the role's tools (input schemas generated from `sutra.core.tools`) plus `permission_prompt`. It forwards each call to the relay; Sutra's errors come back to the model as MCP tool errors.
  - `sutra/mcp/permissions.py`, `PermissionBridge`:
    - Reads, in-workspace edits and ordinary shell commands are free.
    - These always ask: outbound or irreversible shell commands (`git push`, `curl -X POST`, `npm publish`, `ssh`/`scp`, `Invoke-RestMethod -Method Post` and so on, best effort), connector tools whose action isn't a read verb (`send_message`, `trash_thread`…), and unknown tools.
    - Asking writes `approval_requested` (kind permission, with `tool_name`, `tool_input` and `options` once/unit/run/deny), then **waits for `approval_resolved`**. Only that CLI process waits, so only that unit pauses.
    - Unit and run grants are rebuilt from the event log on every request, so they survive a restart. A grant covers one tool name.
  - `sutra/workspace/sandbox.py` + `hook.py`, the PreToolUse sandbox:
    - File tools: the path must resolve inside the workspace and not inside `.sutra/`.
    - Bash/PowerShell: a best-effort check for absolute paths outside the workspace, `..` that climbs out, `~`/`$HOME`/`%USERPROFILE%`, UNC paths and `.sutra`.
    - A block exits with code 2 and writes `policy_violation_blocked` through the relay. If the relay is unreachable, it writes `violations.log` instead.
  - **Real-CLI finding (for `docs/cli-facts.md`):** the permission tool's reply must be **JSON text content only**. With the MCP SDK's `structured_output=True` (structured content + text), the CLI says "Permission prompt tool returned an invalid result". The same thing happened in the spike with a `-> str` return, which the SDK wraps as structured `{"result": ...}`. Fixed with `structured_output=False`, and the real CLI now passes allow and deny.
- **Milestone 1 (2026-12-16).** **`FakeRunner` is usable now** (orchestrator: please tell Engine and VSM).
  - Use it like this:
    ```python
    from sutra.runner import FakeRunner, InMemoryEventStore
    from sutra.mcp import SutraToolHandlers
    runner = FakeRunner("small", tool_handlers=SutraToolHandlers(store))  # name under fixtures/fake_cli/scripts/, a path, or a list of steps
    result = await runner.run_turn(spec, AgentTurn(prompt=..., json_schema=...), resume=False)
    runner.assert_exhausted()  # every non-repeating step was used
    ```
  - Matching: `role`, `unit_id`, `project_id`, `resume`, `purpose`, `prompt_contains`, `has_schema`. Step keys: `match`, `result`, `tool_calls`, `repeat`, `delay_ms`, `note`. Typos in a script fail at load time.
  - It behaves like the real CLI about sessions: `resume=True` on an unknown session, or `resume=False` on a used one, returns an error result (`check_sessions=False` turns this off).
  - `cancel(project_id, unit_id=None)` makes the matching in-flight turns return `ok=False, error_kind=crash, error="cancelled"`. `ClaudeCodeRunner` will do the same.
  - Unmatched turn → `NoScriptedStep` naming the role, unit, resume flag and prompt.
  - `sutra/runner/memory_store.py`: an `InMemoryEventStore` **test double** (the real store is Engine's).
- `sutra/runner/parse.py`: output parser + `classify_error` (the single rate-limit classifier) + `parse_init_line`. Tested on every file in `fixtures/fake_cli/recorded/`, plus synthetic rate-limit, auth, budget and crash cases, a stdin-warning prefix and stream-json.
- `sutra/mcp/handlers.py`: `SutraToolHandlers.call(ToolContext, tool, args)`. Checks the tool against `ROLE_TOOLS`, validates the input against `TOOL_INPUTS`, and writes events through the injected `EventStore`. Attribution comes from the session context only (for example `BoardDecision.posted_by` is overwritten with the caller's unit). A `ToolError` message goes back to the model.
  - `read_contract` → `{contract, policy}` from that unit's latest `contract_signed` and `unit_created`
  - `report_progress` → `progress_reported`
  - `propose_split` → `split_proposed` (`mid_work` true if the unit already reported progress)
  - `submit_deliverable` → `deliverable_submitted`
  - `publish_interface` → `interface_published` (validity comes from an optional injected validator, which VSM's S2 code can provide; without one, it is valid)
  - `post_to_s2` → `s2_message_posted`, plus `board_decision_posted` on the parent's board when it carries a decision
  - `raise_conflict` → `conflict_raised` (`detected_by="agent"`)
  - `resolve_conflict` → `conflict_resolved`
  - `raise_signal` → `algedonic_signal_raised`
  - `request_approval` → `approval_requested` (kind escalation), **non-blocking** (see question 2)
- `fixtures/fake_cli/scripts/small.json`: replays the 6 agent calls of `fixtures/events/small.jsonl`. A test checks that the costs and turns match its `agent_call_finished` events, that the structured outputs validate against the documents, and that the tool-made events (`progress_reported`, `deliverable_submitted`) are the same.

- **Sandbox false positives from the real s2-webapp run (orchestrator request 2026-12-16):** the policy is now in `docs/sandbox.md`.
  - **Read or run anywhere**, except `.sutra/` and credential stores (`~/.ssh`, `~/.claude`, `~/.aws`, gh, ...).
  - **Write only** in the unit's folder and the `_interfaces/<id>/` folders it provides. The runner computes these from `interface_registered` each turn and puts them in `hook.json` as `write_roots`.
  - Shell commands are parsed with quotes respected. Assignments and `cd`/`pushd` are followed, subshells restore the cwd, and heredocs and here-strings are skipped. Only write positions (redirects, `rm`/`mkdir`/`cp` destination/`sed -i`/`Out-File`/`-Destination`/...) must be inside the write roots.
  - Fixed: `C:\Program Files` split on a space; interpreters and home reads; `/server[.]py/` taken for a path; `../_interfaces/...` reads. Writes to the CLI scratchpad stay blocked, and the block message points to `scratch/` inside the unit's folder.
  - Tests: `tests/workspace/test_sandbox.py`, a table with allowed or blocked and read or write, including every real case from the run's transcripts. `tests/runner/test_claude.py` checks the write roots in `hook.json`.

- **Violation detail for Engine (690cffa):** `policy_violation_blocked.detail` is now ``<tool>: <reason> — `<command or path>` ``, so `signals.dangerous()` can see an `rm -rf` or a `curl`.
  - Secrets are redacted first (`sutra.workspace.hook.redact`): header values (`Authorization:`, `Cookie:`, `X-...-Key/Token`), `Bearer`/`Basic` credentials, `password=`/`token:`/`API_KEY=`, `--password x`, `curl -u user:pw`, `scheme://user:pw@`, and known token shapes (`sk-ant-`, `ghp_`, `github_pat_`, `xox?-`, `AKIA`, JWTs, ...).
  - The subject is then put on one line, cut to about 200 characters with "…", and backticks become `'`. Tests are in `tests/workspace/test_sandbox.py`, including a check that Engine's `dangerous()` classifies the new detail as destructive.

- **Process containment (orchestrator request 2026-12-16, real s2 rerun leaked two `server.py`):**
  - Every CLI call (`run_turn`, and `discover_connectors` too) is put in a `ProcessJob`: a Job Object with `KILL_ON_JOB_CLOSE` on Windows, the process group on POSIX. The job is closed when the call ends, is cancelled or times out, and on `aclose`; if Sutra dies, Windows closes it.
  - Test: a turn that starts a background `python -m http.server` and an orphaned grandchild (which `taskkill /T` can't find) leaves no process behind. I checked that the test fails with the job disabled. A second test checks that closing a job leaves an unrelated process alone.
  - Deliverable runs are unchanged (`DeliverableRunner`).
  - The sandbox now also blocks process kills by name, port or pattern (see docs/sandbox.md "Processes"), with table-driven tests built from the run's real commands.
- **Answer: what killed the real s2 run and the `sutra --fake` demo server at about 15:35 UTC?**
  - **Not my code or my commands.** Runtime kills only trees it started, by PID: `kill_process_tree` runs `taskkill /PID <its own child> /T /F` and the job is closed. No test or command of mine uses `/IM`, `-Name`, a port or a pattern. Today I ran pytest on my suites, one `claude -p` cost probe in my scratchpad, and read-only `Get-CimInstance` listings. I also checked that a probe I ran left nothing behind. I killed nothing.
  - **The likely culprit is the units themselves.** The saved transcripts of the earlier s2 run (15:07–15:10 UTC) show leaf and S3* sessions running broad kills: `Get-NetTCPConnection -LocalPort 8000 ... | Stop-Process -Id $_.OwningProcess`, `pkill -f "python server.py"`, and `Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { CreationDate in a window and CommandLine -match 'server\.py$' } | Stop-Process`. The 15:35 rerun has no saved artifacts, so I can't prove it, but a unit stopping "whatever is on port N" or "python.exe processes matching X" would take down the demo server or the run's own `sutra` process if they matched. The sandbox now blocks all of these.

- **`raise_signal` declines repeats (VSM 187a635):** before appending, the handler calls `sutra.vsm.signals.redundant_signal(events, unit, trigger, now)`, imported only when needed. If it gives a reason, the tool returns `{"ok": false, "declined": reason}` and appends nothing.
  - `now` is the handler's injected clock, which is `utc_now` in production.
  - If VSM can't be imported, the signal is raised as before: it is never silently dropped.
  - Tests cover: declined while the same signal waits for the human, with nothing appended; another unit is not a repeat; a child's `repeated_audit_failure` goes to its parent first.

- **URGENT fix: `propose_split` always failed in the real s3-midsplit run ("Error executing tool propose_split", 12 calls).**
  - **Cause:** a bug in the MCP server's tool function (`sutra/mcp/server.py`), not in the handler. It turned only top-level pydantic models into dicts. `children` is a `list[ProposedChild]` (and `interfaces` a `list[InterfaceSpec]`), so the list items stayed objects. `json.dumps` in `RelayClient` then raised `TypeError: Object of type ProposedChild is not JSON serializable` before anything reached Sutra. The MCP SDK replaces the text of any exception other than its own `ToolError` with the bare "Error executing tool <name>", so the agent never saw the real message.
  - **Why tests missed it:** handler tests pass plain dicts, and the server-process test called only tools with flat inputs. Every input shape was affected (minimal ones too), but only `propose_split` has a list of models.
  - **Fix:** `pydantic_core.to_jsonable_python(kwargs)` converts nested models too. Every exception in a tool function now becomes an SDK `ToolError` with `"<Type>: <message>"`, so the model sees it. The traceback is logged to `<session dir>/mcp-server.log`. The relay logs a traceback for any non-`ToolError` failure on the engine side.
  - **Regression test:** `tests/mcp/test_server_tools.py` uses the 8 distinct real inputs from the transcript (`tests/mcp/fixtures/propose_split_real_s3_midsplit.json`). They go through the server function as JSON, then end to end through the handlers for u-practice mid-work: all 8 give `split_proposed` with `mid_work=true`. Further tests check that failures carry their message. I confirmed 10 of these tests fail with the old conversion.

- **`mid_work` on `split_proposed` (real s3 run 2: flashcards.csv written, then a split in the same turn, recorded as `mid_work=false`):**
  - Only Runtime's `propose_split` handler decides it; VSM (`drivers/splits.py`, `report.py`) only reads it. It used to look only for an earlier `progress_reported`/`deliverable_submitted`.
  - It is now true when any of these holds:
    - `keep_completed_work` is set;
    - the unit earlier reported progress, submitted, published an interface or posted to S2;
    - there is any file in the unit's folder, `output/` and `scratch/` included, `_interfaces/` excluded.
  - Built-in tool calls (`Write` and so on) never reach Sutra's handlers. Their effect, files, is what counts.
  - Tests: `tests/mcp/test_handlers.py::test_mid_work`, a table including the real case.

- **Engine edit (orchestrator's permission), `sutra/workspace/deliverables.py`:** added `open_with_default_app(path)`,
  `would_run(path)`, `RUNS_INSTEAD_OF_OPENING`, `WouldRunError` and `WOULD_RUN_REASON`, for the API's "Open in default
  app" (`/files/open`, and the deliverable Open fallback). Nothing else in the file changed. Tests are in
  `tests/api/test_open_files.py`.

- **VSM view, build step 1: live steps (docs/vsm-view.md, decisions 10, 22-24):**
  - **Streaming runner:** `ClaudeCodeRunner` runs `--output-format stream-json --verbose` and reads stdout in 64 KiB chunks while the prompt is written to stdin. The final `result` line is parsed as before, so `AgentResult` is unchanged: tested on every recorded stream against the `--output-format json` parse of its result line. Recovery, timeouts, cancel and the saved raw output on failure are unchanged.
  - **No-result fallback:** it now ignores the informational stream lines (`rate_limit_event` would have made any crash look like a rate limit).
  - **Steps** (`sutra/runner/steps.py`, model `AgentStep` in core `api.py`): `{project_id, unit_id, role, call_id, index, ts, kind: tool|result|text, tool, tool_use_id, summary, ok}`.
    - `tool` is a tool call, `result` its result (`ok` = not `is_error`), `text` the first line of a narration block.
    - `summary` is at most 200 chars, one line, with secrets masked by the hook's `redact`.
    - The call id comes from `call_scope(call_id)`, which Engine sets around `run_turn` in `metered.py`. Without it, the runner names the call `x-…`.
  - **Step store:** a `steps` table in the project's own DB file (`<workspace>/.sutra/sutra.db`), on its own connection. Primary key `(project_id, call_id, idx)`; indexes `(call_id, ts)` and `(project_id, ts)`.
    - `StepRecorder.for_event_store(hub)` is the runner's default sink (`runner.steps`): it stores each step and calls listeners.
    - Queries: `for_call(project_id, call_id)` and `between(project_id, since, until, unit_id=, limit=)`.
  - **Live frame:** `StreamMessage(kind="agent_step", agent_step=AgentStep)`. Engine wires it with `add_listener`/`remove_listener`, plus the backlog routes.
  - **Transcripts:** `sutra/runner/transcript.py` `normalize_transcript`/`read_transcript` gives `{role, kind: text|tool, text, ts, tool?, ok?, detail?}`.
    - Bookkeeping lines, meta lines and sidechains (unless asked) are dropped.
    - Each tool call is folded with its result. `detail` is the first 4,000 chars of output, masked.
    - `since`/`until` cut out one call's window.
    - `claude_projects_dir()` honours `CLAUDE_CONFIG_DIR`. Engine switched `app.py` to it.
  - **Core change:** `sutra/core/api.py` gains `AgentStep`, the `agent_step` kind and the `StreamMessage.agent_step` field (permitted by the orchestrator for this kind).
  - **Tests:** `tests/runner/test_steps.py`, `test_transcript.py`; fixtures are real Haiku streams (tools, budget exceeded, bad model) plus a 429 built from the real 404 shape. The real-CLI smoke test `test_steps_stream_from_a_real_call` passed once here (with the resume test).

- **VSM view: the role panel (UI, at the orchestrator's request; docs/vsm-view.md decision 14):**
  - `ui/src/components/project/role-panel.tsx`: a role's calls in the unit, newest first, each with its purpose, start, duration, model, turns, cost and outcome. Each call opens into tabs:
    - **Steps:** stored steps plus live `agent_step` frames, merged by `index`.
    - **Transcript:** normalised items; a tool call is one line that expands to its output.
    - **Instructions** and **Message:** from `/calls/{id}/prompt`. A 404 shows its reason.
    - **Events:** the record's `started_seq..events_to_seq`.
  - **Replay:** calls and status come from the fold at the cursor. Steps and transcript items after the cursor's time are hidden.
  - Pure parts are in `ui/src/model/role-calls.ts`.
  - **Source layer:** `unitCalls`, `callSteps`, `callTranscript`, `callPrompt` in `types.ts`/`live.ts`/`mock.ts`. Types: `CallRecord`, `FeedItem`, `CallTranscript`, `CallPrompt`; `AgentStep` gains `index` and `tool_use_id`.
  - **The mock** (`ui/src/source/mock-calls.ts`) makes up records, steps, transcripts and prompts per role and purpose, inside each call's time window. While it plays, it streams a call's first 2 steps when the call starts and the rest when it ends.
  - **Tests:** `role-panel.test.tsx` and `role-calls.test.ts` (unit); `ui/e2e/role-panel.spec.ts` covers the tabs (light and dark), replay and a live call (the mock stepped one event at a time).

## In progress
- **`check_manifest` (VSM Q16, orchestrator request 2026-12-16):**
  - A new MCP tool for the `leaf` and `s3` roles. Input `{}`, read-only (no event, no permission prompt).
  - It calls `sutra.vsm.manifest.read_manifest(<project workspace>)` (imported lazily, like `check_interface`) and returns `{ok, problems}`. If VSM can't be imported, or the project has no workspace, it returns `ok: false` with the reason rather than passing an unchecked manifest.
  - **Edit to an orchestrator-owned file, with permission:** `sutra/core/tools.py` gains `CheckManifestIn`, a `TOOL_INPUTS` entry, and `check_manifest` in `ROLE_TOOLS` for LEAF and S3. Nothing else there changed.
  - Tests cover a valid manifest (both roles, no event written), a missing file, bad JSON, the wrong shape, a missing entry point, the role gate and no workspace. VSM has been told in vsm.md.
- **Output layout (VSM 2ad1433):** Scenario 5's fake files moved to `units/root/output/`, and it now asserts the publish to `<workspace>/output/`. The `check_manifest` tests use the canonical layout and cover an entry point outside `output/`. VSM was told it can remove the transitional fallback. `DeliverableRunner`/`read_manifest` in `sutra/workspace/deliverables.py` read the published copy, so they are unchanged.
- **Per-call cost measurements** (real CLI, Haiku, recorded in cli-facts "Context size and cost"):
  - The leaf's `ROLE_BUILTIN_TOOLS = "default"` is the largest overhead left: ~47k tokens per fresh session, against ~10k with an explicit list `Read, Write, Edit, Glob, Grep, Bash, WebFetch` (add `PowerShell` on Windows). That is a ~4–5x cut on a leaf's first turn, and on every S3/S3*/S4/S5 call that starts a session.
  - Replacing Claude Code's coding prompt (`--system-prompt-file`) saves only another ~3k, so the tool list is what matters.

- All three milestones are done. Waiting for Phase 1 review and integration requests.

## Blocked on
- Nothing.

## Questions for the orchestrator
- **For Engine (security):** `sessions.py` pre-approves Bash/PowerShell for S3* (`CHECK_RUNNERS`). So an S3* `git push` or `curl -X POST` **never reaches the permission bridge**. The bridge already allows ordinary commands without asking and asks only for outbound or irreversible ones, so the pre-approval adds no speed and only bypasses Q23. Suggest dropping Bash/PowerShell from S3*'s `allowed_tools`.
- **For Engine:** `Engine.request_permission` duplicates Runtime's `PermissionBridge`, which writes `approval_requested` and waits for `approval_resolved` itself. Both use the same events, so nothing conflicts, but only one should stay. I suggest the bridge, since that is what the CLI calls.
- ~~For Engine (e2e): `drive()` had no scope hook.~~ Resolved: Scenario 5 now uses live.py's `Approver(permission_scope="run")`.
- **For the orchestrator (cost, cheap win):** change `ROLE_BUILTIN_TOOLS[Role.LEAF]` in `sutra/core/tools.py` from `"default"` to an explicit list, e.g. `["Read", "Write", "Edit", "Glob", "Grep", "Bash", "PowerShell", "WebFetch", "WebSearch"]`. Measured: ~47k → ~10k tokens per fresh session. The runner already passes a list through `--tools`, so no Runtime change is needed. What we lose is the default set's extras (subagents, todo list, notebook editing and the rest), which Sutra's units don't use. I haven't made this change because it is your file.
- Earlier questions are answered (0e7898c).
