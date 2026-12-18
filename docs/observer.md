# The observer: see what happened in a run, and ask about it

Decided with the user on 2026-12-18 (grilling, 27 questions, after the team sync where Sankalp asked for split reasoning, an "ask" per agent that never touches the run, and an S2 start-to-end view). Speed matters, but quality does not drop: no e2e runs and no new test suites beyond focused unit tests for the step builder, the store and the tools; **every UI change is screenshotted and looked at before it is reported.**

**The goal.** A user, and a developer debugging a run, can see *visually* what happened: what each system (S5, S4, S3, S3*, S2) and each unit did in **this run**, each unit's contribution, and where something went wrong. And they can ask anything ("what caused the algedonic signal?", "why did S3 route the rework to UI?") and get an answer that cites the log.

## What the user gets

1. **VSM | Flow switch** at the top of the canvas. VSM is today's view, unchanged. Flow is new.
2. **Flow = swim lanes, time running down.**
   - Lanes at the current canvas level (breadcrumbs, same as VSM): **You**, **S5**, **S4**, **S3**, **S3\***, **S2**, then **one lane per child unit**. A unit that is a leaf at this level has its work in its own lane; a root that never split has a **Work** lane.
   - Drill into a child unit (click its lane header or its breadcrumb) to see *its* S5–S2 and its children, exactly like VSM.
   - **Lane chips** above the lanes: **Project** (default: all lanes, key steps only), then **S5 · S4 · S3 · S3\* · S2** and each unit: one lane alone, all its steps.
   - **Show all steps** toggle: off = key steps only, on = every step.
3. **A step = one agent call or one code action.** (S3's integrate turn, S3*'s audit, a worker's turn; or S2 blocks UI, S2 unblocks UI, a signal, an approval.) A step box shows its caption (or a code-made title until captioned), its time, and a trouble colour if any. Clicking a step's chevron expands the events inside it.
4. **Handoffs** are drawn between lanes where the log proves them (see "Links").
5. **Trouble is never hidden.** These steps are always key, whatever the captioner says, and colour-marked:
   - red: algedonic signal, failed audit, driver failure, blocked policy action, project failed;
   - amber: rework routed, retry, rate limit, approval asked.
6. **A contribution card heads every lane** (systems and units): one Haiku line about what that lane did in *this run* + code figures (units: files delivered, cost, turns, audits passed/failed, rework count; systems: calls, cost, decisions). Never a generic role description: "S3 rejected B's 4-way split and gave UI $1.20 for rework" is right, "S3 manages control" is wrong.
7. **Splits upfront.** On the VSM canvas a unit that split shows a **"split ×N · why?"** badge that opens its split card (S4's analysis, S3's verdict and reason, the 8 factor scores). In Flow the split is a highlighted step.
8. **Clicking a step** selects it and opens that call's panel in the right rail at a new first tab, **Summary**: *Asked · Did · Decided · Produced*, 3–6 lines, with links to files and steps. The raw tabs (Steps, Transcript, Instructions, Message, Events) stay behind it. Code steps open a small event card instead.
9. **Ask.**
   - **"Ask about this agent"** in every call's panel: a thread focused on that call.
   - **Ask bar** docked at the bottom of the canvas in Flow view: a run-wide thread. Answers appear above the bar.
   - Every claim carries **evidence chips**; clicking one selects the step, and the steps an answer cites **glow** in the lanes.
   - It never guesses: no evidence → "I can't find that in the log."
   - Works mid-run; each answer says what it covers ("as of step 42").
   - Threads are saved, one per place, and survive a reload.
10. **Cost.** Flow's header shows "Observer $0.12 / $1.00". The observer never touches the project's budget and never raises a signal. At the cap, Flow keeps working with code titles (no new captions, summaries or answers) and shows **Raise cap +$1**.
11. **Old projects** fill in on the first open of Flow: code steps at once, captions in the background within the cap.

Out of scope now: agent thinking (the CLI writes thinking blocks with empty text; nothing to show), split "axes" (research track), time/event-triggered S2.

## Hard rules

- **Read-only and apart from the run.** The observer reads the event log, call transcripts/prompts/messages and workspace files. It never appends to the run's event log, never enqueues engine jobs, never writes in the workspace, and no agent of the run ever sees its output. Its calls never go through `MeteredRunner` or the ledger (follow the `discover_connectors` precedent, `sutra/runner/claude.py:348`). Deleting `.sutra/observer.db` loses captions and threads, nothing else; everything regenerates.
- **The run never waits for the observer.** Observer work runs on its own asyncio task(s), one caption job at a time per project, coalescing. An observer failure is logged in `observer.db` (and the server log), never as a run event.
- **Run-specific language only** (captions, cards, summaries, answers). The prompts forbid generic role descriptions.

## Architecture

```
events (sutra.db) ──► steps.py (code, pure) ──► Flow API / WS ──► UI Flow view
                          │
     AgentCallFinished ──►│ caption job (Haiku, one per finished call, batched with
                          │ code steps since the last caption)  ──► observer.db
                          │
     user question ──────► ask (Sonnet + read-only observer tools) ──► observer.db thread
```

### Steps (code, `sutra/observer/steps.py`, Engine)

Pure function of the event list (+ the unit tree), no I/O, deterministic ids so captions key onto them across rebuilds.

- **Call steps:** one per `AgentCallStarted`/`AgentCallFinished` pair: `step_id = "call:<call_id>"`, role, unit_id, `seq_from` = started seq, `seq_to` = the call's window end (reuse `store/calls.py` windows: the unit's events up to `events_to_seq`), the events in that window.
- **Code steps:** events outside any call window that matter on their own: S2 (`UnitBlocked`, `UnitUnblocked`, `InterfacePublished`, `InterfaceRegistered`, `ConflictRaised`, `BoardDecisionPosted`, `S2MessagePosted`), signals (`AlgedonicSignalRaised`), approvals (`ApprovalRequested`/`ApprovalResolved`), your messages (`FollowUpReceived`, `IntakeAnswered`, `DesignDecided`, `ChangeRequest*`), `UnitStateChanged`, `ReserveDrawn`, `BudgetToppedUp`, `DriverFailed`/`DriverRetried`, `RateLimit*`, `PolicyViolationBlocked`, project status. `step_id = "ev:<seq>"`. Consecutive tiny code events of the same kind on the same unit may merge into one step (e.g. a burst of `UnitStateChanged`).
- **Lane:** `S5|S4|S3|S3*|S2` of the current level's unit by role; `you` for user events; a child unit's lane for anything whose unit is in that child's subtree (the step carries `unit_id` so the UI can tag it when the child is viable); `work` when the level unit is a leaf.
- **Title:** a code-made fallback, e.g. "S3 · integrate", "S2 blocked UI (waiting for rules.api)", "Audit · 2 of 5 failed".
- **Trouble:** forced per the list in "What the user gets" §5; `AuditCompleted` is red when any criterion failed.
- **Links** (only where the log proves them): `ReworkRouted.from_unit_id→to_unit_id`; `InterfacePublished(interface_id)` → the `UnitUnblocked` it caused; `ContractSigned` / `ChildIdentityWritten(written_by)` → the child's first call; `SplitProposed` → `SplitDecided(decided_by)`; `ApprovalRequested` ↔ `ApprovalResolved` (approval_id); `AlgedonicSignalRaised` → its approval; `ContractReviewRequested` → `ContractReviewed(request_seq)`; `DriverFailed.trigger_seq`, `DriverRetried.failure_seq`; shared `follow_up_id`, `change_request_id`, `conflict_id`. No inferred links: anything else is for captions and the ask agent to explain.
- **Lane cards (code half):** stats computed from events and the ledger's `BudgetConsumed`.

### Store (`.sutra/observer.db`, Engine)

Separate SQLite file next to `sutra.db`. Tables (suggested):
- `captions(project_id, step_id, importance, caption, model, created_at)`
- `cards(project_id, lane_key, line, through_seq)` (lane_key = `<level_unit_id>/<lane_id>`)
- `summaries(project_id, call_id, asked, did, decided, produced, links_json)`
- `meter(project_id, cap_usd, spent_usd)` + `meter_log(project_id, kind, cost_usd, ts)`
- `progress(project_id, captioned_through_seq)`
- `threads(project_id, place, created_at)`, `messages(thread_id, role, text_md, evidence_json, as_of_seq, cost_usd, ts)` (place = `run` or `call:<call_id>`)
- `errors(project_id, ts, kind, detail)`

### Caption job (Engine runs it, VSM writes the prompt)

- Trigger: every `AgentCallFinished` of the project (subscribe to the store's live event feed, not the engine's job queue). Coalesce: if a job is running, the next one takes everything new.
- Input (`CaptionContext`): project goal + identity summary; the new steps since `captioned_through_seq` (call steps with their compact events and a trimmed transcript text of the call, ≤ ~6k chars; code steps with their events); the existing cards for the touched lanes; the lane each step sits in.
- Output (`CaptionBatch`): per step `importance` (`key`|`detail`) + `caption` (≤ 140 chars); updated `cards` for touched lanes; a `CallSummary` for each call step. Trouble steps are stored as key regardless.
- Model **haiku**, `--tools ""`, `--no-session-persistence`, `json_schema`, `max_cost_usd` per call = min(0.05, remaining cap). Cost read from the CLI result and added to the meter.
- At the cap: stop captioning, set `capped`.

### Ask (Engine runs it, VSM writes the prompt)

- Model **sonnet**, ephemeral, `--no-session-persistence`, `json_schema` = `Answer`, `max_cost_usd` per question = min(0.40, remaining cap). The thread history goes in the message (no CLI session resume).
- Tools: **no built-ins** (`--tools ""`) + a read-only MCP server `sutra-observer` (stdio, scoped to one project), tools:
  - `query_events(types?, unit_id?, role?, seq_from?, seq_to?, limit≤200)` → compact events;
  - `list_calls(unit_id?, role?)` → call ids, role, unit, seq range, cost;
  - `get_call(call_id, part: summary|transcript|prompt|message|events)` (reuse the existing transcript/prompt routes' code, secrets masked, transcript paged);
  - `get_flow(level_unit_id?)` → lanes, steps with captions (the map);
  - `list_files(glob)` / `read_file(path, offset?, limit?)` over the workspace with the sandbox's read rules: never `.sutra/`, never credential stores, secrets masked.
- Context (`AskContext`): place; question; thread history; `as_of_seq` (last seq now); for `call:<id>` the call's summary + events + first page of its transcript preloaded; for `run` the Project-level flow (captions) preloaded and the selected step if any.
- Output: `answer_md`, `evidence[]` (`kind: step|event|call|file`, `ref`, `label`), `as_of_seq`. Engine validates every ref exists and drops the ones that don't; an answer left with claims but no evidence is returned with a note "no evidence found" (the prompt already forbids guessing).

### Contracts between threads (fixed; change only by agreement)

```python
# sutra/observer/documents.py — VSM owns
class StepCaption(Model):  step_id: str; importance: Literal["key", "detail"]; caption: str
class LaneCard(Model):     lane_key: str; line: str
class CallSummary(Model):  call_id: str; asked: str; did: str; decided: str; produced: str
class CaptionBatch(Model): steps: list[StepCaption]; cards: list[LaneCard]; summaries: list[CallSummary]
class Evidence(Model):     kind: Literal["step", "event", "call", "file"]; ref: str; label: str
class Answer(Model):       answer_md: str; evidence: list[Evidence]; as_of_seq: int

# sutra/observer/agents.py — VSM owns
async def caption(runner: ObserverRunner, ctx: CaptionContext) -> CaptionBatch
async def ask(runner: ObserverRunner, ctx: AskContext) -> Answer

# sutra/observer/runner.py — Engine owns
class ObserverRunner(Protocol):
    async def run(self, prompt: str, message: str, *, model: str, schema: type[Model],
                  tools: Literal["none", "observer"], max_cost_usd: float) -> tuple[Model, float]  # parsed, cost
# sutra/observer/context.py — Engine owns: CaptionContext, AskContext, Step, Lane (dataclasses / Models)
```

Prompts: `prompts/observer_caption.md`, `prompts/observer_ask.md` (VSM). They do **not** include `_common.md` (the observer is not part of the organisation); they get a short glossary of S1–S5 and the event types so they can read the log.

### API (Engine) — the UI builds against this

- `GET /api/projects/{pid}/observer/flow?level=<unit_id>` →
  ```
  { level_unit_id, lanes: [{ lane_id, kind: "you"|"system"|"unit"|"work", role?, unit_id?, title,
                             card: { line?, stats: {...} } }],
    steps: [{ step_id, lane_id, kind: "call"|"code", call_id?, role?, unit_id, seq_from, seq_to,
              ts_start, ts_end?, title, caption?, importance: "key"|"detail", trouble: "red"|"amber"|null,
              is_split: bool, event_seqs: [int] }],
    links: [{ from_step, to_step, kind }],
    meter: { spent_usd, cap_usd, capped }, captioned_through_seq, last_seq }
  ```
  First call on a project with no observer data starts the backfill.
- `GET /api/projects/{pid}/observer/calls/{call_id}/summary` → `CallSummary | {pending: true}`
- `GET /api/projects/{pid}/observer/threads?place=run|call:<id>` → messages
- `POST /api/projects/{pid}/observer/threads` `{ place, question, selected_step_id? }` → the answer message (200; may take a while; UI shows a thinking state). 409 with a message when capped.
- `POST /api/projects/{pid}/observer/cap` `{ add_usd: 1 }` → meter
- **WS** (existing `/api/stream`): new frame `{"type": "observer", "kind": "captions"|"cards"|"summary"|"meter", ...}` after each caption job, so Flow fills in live. Steps themselves the UI may refetch from `/flow` on new events (debounced) — simplest correct choice.

Settings: `observer_cap_usd: float = 1.0`, `observer_models: {caption: "haiku", ask: "sonnet"}`.

## Work split

- **Engine:** `sutra/observer/` except `documents.py` and `agents.py`: steps builder, store, runner (outside MeteredRunner), caption job + trigger + coalescing + backfill, meter/cap, MCP `sutra-observer` read-only server, API routes + WS frame, settings. Unit tests: step builder (lanes, trouble forcing, links, deterministic ids on a fixture log such as `fixtures/events/split.jsonl`), store, tool read rules (no `.sutra/`, secrets masked), cap behaviour. Until VSM lands, use a stub `agents.py` behind the same signatures.
- **VSM:** `sutra/observer/documents.py`, `sutra/observer/agents.py` (build the message from the context, call the runner, validate), `prompts/observer_caption.md`, `prompts/observer_ask.md`. Rules in the prompts: run-specific only, plain language, ≤ 140-char captions, key = what a user needs to understand the outcome (decisions, deliverables, handoffs, trouble), detail = mechanics; ask: use tools, cite evidence for every claim, never guess, say what it covers ("as of step N"). A couple of unit tests with a fake runner.
- **UI:** VSM|Flow switch; Flow view (lanes, chips, Show all, step boxes with trouble colours, expand events, link connectors, lane cards, meter + Raise cap); drill-in following breadcrumbs; step click → right rail call panel at the new **Summary** tab; "Ask about this agent" in the call panel; ask bar docked at the bottom of the canvas in Flow, answers with evidence chips that select and glow steps; the **"split ×N · why?"** badge on the VSM canvas; live update from the WS frame. Builds against the API contract with fixtures until Engine lands. **Screenshot every surface and look at it**, on a real project (the chess one) once the backend is in.

Order: Engine and VSM in parallel, UI in parallel against the contract; then a real-backend pass (backfill on a real project, a live question) before calling it done.
