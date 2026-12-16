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

## Notes for other threads
- **Checks reset on Working.** When a unit moves back to Working (rework or a change request), the projection clears
  its checks, so a reworking unit shows no stale ticks. UI: please fold the same way (or tell me if you'd rather not).
- `UnitBudget.available` (core) excludes the reserve; `sutra.store.remaining(budget)` = allocated - delegated - spent.

## In progress
- Milestone 2: orchestrator loop on fakes.

## Blocked on
- Nothing.

## Questions for the orchestrator

### Q-E1: the read model handed to role drivers (`RoleDriver.handle(event, context, runner)`)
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

### Q-E2: how do MCP tool calls reach the engine's event log?
Runtime's `SutraToolHandlers` append through an injected `EventStore`, and the MCP server runs as one process per
CLI session. If that process opens the SQLite file directly, seq stays correct (I made appends cross-process safe),
but the engine process gets no live notification, and the orchestrator is event-driven. Permission prompts in
particular must reach the engine while the CLI is waiting.
**Proposal:** the engine exposes an internal, localhost-only `POST /api/internal/events` (and a long-poll
`GET /api/internal/approvals/{id}` for the permission bridge to wait on), authenticated by a per-run token passed in
the MCP server's args. Runtime's MCP server process gets an `HttpEventStore` client implementing `EventStore`.
Alternative if you prefer: the MCP server runs in-process in the engine (HTTP/SSE transport instead of stdio).

### Q-E3: events for editing and withdrawing a queued change request
`sutra/core/api.py` has `PATCH` and `DELETE /api/projects/{id}/change-requests/{cid}` (queued only), but the event
catalog has no event for either. Proposal: `ChangeRequestEdited(change_request_id, text)` and
`ChangeRequestWithdrawn(change_request_id)`. Until then I'll return 501 from those two routes.
