# Runtime thread log

Owns `sutra/runner/`, `sutra/mcp/`, `sutra/workspace/`, `fixtures/fake_cli/scripts/`, `tests/runner|mcp|workspace/`.

## Done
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

## In progress
- All three milestones are done. Waiting for Phase 1 review and integration requests.

## Blocked on
- Nothing.

## Questions for the orchestrator
- Answered in 0e7898c: `purpose` was added; a non-blocking `request_approval` is OK; `builtin_tools` semantics confirmed; cli-facts updated; the S3 step has been added to `small.json`.
- **For Engine (Q-E2):** no internal HTTP endpoints are needed. `ClaudeCodeRunner(store)` runs the `ToolRelay` inside the engine process, and the CLI-spawned MCP server and hook forward to it over localhost with per-session tokens. So events are written by the engine's own store and live subscriptions see them. The permission bridge waits on `store.subscribe` / `store.read(after_seq=…)` for `approval_resolved`.
- **For Engine (Run button):** build one `DeliverableRunner(store, on_output=…)` per project, or one shared across projects. Your `on_output` gets `sutra.core.api.RunOutput` and should wrap it in `StreamMessage(kind="run_output", run_output=…)`. The routes map like this: `POST …/run` calls `start(…, user_initiated=True, project_id, index)` and returns `handle.run_id`; `POST …/runs/{id}/stop` calls `stop(id)`; `GET …/log` calls `read_log`. Only the Run route may pass `user_initiated=True`. Hosting uses `DeliverableHosting.host()`, and Show in folder uses `show_in_folder()`.
