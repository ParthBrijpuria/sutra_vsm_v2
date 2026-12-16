# Runtime thread log

Owns `sutra/runner/`, `sutra/mcp/`, `sutra/workspace/`, `fixtures/fake_cli/scripts/`, `tests/runner|mcp|workspace/`.

## Milestone 1 plan (output parser + FakeRunner + scripts/small.json)

1. `sutra/runner/parse.py`
   - `extract_result_json(stdout)`: finds the result object even when the "no stdin" warning or other text precedes it (parse from the first `{`); also accepts stream-json NDJSON and picks the `type: result` line.
   - `parse_cli_output(stdout, stderr, exit_code, session_id)` → `AgentResult`. Trusts `is_error` over `subtype`; reads `total_cost_usd`, `num_turns`, `duration_ms`, `structured_output`, `permission_denials`.
   - `classify_error(...)` → `(RunErrorKind, retry_after_seconds)`: **the one place rate-limit detection lives** (F5): 429/529 or "rate limit"/"usage limit" text → `rate_limit` (reset time parsed when present, else 60 s); 401/403 or login text → `auth`; other `api_error_status` → `api`; no JSON / non-zero exit → `crash`; budget text → `budget`.
   - `parse_init_line(line)` → connector names from the stream-json init message (for `discover_connectors()`).
   - Tests over every file in `fixtures/fake_cli/recorded/` plus synthetic rate-limit / auth / crash / warning-prefix cases.
2. `sutra/mcp/handlers.py`: transport-free tool handlers (validate role + input against `sutra.core.tools`, write events through an injected `EventStore`). The real MCP server (milestone 2) and `FakeRunner` both call these, so fake runs produce the same events as real ones.
3. `sutra/runner/fake.py`: `FakeRunner(script, tool_handlers=None, clock=None)` implementing `AgentRunner`. Matches each turn to the first unused step whose `match` fits (`role`, `unit_id`, `project_id`, `resume`, `purpose`, `prompt_contains`, `has_schema`), runs the step's `tool_calls` through the handlers, returns the step's `result` as an `AgentResult` (session id filled from the spec). Unmatched turn → clear `NoScriptedStep` error listing what was asked. Records every call (`runner.calls`) for assertions.
4. `fixtures/fake_cli/scripts/small.json`: reproduces `fixtures/events/small.jsonl` (S5 intake questions → S5 identity → S4 analysis → S3 structure/contract → leaf work ×2 with `report_progress` + `submit_deliverable` → S3* audit).

## Done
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
- Milestone 2: `ClaudeCodeRunner`, the MCP server process, the permission bridge and the PreToolUse hook.

## Blocked on
- Nothing.

## Questions for the orchestrator
1. **`AgentTurn` has no `purpose` field**, but the fake-CLI README matches on `purpose`, and `AgentCallStarted.purpose` exists. Could you add `purpose: str = ""` to `AgentTurn`? `FakeRunner` already uses `turn.purpose` when it is there. Until then, `purpose` matches as a case-insensitive substring of the prompt, which is fragile.
2. **`request_approval` (S3/S5) doesn't block:** it writes `approval_requested` and returns `{approval_id, status: pending}`, and the decision reaches the role in a later turn (event driven, Q38). The `permission_prompt` bridge *does* block, because the CLI is waiting on it. Is that OK?
3. `small.jsonl` has no S3 agent call before `contract_signed` (the root contract appears without an S3 turn), so `small.json` has none either. If VSM's drivers call S3 there, the script needs a step added. I'll add it once VSM settles that.
