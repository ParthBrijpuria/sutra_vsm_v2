# Claude Code CLI: verified facts (Phase 0 spike)

Verified on the user's machine on 2026-12-16: Windows 11, Claude Code **2.1.346**, Python 3.14, logged in with a claude.ai subscription. Every claim below comes from a real run unless it is marked **Unverified**.

## Invoking the CLI

- **Resolve the executable with `shutil.which("claude")`.** On this machine it is `C:\Users\Parth\AppData\Roaming\npm\claude.CMD`. A bare `"claude"` passed to `subprocess` fails on Windows with `FileNotFoundError`.
- **Always pass `stdin=DEVNULL`** (or feed stdin). Otherwise the CLI waits 3 s and prints `Warning: no stdin data received in 3s…` to stdout **before** the JSON, which breaks parsing. Parse defensively from the first `{`.
- Headless: `claude -p "<prompt>" --output-format json`. One JSON object on stdout when the process exits.
- Several processes at once work fine: 4 parallel calls finished in 2.9 s of wall time with no interference.

## JSON result shape (`--output-format json`)

Fields Sutra uses:

| Field | Meaning |
|---|---|
| `result` | final text |
| `structured_output` | parsed object when `--json-schema` is given |
| `session_id` | the session's UUID |
| `total_cost_usd` | **cost of this call only** (not cumulative across resumes; verified over 3 resumes) |
| `num_turns` | agent turns in this call |
| `usage.{input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens}` | tokens |
| `modelUsage.<model>.costUSD` | cost per model |
| `is_error` | true on failure. **Note: `subtype` can still say `"success"` when `is_error` is true.** Always check `is_error`. |
| `api_error_status` | HTTP status on API errors (for example 404 for an unknown model) |
| `terminal_reason` | `completed`, `api_error`, … |
| `permission_denials[]` | `{tool_name, tool_use_id, tool_input}` for every denied tool call |
| `stop_reason` | model stop reason |

- Exit code is `1` on error, and stderr carries a tagged line, for example `[claude-code:unrecognized_model] {...}`.
- **Agent calls use `--output-format stream-json --verbose` (since the VSM view, docs/vsm-view.md).** `--verbose` is required: `-p --output-format stream-json` alone fails with "When using --print, --output-format=stream-json requires --verbose" (verified, 2.1.349). Facts about the stream (verified with Haiku, recordings in `tests/runner/fixtures/stream/`):
  - The last line is `{"type":"result",...}` with exactly the fields of the `--output-format json` object (cost, turns, session, `is_error`, `api_error_status`, `errors[]` for `error_max_budget_usd`), so it is parsed as before. Exit code 1 when `is_error`.
  - Tool calls are `assistant` lines with `tool_use` blocks (`id`, `name`, `input`); results are `user` lines with `tool_result` blocks (`tool_use_id`, `content` as a string or a list of text blocks, `is_error: true` on failure). Parallel calls' results can arrive out of order: pair them by id.
  - Every run has a `{"type":"rate_limit_event","rate_limit_info":{"status":"allowed",...}}` line, plus `system/thinking_tokens` lines. These are informational: never classify a failure from them. When there is no result line, only non-JSON output and assistant lines carrying `"error"` are classified.
  - An API error (bad model, 404) arrives as a synthetic `assistant` line (`model: "<synthetic>"`, `"error": "model_not_found"`) before the result.
  - A single line can be megabytes long (a big tool result): read stdout in chunks, not with `readline` (64 KiB limit).
- `--output-format stream-json --verbose` emits NDJSON. **The first line is a `{"type":"system","subtype":"init"}` message, emitted before any API call**, listing `mcp_servers[] {name,status}`, `tools[]`, `model`, `cwd`, `permissionMode`, `session_id`, `skills`, `plugins`. Reading that line and then killing the process is a **free way to discover the user's available connectors**.

## Sessions

- `--session-id <uuid>` starts a session with an ID Sutra chooses. `--resume <uuid>` continues it with its memory intact (verified: a code word was recalled after resuming).
- Sessions are stored at `~/.claude/projects/<cwd-slug>/<session-id>.jsonl` (under `$CLAUDE_CONFIG_DIR` if that is set). The slug is the absolute cwd with **every character outside `[A-Za-z0-9]` replaced by `-`**, so `C:\Users\Parth\Desktop\sutra_vsm_2` becomes `C--Users-Parth-Desktop-sutra-vsm-2` (verified by the Runtime thread).
- **Correction (Runtime, Phase 2):** in 2.1.346 a `--resume` from a *different* cwd works. The memory is intact, and the transcript stays in the folder of the cwd that *created* the session. Sutra still resumes from the same cwd (the hook and relative paths depend on it), and it looks a transcript up by session id when it isn't where expected.
- Starting with `--session-id` when that session already exists fails with exit 1 and `Error: Session ID <id> is already in use.` on stdout, with no JSON. Resuming a session the CLI doesn't have fails with exit 1 and `No conversation found with session ID: <id>` on stderr, with an empty stdout. The runner recovers from both: it resumes or starts the session again.
- `--no-session-persistence` makes a call that can't be resumed (good for throwaway checks).
- `--fork-session` with `--resume` branches a session under a new ID.
- `--system-prompt-snapshot on` (the default) records the system prompt on the first request and **reuses it on every resume, even if later launches pass different text**. Role prompts are therefore fixed for the life of a session; changes to a unit's situation must travel in the user message (turn prompt), not the system prompt.

## Context size and cost: critical finding

- **With the user's default configuration, a trivial Haiku call cost $0.54** and loaded **~545k tokens** of context. That came from 22 claude.ai connectors, 641 MCP tools and plugins/skills loaded in headless mode.
- `--strict-mcp-config --mcp-config <file with only Sutra's server>` + `--setting-sources project` + `--disable-slash-commands` → **~4k tokens, $0.0003–0.0009** per trivial call.
- **`--disallowedTools mcp__<server_name>` removes a whole connector from the context.** Keeping only Gmail and Slack connected: ~52k tokens, **$0.005**.
  - Server tool prefix = `mcp__` + the server name with every character outside `[A-Za-z0-9_-]` replaced by `_` (for example `claude.ai Gmail` → `mcp__claude_ai_Gmail`).
- **The built-in tool set is most of what is left (measured 2026-12-16, CLI 2.1.346, Haiku, fresh session, the flags above; tokens are `cache_creation_input_tokens`):**
  - `--tools` omitted (the default set), `--append-system-prompt-file`: **~46.8k tokens**, $0.0095.
  - default set, `--system-prompt-file`: ~43.6k, $0.0088.
  - `--tools "Read,Write,Edit,Glob,Grep,Bash,WebFetch"`, append: **~9.9k**, $0.0021. With a replaced prompt: ~6.7k, $0.0015.
  - `--tools ""`, replaced prompt: ~1.1k, $0.0003.
  - So the default set costs ~37k tokens over an explicit 7-tool list, on every fresh session (later turns read it from the cache at a lower rate, but every new session pays it again).
- **Consequence for Q16:** leaf units can't inherit *all* the user's connectors by default without paying about $0.5 per call. Sutra must pass an explicit connector allowlist (see "Design changes" below).

## Passing prompts (verified by the Runtime thread)

- **Send the turn prompt on stdin** and the system prompt with `--append-system-prompt-file <file>`.
- **Call `<npm prefix>/node_modules/@anthropic-ai/claude-code/bin/claude.exe` directly**, bypassing the `claude.CMD` shim, so no prompt text passes through `cmd.exe` (which has an 8191-character limit and mangles `& | % "`). Non-ASCII text verified.
- `MCP_TOOL_TIMEOUT` is set very high so a permission prompt can wait on the user. The default timeout itself hasn't been verified.

## Model and limits

- `--model haiku|sonnet|opus|fable|<full id>`. An unknown model gives `is_error: true`, `api_error_status: 404`, `terminal_reason: api_error`, exit 1.
- `--max-turns` was not tested directly; the flag isn't listed in `--help` in 2.1.346. **Sutra enforces its turn budget itself** using `num_turns` from each call, and keeps prompts per call narrow.
- `--max-budget-usd <amount>` exists (print mode) and serves as a hard ceiling per call, alongside Sutra's own ledger.
- `--effort low|medium|high|xhigh|max` is available per session.
- `--fallback-model` is available.

## Structured output

- `--json-schema '<schema>'` returns a validated object in `structured_output` (verified with an approve/reject/counter verdict schema). **Use this for every S3/S3*/S4/S5 decision** instead of parsing prose.

## Tools and permissions

- `--tools "Write,Read"` sets the built-in tools (`""` means none). `--allowedTools` pre-approves tools (including `mcp__server__tool`), and `--disallowedTools` removes them.
- `--permission-mode` choices: `acceptEdits | auto | bypassPermissions | manual | dontAsk | plan`. `--permission-prompts host|none`.
- **`--permission-prompt-tool mcp__<server>__<tool>`: verified working.**
  - The CLI calls the tool with `{tool_name, input, tool_use_id}`.
  - The reply must be **JSON text content only**: `{"behavior":"allow","updatedInput":{...}}` or `{"behavior":"deny","message":"..."}`. With the MCP Python SDK **v2**, register the tool with `structured_output=False`. If the SDK adds structured content (its default, including wrapping a `-> str` return as `{"result": ...}`), the CLI rejects the reply with "Permission prompt tool returned an invalid result". _Corrected by the Runtime thread in milestone 2: the spike's "return a dict" worked only by accident._
  - Allowed calls go ahead; denied calls appear in `permission_denials`.
  - Tools listed in `--allowedTools` never reach the prompt tool.

## Sutra's MCP server

- `--mcp-config <file.json>` with `{"mcpServers":{"sutra":{"command":"<venv python>","args":[...]}}}` (stdio). Verified: tool calls arrive and get responses.
- **The MCP Python SDK installed is 2.3.0: `FastMCP` was renamed to `from mcp.server.mcpserver import MCPServer`.** v1 examples don't apply.
- Pass the unit ID, role and project in the server's `args` (one server process per CLI session), so every tool call is attributed without trusting the model.

## Hooks (sandbox, Q22)

- `--settings <file.json>` with `{"hooks":{"PreToolUse":[{"matcher":"Write|Edit|...","hooks":[{"type":"command","command":"..."}]}]}}` is honoured with `--setting-sources project`. **Verified on Windows.**
- The hook receives on stdin: `session_id, transcript_path, cwd, permission_mode, model, hook_event_name, tool_name, tool_input, tool_use_id` and more.
- **Exit code 2 blocks the call**, and stderr is shown to the model ("Blocked by Sutra: … outside the workspace"). Verified on a Write outside the workspace.
- Hooks run **before** the permission prompt tool, so a blocked path never reaches the user as a permission prompt.
- Bash and PowerShell commands need a command-string parser in the hook. This is best effort, as accepted in Q22. **The policy (read anywhere, write only in the unit's folder and the interface folders it provides) is in `docs/sandbox.md`.** The first real s2-webapp run showed the old path heuristic blocking legitimate reads: paths with spaces, interpreters, home, regexes and `_interfaces/`.

## Errors and rate limits

- Generic failure: `is_error: true` plus `api_error_status` and the `result` text, with exit code 1.
- **Not logged in (verified, Runtime):** `is_error: true`, `api_error_status: null`, **`api_error: "no_credential"`**, `terminal_reason: "api_error"`, `result: "Not logged in · Please run /login"`, exit 1. Classified as `auth`.
- **Capture:** the runner saves the raw stdout and stderr of every failed call to `<workspace>/.sutra/sessions/<session id>/errors/NNNN.json`, with the class it chose. The first real rate-limit error will be there; read it, then update the classifier and this section.
- **Unverified (couldn't be triggered safely):** the exact shape of a rate-limit or usage-limit error. Planned classification:
  - `api_error_status` of 429 or 529 → rate limited
  - `result` text matching `/usage limit|rate limit/i` with a reset time → subscription usage limit; parse the reset time if present, otherwise back off for 60 s and retry
  - The runner keeps this classifier in one function, with recorded fixtures, so it can be corrected as soon as a real one is seen.

## Design changes from these facts

1. **Connectors (updates Q16):** leaf units get only the connectors listed in the organisation policy's **connector allowlist**. The Settings page discovers what's connected (free, from the init message) and lets the user tick which ones leaf units may use. Default: none; Gmail can be added in Settings (user decision). Confirmed by the user.
2. **Every Sutra CLI call** uses `--strict-mcp-config` (Sutra server only) + `--setting-sources project` + `--disable-slash-commands`, plus `--disallowedTools` for connectors not on the allowlist.
3. **Role prompts are fixed per session** (system prompt snapshot); changing state goes in each turn's prompt.
4. **Decisions use `--json-schema`** and read `structured_output`.
5. **Turn budgets are enforced by Sutra** from `num_turns`; `--max-budget-usd` is the hard ceiling per call.
