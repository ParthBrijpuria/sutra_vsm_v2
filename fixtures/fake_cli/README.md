# Fake CLI fixtures

## `recorded/`
Real `claude -p --output-format json` outputs captured during the Phase 0 spike (docs/cli-facts.md). The Runtime thread's output parser must handle every file here:

| File | What it shows |
|---|---|
| `success.json` | a plain successful turn |
| `structured_output.json` | a `--json-schema` turn: the object is in `structured_output` |
| `permission_denial.json` | a turn where Sutra's permission tool denied one Write (`permission_denials`) |
| `api_error_404.json` | `is_error: true`, `api_error_status: 404`, while `subtype` still says `success` |

## Scripted runs (for `FakeRunner`)
A scripted run is a JSON file holding a list of steps. `FakeRunner` matches each incoming turn to the first unused step whose `match` fits, and returns its `result` as an `AgentResult` (sutra.core.protocols). A step can also list `tool_calls`, Sutra MCP tool calls the fake "agent" makes during the turn, which the fake runner sends to the MCP handlers so that events are produced just as they would be in a real run.

```json
[
  {
    "match": {"role": "s5", "unit_id": "u-root", "purpose": "identity"},
    "result": {"ok": true, "structured": {"tascoi": {"...": "..."}, "statement": "..."}, "cost_usd": 0.05, "turns": 1},
    "tool_calls": []
  },
  {
    "match": {"role": "leaf", "unit_id": "u-root"},
    "result": {"ok": true, "text": "done", "cost_usd": 0.1, "turns": 8},
    "tool_calls": [{"tool": "submit_deliverable", "input": {"summary": "Report written", "paths": ["output/report.md"]}}]
  }
]
```

The Runtime thread owns the `FakeRunner` and adds scripted runs here (`scripts/*.json`) by asking the orchestrator. The first script to write is `scripts/small.json`, which reproduces `fixtures/events/small.jsonl` through the real engine and VSM drivers.
