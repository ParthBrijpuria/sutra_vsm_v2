# Runtime thread log

Owns `sutra/runner/`, `sutra/mcp/`, `sutra/workspace/`, `fixtures/fake_cli/scripts/`, `tests/runner|mcp|workspace/`.

## Done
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
- Milestone 3: the workspace manager (layout, file ownership, git snapshots, diff and rollback on a separate branch when the user already has a repo) and deliverables (manifest, localhost hosting, Show in folder, Run with streamed output).

## Blocked on
- Nothing.

## Questions for the orchestrator
1. **`AgentTurn` has no `purpose` field**, but the fake-CLI README matches on `purpose`, and `AgentCallStarted.purpose` exists. Could you add `purpose: str = ""` to `AgentTurn`? `FakeRunner` already uses `turn.purpose` when it is there. Until then, `purpose` matches as a case-insensitive substring of the prompt, which is fragile.
2. **`request_approval` (S3/S5) doesn't block:** it writes `approval_requested` and returns `{approval_id, status: pending}`, and the decision reaches the role in a later turn (event driven, Q38). The `permission_prompt` bridge *does* block, because the CLI is waiting on it. Is that OK?
4. **`AgentSessionSpec.builtin_tools`:** I read `["default"]` as "keep the CLI's full built-in set" (the leaf, per `ROLE_BUILTIN_TOOLS[LEAF] == "default"`), `[]` as none (`--tools ""`), and anything else as that exact list. Please confirm, or add an explicit field.
5. Please add the permission-tool finding above to `docs/cli-facts.md`, along with these verified facts: prompt on stdin, `--append-system-prompt-file`, and calling `bin/claude.exe` directly.
3. `small.jsonl` has no S3 agent call before `contract_signed` (the root contract appears without an S3 turn), so `small.json` has none either. If VSM's drivers call S3 there, the script needs a step added. I'll add it once VSM settles that.
