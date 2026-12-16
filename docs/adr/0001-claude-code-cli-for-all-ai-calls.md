# All AI calls go through the Claude Code CLI, not the Claude API

Every agent in Sutra runs as a Claude Code CLI session (`claude -p`, one persistent session per agent role, resumed with `--resume`) rather than calling the Claude API directly. This gives each agent Claude Code's built-in tools, the user's configured connectors and their existing login at no extra integration cost. It also fits a local-first product that runs under the user's own account. The cost is that Sutra depends on CLI flags and behaviour (permission prompts, hooks, JSON output) instead of a stable API.

## Consequences

- The CLI runner sits behind an interface so the Codex CLI can be added later without changing the orchestrator.
- Budgets use the cost and usage the CLI reports per call, which is an estimate on subscription plans.
