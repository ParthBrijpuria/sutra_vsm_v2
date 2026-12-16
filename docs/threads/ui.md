# UI thread log

Owner of `ui/` (except the generated `ui/src/contracts/`) and this file.

## Milestone 1 plan: event fold + mock source + shell + sidebar

1. **Event types** (`ui/src/model/events.ts`): a thin layer over the generated `Event` union that makes `type` and `seq` required, so TypeScript narrows on `type`. No hand edits to `contracts/`.
2. **The fold** (`ui/src/model/fold.ts`): a pure `fold(state, event)` that builds the whole client model in `seq` order: project (status, paused, budget, goal brief, organisation policy), intake (questions, answers, identity, design, decision), the unit tree (parent, depth, kind, state, checks, contract, policy, blocked, paused, budget allocated / reserve / spent / reserve drawn), S2–S5 activity per unit (agent calls in flight per role), interfaces, decision boards, conflicts, audits, rework, approvals (pending and resolved), algedonic signals, follow-ups, change requests and routes, snapshots, deliverables, failure analysis and the run report. `foldAll(events, uptoSeq)` powers the replay scrubber, with cached checkpoints so scrubbing stays instant.
3. **Event sources** (`ui/src/source/`): one `EventSource` interface. `MockEventSource` plays `fixtures/events/*.jsonl` (imported raw at build time) with the recorded timing, at adjustable speed (0.5× to 20×, plus instant). `LiveEventSource` speaks the real `/api/stream` WebSocket. The switch is one flag: `VITE_EVENT_SOURCE=mock|live` (`ui/src/config.ts`).
4. **Store** (`ui/src/store/`): a small external store (useSyncExternalStore) holding each project's received events, the playback state and the scrubber cursor. Derived state is memoised per (project, cursor).
5. **Shell**: app frame with a left sidebar: *New project* at the top, then *Needs your approval* (always first), *Running*, *Ready*, *Failed*. No Archived. Light and dark themes (system by default, toggle in the sidebar footer), Geist, restrained neutrals with state colours used sparingly. Hash routing (`#/p/<id>`, `#/new`, `#/settings`).
6. **Tests**: vitest on the fold against all three fixtures (final states, budgets, approvals, checkpoints equal to a full fold).

## Done

- **Milestone 1** (event fold, mock source, shell, sidebar):
  - `ui/src/model/`: strict event types over the generated contracts, the fold (`fold.ts`, every one of the 56 event types), the `Replayer` with checkpoints every 16 events (scrubbing is instant), event labels for timelines and scrubber markers.
  - `ui/src/source/`: `SutraSource` interface; `MockSource` plays all three fixtures at once with recorded rhythm, adjustable speed, and **waits for your answers and approvals** (intake answers, design approval, permission/signal/change-request approvals) so the demo is interactive; turn that off in the sidebar's playback menu. `LiveSource` implements every REST route plus the `/api/stream` WebSocket with reconnect. Switch with `VITE_EVENT_SOURCE=live`.
  - `ui/src/store/`: external store, rAF-coalesced renders, per-project replayer + scrubber cursor, sidebar sections (Needs your approval pinned first, Running, Ready, Failed; no Archived).
  - Shell: sidebar with New project (`N`), animated section moves, theme switch (system/light/dark, no flash on load), mock playback menu.
  - Tests: `src/model/fold.test.ts` (fold on all three fixtures, replayer equals a full fold at any point, duplicate events ignored).
- **Milestone 2** (organisation graph + replay scrubber), first pass ready for review:
  - ELK top-down layout, children in creation order, parents centred over children.
  - Positions tween with a soft overshoot; new units grow out of the unit that split. The view re-frames smoothly when the tree changes.
  - Node cards: state colour, ticks (unit/parent/root; root has no parent tick), budget ring + %, S2–S5 activity dots, live call purpose with shimmer, glow on the active unit, approval badge, blocked/paused/failed/reworking states.
  - Solid parent→child edges through each parent's **S2 hub** pill; dashed interface edges routed provider → parent's S2 → consumer (siblings never linked directly), marching once published.
  - Effects bus: message pulses along edges (contracts down, audits up, rework down, decisions and conflicts to S2, interfaces through S2, change routing), a red algedonic pulse hopping edge by edge to the root, node flashes.
  - Semantic zoom: far (big titles + budget bar), mid, near (adds the contract goal).
  - Replay scrubber: drag/keyboard (←/→, Shift for 10, Home/End, Space), milestone markers, hover preview, replay at recorded rhythm, Live button.

- **Contract update** (0e7898c, d4cd7a0, 851eaa1): the fold handles `child_identity_written` (updates the unit's policy), `change_request_edited` and `change_request_withdrawn`; `design_proposed` stores the root contract for the identity card and accepts a null `structure` (root works alone). The session-only change-request overlay is gone; the mock source emits the new events. Fold tests re-checked against the regenerated fixtures.

- **Answers to Q2/Q3** (54aab3c, fb4619c): `deliverable_run_started` / `deliverable_run_finished` folded into `deliverableRuns`; `run_output` WebSocket frames collected per run in the store (ephemeral, not in the event log); `stopDeliverableRun` and `deliverableRunLog` on both sources. The mock simulates output and finishes scripts on its own; servers run until stopped. Approvals link to change requests and signals by id (order fallback only for older streams). Tests: `src/source/mock.test.ts`.

## In progress

- Milestone 3: unit detail, approvals, timeline, chat box with change-request cards, intake flow, failure view, deliverables, run report, diffs/rollback, Settings, component tests and the Playwright smoke test.

## Blocked on

Nothing.

## Questions for the orchestrator

1. ~~Events for editing/removing a queued change request~~: resolved by `change_request_edited` / `change_request_withdrawn`.
2. ~~Run output stream~~: resolved (run events + `run_output` frames).
3. ~~Approval ids~~: resolved (`change_request_id` / `signal_id` on `approval_requested`).
