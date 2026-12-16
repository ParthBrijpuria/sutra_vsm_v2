# VSM view: design spec

Decided with the user on 2026-12-17 (27 questions, recorded below). It replaces the current unit graph canvas.
Goal: the user, and we as developers, can see what Sutra is doing right now and how it got there, as a Viable
System Model: every unit's S1–S5, what each is for, and the interactions between them.

Research behind it: no live, interactive VSM renderer exists. The patterns we borrow are:
- a structure graph coloured by state (LangGraph Studio, Mastra);
- an activity feed with tool calls folded to one line (Claude Code, Devin);
- one event log shown at several levels of detail with a scrubber (Temporal, Laminar).

Pitfalls to avoid:
- constant animation;
- structure inferred from timing;
- a stale "running" status;
- sub-agent work that stays hidden;
- re-running models on replay.

## Decisions

| # | Decision |
|---|---|
| 1 | One view, user-friendly by default; developer detail one click away (no separate debug mode). |
| 2 | An engaging VSM view is the goal in itself, not only a fix for "it looks stuck". |
| 3 | Units are the primary nodes. Open a unit to see its full S1–S5 diagram. |
| 4 | Interactions animate only for real events in the log. No invented "thinking" animation. |
| 5 | The new view replaces the current canvas. |
| 6 | Plain role names first, VSM codes small or on hover; a one-time "how Sutra organises work" overlay. |
| 7 | One renderer for live and replay, driven by the event log (plus the step store, 22). |
| 8 | A unit opens as Beer's diagram, modernised (layout below). |
| 9 | Drill in: the canvas becomes that unit's diagram, with breadcrumbs (Root › Practice › Quiz) and a corner mini-map of the whole organisation with the current unit highlighted. |
| 10 | Stream each step of a running call (tool calls, narration) to the UI while the call runs. |
| 11 | Role node content by state (below). Cost and turns stay in the developer panel. |
| 12 | "You" is a node at the top, outside the organisation: the alarm line, approvals, intake questions and follow-up answers end there. |
| 13 | An environment strip under the workers: output files (click to open in the default app) and outbound actions. |
| 14 | Clicking a role opens its developer panel (below). This replaces the broken Transcript tab. |
| 15 | Motion only on change: a pulse per event, a steady glow on working roles, red alarms up the alarm line. Off under prefers-reduced-motion; skipped while scrubbing fast. |
| 16 | The home view is the root unit's diagram. There is no separate overview. |
| 17 | The right panel stays. Role → role panel; unit title → today's unit panel (Overview, Events, Outputs); You → Approvals; nothing selected → today's project tabs. |
| 18 | A unit with no children shows its Coordinator (S2) dimmed: "nothing to coordinate". |
| 19 | Splits animate: the Workers node splits into child circles, the Coordinator lights up between them, and interface links are drawn. |
| 20 | Each pulse carries a short label for about 2 s ("contract", "✓ passed 6/6", "✗ rework: add link to about.html", "alarm: low on turns"). Hovering an edge shows the recent messages in full. |
| 21 | Scrubber: marks coloured by kind (work, audit, rework, split, approval, alarm); the drill-in level is kept while scrubbing; units that don't exist yet show as ghosts; clicking a mark jumps there and selects the node. |
| 22 | Streamed steps are saved in their own per-project store (not the event log), so replay shows them exactly as live. |
| 23 | A step is: one tool call (command, file read or written, search, fetch), or the first line of the agent's narration. Cut to about 200 characters; full output stays in the transcript. Obvious secrets are masked (tokens, keys, Authorization headers). |
| 24 | Every role streams steps, not only Workers. |
| 25 | Build order: Runtime and UI stages a–c in parallel, then Engine routes, then UI stages d–e (below). |
| 26 | Done when the criteria below hold. |
| 27 | This spec is the shared source; changes to it go through the orchestrator. |

## The unit diagram (8)

```
                         ┌──────────┐
                         │   You    │◄────────────────────────┐
                         └────▲─────┘                         │
                              │ approvals, questions          │
                  ┌───────────┴───────────┐                   │
                  │ Policy · S5           │                   │
                  ├───────────────────────┤                   │  alarm line
                  │ Strategist · S4       │                   │  (algedonic:
                  ├───────────────────────┤                   │  from any role
                  │ Manager · S3          ├──────┐            │  or child,
                  └───┬───────────▲───────┘      │ audits     │  straight
          contracts,  │           │ submissions, │            │  to You)
          rework      │           │ review asks  ▼            │
                      │           │      ┌──────────────┐     │
                      │           │      │ Auditor · S3*│     │
                      │           │      └──────┬───────┘     │
     ┌────────────────▼───────────┴─────────────▼──────────┐  │
     │ Coordinator · S2  (board, messages, conflicts)      │  │
     ├─────────────────────────────────────────────────────┤  │
     │ Workers · S1                                        ├──┘
     │   leaf unit: one Workers node (the unit's own work) │
     │   or one circle per child unit, each showing its    │
     │   name, state and own row of role lights;           │
     │   interface links drawn between dependent children  │
     ├─────────────────────────────────────────────────────┤
     │ Environment: output files · outbound actions        │
     └─────────────────────────────────────────────────────┘
```

Role names and one-line purposes:

| Plain name | Code | Purpose shown on the idle node |
|---|---|---|
| Policy | S5 | sets identity and policy, answers your questions |
| Strategist | S4 | looks ahead and advises |
| Manager | S3 | plans, signs contracts, integrates, routes rework |
| Auditor | S3* | checks work against the contract |
| Coordinator | S2 | keeps sibling units in step |
| Workers | S1 | do the work, or are the child units |

The edges are the interactions. Each maps to existing events (see `sutra/core/events.py`):
- **Manager → Workers or child:** ContractSigned, ReworkRouted, SplitDecided.
- **Child → Manager:** DeliverableSubmitted, ContractReviewRequested.
- **Manager ↔ Auditor:** AuditCompleted, CheckRecorded.
- **Coordinator:** BoardDecisionPosted, S2MessagePosted, ConflictRaised and ConflictResolved (escalated to S3).
- **Parent Policy → child Policy:** ChildIdentityWritten.
- **Strategist:** AnalysisRecorded, SplitProposed, DesignProposed, FailureAnalysed.
- **Policy:** IdentityProposed, FollowUpClassified, QuestionAnswered, ChangeRouted.
- **Alarm line:** AlgedonicSignalRaised, PolicyViolationBlocked.
- **You:** ApprovalRequested and ApprovalResolved, IntakeQuestionsAsked and IntakeAnswered.
- **Role state:** AgentCallStarted and AgentCallFinished (role, purpose, model).

## Role node content (11)

| State | Shows |
|---|---|
| Idle | Plain name and code, the one-line purpose; dimmed. |
| Working | Glow, the call's purpose ("auditing the submission"), the live step line (10), elapsed time, the model name (small). |
| Just finished | An outcome chip for a few seconds ("✓ passed 6/6", "✗ failed r2 → rework", "split into 2"), then settles. |
| Waiting on you | An amber badge. |

## Role panel (14)

The panel lists the role's calls in this unit: purpose, start time, duration, model, turns, cost, and ok or failed. Each call expands to:
- **Steps:** the streamed steps, as a feed (22, 23).
- **Transcript:** a readable feed with tool calls folded to one line. Lines are normalised on the server.
- **Instructions:** the role's system prompt.
- **Message:** the message sent for this call.
- **Events:** the events this call produced.

## Live steps (10, 22–24)

- **Runner (Runtime):**
  - Run the CLI with `--output-format stream-json --verbose`.
  - Read stdout line by line instead of with `communicate()`; the final `result` line is parsed as today.
  - For each `assistant` tool_use, `tool_result` and narration line, build a step:
    `{project_id, unit_id, role, call_id, ts, kind: tool|text|result, tool, summary (≤200 chars, secrets masked), ok}`.
- **Store:** steps go in a per-project table (e.g. `steps` in the project's DB, keyed by call_id and ts), not in the event log.
- **Live feed:** steps go out on `/api/stream` as a new frame kind, `agent_step`, like `run_output`.
- **Backlog:** a backlog or route returns the steps for a call or a time range, so replay and reconnects get them.

## Build order (25)

1. **Runtime:** the streaming runner, the step store, the `agent_step` frame and server-side transcript normalisation. Also fix the transcript route's `~/.claude/projects` path so it respects `CLAUDE_CONFIG_DIR`.
2. **Engine:** routes for a unit's calls by role, a call's steps and transcript, and the role's system prompt and the message sent for the call. Shapes go in engine.md.
3. **UI, in stages.** a–c need no backend changes and start at once:
   - **a.** The root unit's diagram, with role nodes and their states from existing events. It replaces the canvas.
   - **b.** Drill-in, breadcrumbs and the mini-map.
   - **c.** Labelled pulses on edges, the You node and the alarm line.
   - **d.** Live step lines on role nodes, and the role panel (needs 1 and 2).
   - **e.** Split animation, the environment strip, scrubber marks and ghost units.

## Done when (26)

- Replays of three kept real runs tell their story without a developer explaining it:
  - **The study-kit run** (`.sutra/real-runs/s3c`): a split at two levels.
  - **The café-site run** (`.sutra/real-runs/s34d`, s4): the Menu page's link fix kept getting undone.
  - **The Kanban run** (`~/Sutra/build-a-single-page-kanban-project-manag`).
- Mock-data e2e tests cover each interaction: contract, submission, audit pass and fail, rework, split, alarm, approval.
- The view stays smooth with 50 units.
- The user watches one new live run and confirms it never looks stuck.
