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

- **Milestone 3 done** (every other view, component tests, Playwright smoke):
  - Right rail (400px): Activity / Approvals / Timeline / Output tabs; it becomes the unit detail panel when a unit is selected. The chat composer stays open at the bottom.
  - **Unit detail**: breadcrumb, state and ticks, unit Pause/Resume/Cancel. Overview shows working now, contract criteria with S3* evidence, budget bundle with reserve, meta-system activity, S2 decision board (**superseded decisions struck through via `ConflictResolved.replaces`**), conflicts, splits with rubric scores, and policy. Further tabs: Events, Outputs, Transcript.
  - **Approvals**: a waiting list and a decided list. Permissions offer Allow once / For this unit / For this run / Deny. Signals, escalations and change requests carry their options and an optional note. Read-only while scrubbed back.
  - **Timeline**: newest first, quiet events hidden behind a switch; clicking a row moves the scrubber there.
  - **Chat**: intake history, questions answered inline, a reclassify link, change-request cards (status, queue position, routes, edit/withdraw while queued, links to approvals and diffs). Top-up preset defaults to Small.
  - **Intake**: goal, S5 questions with an answer form, identity card (statement, TASCOI, root contract), S4 analysis, preview graph (the proposed structure folded into a throwaway state and drawn by the same graph), and a sticky Approve / Edit (notes → Redesign) / Cancel bar.
  - **New project**: goal box, budget bundle cards, optional name, workspace and goal brief (scope, must-not list).
  - **Failure view**: cause, failed and still-usable units, suggested fixes (each one sends a change request with a Medium top-up). Status banners above the graph: failed, open signals, rate limit, paused, cancelled.
  - **Deliverables**: Open, Show in folder, Run/Stop with live `run_output` streaming (full log as a fallback), how-to-run instructions.
  - **Changes**: diff per change request in a dialog, rollback with a confirm step, snapshot list. **Run report**: stats, identity, splits, conflicts, rework, full report.
  - **Settings**: models per role, depth cap, concurrency, reserve %, retries, algedonic thresholds, organisation rules / never-do / ask-before-outbound, read-only budget presets. **Connector allowlist starts empty, with "Add Gmail" offered** and the other connectors from the CLI in a menu. A save bar appears for unsaved changes. CLI health is shown at the top.
  - Bugs fixed along the way:
    - Scrubbing to 0 unmounted the scrubber and dropped keyboard focus.
    - Views treated "no store entry" as replay mode, which disabled their actions.
  - Tests:
    - `src/components/components.test.tsx` (jsdom): sidebar sections, permission scopes, signal options, scrubber keys, unit detail contract and superseded board, intake answers and decision bar, change-request edit/withdraw, failure suggestions, settings connectors. 25 vitest tests in total.
    - `e2e/smoke.spec.ts` (`npm run e2e`, starts its own Vite on :5287): each fixture plays to the end, then scrubs with Home/arrows/drag/End and opens each tab, with no page errors; Settings shows Gmail offered; New project starts intake. 5/5 pass.
  - agy was not used. All code is Opus.

- **Phase 2, UI part** (live source against the real backend):
  - **Live mode works end to end** against the real Engine + VSM drivers + FakeRunner. Verified flows:
    - create a project, answer intake, approve, the graph grows live, Ready;
    - approvals;
    - chat question answered inline; change request queued, approved, run, completed, with diff and run report;
    - Settings saved to the backend and kept after a reload.
  - Production builds (what `sutra` serves) now default to the live source; `?source=mock|live` overrides per tab.
  - **Reconnects:**
    - each project stream reconnects with `after=<last seq>`; duplicates are dropped;
    - backoff is capped at 2s (5s for an unknown project, close code 4404);
    - it retries at once when the tab or network comes back.
    - The project list is polled every 4s, so projects created elsewhere and a server that comes back are both noticed.
    - **Backend restart mid-project was tested** (killed and restarted on the same SUTRA_HOME): a "Can't reach Sutra. Retrying…" strip appears and the scrubber says Offline; the stream reconnects about 1s after the server is back, the backlog fills the gap, and the project carries on to Ready with no errors.
  - All projects are streamed (not only the open one), so the sidebar's *Needs your approval* is right in live mode.
  - **Error toasts:** user actions that fail (answers, decisions, approvals, follow-ups, change-request edits, control, rollback, deliverables, diff, report) show the server's own `detail`, or "Can't reach Sutra" when the server is down. Errors already shown as a toast are not also reported as unhandled.
  - **Intake never looks stuck:**
    - a step indicator (Reading the goal → Questions → Identity → First structure → Your approval);
    - the active call with a shimmer;
    - between calls, what comes next plus "last update Ns ago";
    - if a call failed and nothing is running, a plain "S4 Intelligence couldn't finish 'activities': <error>. Nothing is running for this unit now." This also shows on the graph card ("call failed") and in unit detail, from `agent_call_finished ok=false` (new `UnitModel.lastFailure`).
  - **Waiting for you:** a chip above the scrubber ("Waiting for your answer → Answer", "N approvals waiting → Open", "… at the live end → Go live" when scrubbed back). The design approval is left to its own sticky bar.
  - **Mock demo:** only the report demo (p-small) and new projects wait for input; split and failed play to the end by themselves, so a full split graph is always visible. The "wait for me" toggle still applies to the interactive ones.
  - **Empty states:** a welcome page with no projects; the timeline explains when only quiet events exist; the composer says why it's disabled during intake.
  - Deliverable Run now answers the click: "Starting…", then a note if the server doesn't report the run (see Blocked on).
  - Fixed: the Settings save bar stayed in the DOM at opacity 0, so tests and screen readers still saw "unsaved changes".
  - Tests:
    - vitest: 34 in total. New ones cover the stream reconnect, `after=`, dedupe and backoff (fake WebSocket), API errors to toasts, mock interactivity, the intake step order, the waiting chip and call failures.
    - `npm run e2e` (mock smoke): 5/5.
    - **`npm run e2e:live`** (`e2e-live/`, builds the UI, runs `sutra --fake` with a fresh SUTRA_HOME, drives one project through the UI only): 4/4 against a scratch fake backend running the s2-webapp scenario. The UI was driven through the s7 follow-ups scenario by a manual probe, not by `e2e:live`. `SUTRA_FAKE_CMD` overrides the server command.
  - agy was not used.

- **Driver failures with Retry** (contract a7b3682):
  - The fold tracks `driver_failed` per unit (`UnitModel.driverFailures`), and `driver_retried` clears it.
  - Wherever a unit has stopped (intake, unit detail, graph card) the card reads "S4 Intelligence couldn't finish: <error>. Nothing is running for this unit now." with a **Retry** button (`POST /units/{uid}/retry {failure_seq}`). It says so when the failure isn't retryable. The `agent_call_finished ok=false` fallback stays.
  - An unretried failure counts as needing the user: sidebar badge, and a red waiting chip ("S4 couldn't finish in Root → Review").
  - Timeline text and a red scrubber marker.
  - The mock answers retries.
  - Checked against Engine's `sutra --fake`: the failure shows, and Retry returns 200 and re-runs S4. 37 vitest tests.
- Live e2e: when the default fake script stops at intake (`NoScriptedStep`), the project tests are skipped as **pending**, as the orchestrator asked; any other failure still fails. Against `sutra --fake` today: 2 passed, 2 pending. Against the scratch s2-webapp backend: 4/4.
- **Deterministic e2e and a smaller bundle:**
  - The scrubber dropped a step when two arrow presses came before a render, because it stepped from the stale prop. It now keeps the shown cursor in a ref. Unit test added.
  - The mock smoke runs on a `vite preview` build instead of a cold dev server, and it waits on state: player finished, cursor values, `aria-selected`, Live `aria-pressed`. It no longer waits on timing.
  - The live e2e waits with `waitForFunction` for the next thing to act on (approval, driver failure, Ready/Failed) with a 150 s budget. After a reload it compares the store with the server's own `/events` log in the same poll, because events keep arriving after Ready.
  - Results, 5 runs in a row each: mock 5/5 passed every run; `npm run e2e:live` against the DemoRunner 4/4 every run. The DemoRunner removed the "pending" skips.
  - Code split: React Flow and the graph are `lazy()`, preloaded when the browser is idle. ELK is a dynamic import on first layout. The mock source and its fixtures load only in mock mode (`initStore` in `main.tsx`; `isMock()` replaces `instanceof`). Main chunk went from 2.47 MB to 646 kB. The other chunks are org-graph 274 kB, ELK 1.47 MB and mock 81 kB.
- **Deliverable Run/Stop/log, checked end to end** (Engine 88b07a5):
  - Run answers the click at once, then `run_output` frames stream into the card (stdout, stderr, `$ command` echoes). Stop ends the run as "Stopped". A finished run shows "Exit N". After a reload the card loads the saved log from `/runs/{id}/log`, and it now scrolls to the end like live output does.
  - Checked against the real API routes and `DeliverableRunner`, wired as in `cli.py`, using a scratch server whose s1 deliverable has a run command. The DemoRunner's deliverable is a document with no run command, so Run never appears for it.
  - New live e2e test: run with live output, Stop, run to Exit 0, reload, saved log. It doesn't depend on the command, only on output lines and the exit. With a runnable deliverable: 5/5 in each of 5 runs. On `npm run e2e:live` it skips as pending until the demo deliverable can run.
  - Test fix: Playwright's `isVisible({ timeout })` checks once and ignores the timeout. The pending checks now use `waitFor`.
- **Live deliverable e2e un-pended** (Engine 9314162):
  - `sutra --fake`'s demo now has a runnable "Ticker", and the live test runs it: refused start, run with live output, Stop, run to Exit 0, reload, saved log. The suite has no skips left. `npm run e2e:live`: 5/5 in each of 5 runs in a row.
  - `runDeliverable` returns `{runId, kind, url}`. While a serve item runs, its URL shows as an "Open localhost:PORT" link. The UI keeps the URL per run, because the server doesn't log it, so after a reload the card falls back to the normal Open. Checked with a scratch serve-only item; the test asserts the link's href whenever the route reports a serve URL.
  - A refused start (409 for a multi-line command, or any other error) shows on the card with Dismiss instead of as a toast, because it stays true until the manifest changes. The test fakes the route's exact 409. The VSM manifest check already rejects multi-line commands before Ready, so in practice this 409 is a backstop.
- **Contract reviews and revised contracts** (contract 2e0d1bf):
  - The fold pairs `contract_review_requested` with its `contract_reviewed` (by `request_seq`) in `UnitModel.contractReviews`. Every `contract_signed` goes into `contractVersions`, so a second one is a revision.
  - Unit detail, Contract section:
    - a "Revised" badge (×N after several revisions), and "What changed in this revision": goal, criteria added/removed/changed, budget, interfaces, notes;
    - a criterion with an open review is tagged "Under review";
    - the review history: "Root reviewing criterion c1", with the criterion quoted as it read at review time, a trigger chip and the reason; then "Revised / Guided / Escalated: notes", or a pending "Waiting for Root's S3 to decide".
  - Timeline: "Root reviewing criterion c1 of Backend (leaf blocked): …", "Revised Backend's contract: …", "Contract revised with Backend: …". Scrubber markers "Contract review" and "Contract escalated" (red).
  - Audit summaries are parsed (`parseAuditSummary`): "Sutra's code checks failed: a; b" becomes a red box listing each check, apart from what S3* said. A "Resubmitted unchanged…" prefix becomes a chip. The trailing "Sutra audited files and contract <key>" line is hidden. Scrubber marker: "Code checks failed".
  - Checked in light and dark by injecting events into the mock demo. 43 vitest tests. Mock e2e 5/5; live e2e 5/5.
- **Process kills (the orchestrator asked after the real s2 run and the :8790 demo server died at about 15:35 UTC):**
  - UI never killed by name or broad filter. I checked the full session transcript, including before the context summary.
  - The kills it did run:
    - an earlier session: `taskkill /PID <pid> /F /T` on the process listening on 127.0.0.1:8413, its own scratch server, to test restart recovery;
    - today, about 15:38 UTC: `taskkill /PID <pid> /F` on the process listening on :5293, its own `vite preview`;
    - Playwright's webServer teardown of the `sutra --fake` tree it started, on :8399/:8412;
    - a harness TaskStop of its own background scratch server.
  - None of these could reach :8790 or the s2 run.
  - Rule from now on: never look up a PID by port or name. Start servers as tracked background tasks, or record `$!`. Kill only that PID's tree (`taskkill /PID <pid> /T /F`). Prefer Playwright's `webServer`, which tears down its own tree.
- **Criteria amendments** (VSM 3b67deb): the root's "amend criteria" escalation (`ap-amend-<unit>-<seq>`, `tool_input = {amendment: CriterionReview}`) renders as a diff in the approval card:
  - "Now": the criterion struck through, taken from the unit's contract version at request time, falling back to the detail's "Now:" line;
  - "Proposed": the new criterion and its check, or "Waive this criterion";
  - "Adds": a joint check, if any;
  - "Why": the reason;
  - and one line on what Accept and Reject do.
  - The detail's duplicate Now/Proposed/Why lines are dropped. "Reject the amendment and keep the criterion" sends `approved: false`. Other escalation details now keep their line breaks.
  - Checked in light and dark. 45 vitest tests; mock e2e 5/5, live e2e 5/5.
  - Core 92d87d0 (entry_point is relative to the root unit's folder until publish) needs no UI change: the card shows the workspace path after publish, and Open and Show in folder resolve on the server.
  - Process note: a TaskStop of a background `npx vite preview` left node.exe orphaned (Windows doesn't stop grandchildren). I killed it by the exact PID after checking its command line (`vite preview --port 5294`). The rule stands: only own PIDs, checked first.
- **Held units** (core a941f96): `unit_held` sets `UnitModel.held` and `unit_released` clears it.
  - A held unit counts as needing the user: sidebar badge, the Approvals tab count, and a waiting chip "Backend is waiting for your note". The chip's Write button opens the unit with the note box focused.
  - Graph card: amber tint and a "needs your note" badge, with the reason in its tooltip.
  - `HeldCard` (unit detail Overview, plus the top of the Approvals tab's "Waiting for you"):
    - "Waiting for your note", the reason, and a note box. Send note stays disabled until the note has text; Ctrl/Cmd+Enter sends.
    - Stop asks for confirmation first.
    - Both are disabled while replaying.
  - Timeline: "Backend is waiting for your note: …", then "You sent Backend a note: …", "You stopped Backend" or "Backend picked up new work and carries on". Scrubber markers "Waiting for your note" and "Unit stopped".
  - Source: `sendUnitNote` → `POST /units/{uid}/note {note}` and `stopUnit` → `POST /units/{uid}/stop`, with toasts on failure. Engine's routes landed in c937897: note is trimmed, 422 if blank; both return 409 unless the unit is held, and 404 for an unknown unit. The paths match. The mock mirrors them: it emits `unit_released` and refuses an empty note or a unit that isn't held. There's no live e2e, because `sutra --fake` never holds a unit; the mock tests cover it.
  - 48 vitest tests; mock e2e 5/5, live e2e 5/5. Checked in light and dark. The screenshot script spawned `vite preview` itself and killed that child.
- **Open output files** (Engine a267677):
  - `FileChip` (`components/common/file-chip.tsx`): click opens the file in its default app (`POST /files/open {path, unit_id}`). A `…` menu offers Open, Show in folder (`/files/reveal`) and Copy path. A check mark flashes after Open or Copy.
  - Used for each submitted path in a unit's Outputs tab (relative to that unit) and for a deliverable card's entry point (relative to the root unit, since `entry_point` is relative to the root unit's folder). Overview lists interfaces by name only, so it has no paths to make clickable.
  - Errors are toasts in the server's words. A 409 "this file would run, not open" offers a Show in folder button in the toast. Other 409s (outside the workspace, `.sutra`) don't, because reveal refuses those too. A 404 reads "<name> isn't there". Toasts can now carry one action.
  - Copy path copies the path as shown (relative), because the contract doesn't give the unit's folder.
  - Deliverable cards: Open now shows for every type except scripts. `{url: null, opened: true}` shows "Opened <name> in its default app". `{url: null, opened: false}` (no opener configured) says so and points to Show in folder.
  - The mock records every call in `MockSource.fileCalls` and mirrors the server's rules and words (422 empty, 409 outside or `.sutra` or would run).
  - 51 vitest tests (3 new); mock e2e 8/8 (3 new, `e2e/files.spec.ts`: chip click, menu, refusal toast with Show in folder, deliverable `opened`); live e2e 5/5. No live e2e for opening files, because it would open real apps on this machine. Checked in light and dark.

## In progress

**VSM view (docs/vsm-view.md), UI stages a–c.** It replaces the organisation canvas. One renderer for live and replay, driven by the fold.
- **a. The unit diagram as the home view** (`components/vsm/`). **Done.** Phone width: the sidebar is the home screen and steps aside on project pages, with a back button in the header.
 
  - Fixed Beer layout computed in `vsm/layout.ts`: You on top; Policy, Strategist and Manager stacked; the Auditor to the side; the Coordinator band; Workers (one node for a leaf unit, otherwise one circle per child with its own role lights); an Environment strip as a placeholder.
  - Role state (idle / working / just finished / waiting on you) comes from a pure `model/vsm.ts` over the fold. The fold gains a per-role `outcomes` record ("✓ passed 6/6", "split into 2").
  - The Coordinator is dimmed for a unit with no children ("nothing to coordinate").
  - Plain names, codes small, and a one-time "How Sutra organises work" overlay.
  - The right panel: role → a role panel stub (calls from events); unit title → today's unit panel; You → Approvals.
  - The intake preview uses the same diagram. org-graph, edges and unit-node are removed.
  - Mock: a generated "every interaction" project and a 50-unit organisation (`source/demo-fixtures.ts`).
- **b. Drill-in.** **Done.**
  - Clicking a child circle makes the canvas that unit's diagram. The route carries `at`.
  - Breadcrumbs (Root › Practice › Quiz); the last crumb opens the unit panel. The canvas zooms in when drilling down and out when going back (no motion under prefers-reduced-motion).
  - A corner mini-map of the whole tree (`vsm/minimap.tsx`, a tidy tree: leaves in creation order, parents centred) with the open unit and its path highlighted; click to drill. Hidden at phone width. ELK and `elkjs` are removed; nothing else used them.
  - The drill level is kept while scrubbing. If the unit doesn't exist yet, the diagram falls back to its nearest existing ancestor.
- **c. Pulses.** **Done.**
  - Labelled pulses on edges, for real events only, mapped by `model/vsm.ts` `diagramPulses(event, state, at)` from the spec's event-to-edge table.
  - Each label shows for ~2 s; hovering an edge shows its recent messages in full.
  - The You node; the alarm line (algedonic signals and policy blocks from any depth go straight to You, in red).
  - Motion only on change, skipped while scrubbing fast. A change means 1–12 new events, either live or as a replay step at least 250 ms after the last animated one. Jumps, going backwards and drilling animate nothing. Under prefers-reduced-motion the label appears without the moving dot.
  - `vsm/pulses.tsx`: a layer above the nodes where a dot and a short streak run along the edge. The label sits at the middle of the line for 2.2 s, one per edge, and the target node flashes on arrival.
  - `vsm/edge-card.tsx`: each edge has a 14px invisible hover target, and the card shows the edge's last 6 messages in full with times (`edgeHistory`).
- **d. The live step line** (UI part; the role panel is Runtime's). **Done.**
  - A working role node shows its call's newest step: a mark for the kind (› tool, ↳ result, ✗ failed result, “ narration), the summary, and its age. `vsm/steps.ts` merges steps streamed into the store (`agent_step`) with the call's stored steps. Those are fetched once per call through `source.callSteps` when the source has it, keyed by project and call. The line picks the newest step at or before the event clock, so replay shows what live showed then.
  - `playwright.config.ts` reads `E2E_PORT` (default 5287), so several checkouts can run the mock e2e at once.
- **e. Splits and the environment strip** (the scrubber marks are Engine's). **Done.**
  - Split (decision 19): new child circles grow out of the Workers node (a spring from its centre), the Workers frame fades in, the Coordinator flashes, and new interface links fade in. Same rule as pulses: only on change, never on a jump or a fast scrub, and none under prefers-reduced-motion. A circle that is growing carries `data-enter="grow"`.
  - Environment strip (decision 13): the unit's latest submitted files as open-in-default-app chips (the root shows the manifest's entry points once there is one), and the outbound actions asked for in its subtree (permission approvals: tool, host and path or command, and waiting on you / allowed / denied). Up to 4 of each, then "+N more".
  - From the orchestrator's review of stage c: a jump or fast scrub now clears pulse labels in flight, so none can go stale. Child circles' role lights are bigger (7px): working has a halo, just finished takes its outcome's colour (amber without one), and idle is grey at 42%.
  - Copy: "1 unit inside", "1 unit, a whole system of its own".
  - Not built: ghost units for units that don't exist yet at the cursor (decision 21). The diagram falls back to the nearest existing ancestor instead.
- **Seams for d–e:**
  - `StreamHandlers.onAgentStep` and the live `agent_step` frame go into a per-call step store; role nodes show the latest step if one exists.
  - The role panel takes its calls from one function, so routes can feed it later.
- **Tests:** stage c adds 12 mock e2e: contract, submission, audit fail, rework, audit pass, split asked, split approved, alarm, approval, a Coordinator conflict inside Practice, no pulses for a jump plus no dot under reduced motion, and the hover card. Stage b adds 4 mock e2e (drill and crumbs, mini-map click, scrub-back fallback, 50 units on the mini-map). Planned: vitest for layout, role state and the pulse map; mock e2e per interaction (contract, submission, audit pass and fail, rework, split, alarm, approval), drill-in, mini-map and the 50-unit organisation. Checked in light, dark and at phone width.

**Intake redesign (docs/intake-redesign.md), UI items 1–3.** Done (build check only, per the user). Runtime owns item 4 (the dropdown pattern elsewhere).
- 6395020, intake cards:
  - Each question is a card with option chips; the default is pre-selected and marked. "Other…", and an ⓘ for why we ask.
  - "Skip, use defaults" sends `""` for each answer. A collapsed "Anything else?" box sends `notes`.
  - Once answered, it shows as a question → answer list.
  - Questions without `options` fall back to a free-text box.
- 55d4618, one-screen approval (`components/intake/approval.tsx`):
  - What we'll build (identity `summary`, falling back to the first sentence).
  - The structure editor: do it itself / split, add, remove, rename, one-line goals. Approving sends `structure` only if it was edited.
  - Warnings beside the structure with quick fixes. Read loosely from `design_proposed.warnings` (strings or `{message, fixes:[{label, kind?, units?, budget?}]}`), plus local checks.
  - The budget, which a quick fix can raise. It is sent as `budget` on the decision.
  - "Done when": up to 6 criterion titles, each opening the description and "How it's checked" in normal text.
  - "Show full contract" opens the rest. The footer is fixed below the scroll area.
- Open questions for VSM/Engine: the warnings' exact shape and whether `DesignDecisionRequest` takes `budget`. The UI only sends `budget` when a budget fix was clicked.

**Attachments (docs/attachments.md), UI part.** Done. Checked by build and by screenshots in light and dark (mock source), with no new tests.
- One shared control in `components/attachments/attachments.tsx` (`useAttachments`, `AttachDropZone`, `AttachButton`, `AttachChips`). It is in all four message boxes: new project, intake "Anything else?", the follow-up composer, and approval notes (escalation, change request, signal, and the design Edit notes).
  - It offers a paperclip, drag-and-drop and Ctrl+V paste; a pasted image becomes `screenshot-HHMMSS.png`.
  - Chips show progress, ✕, a conversion `note`, and inline errors: over 20 MB (413), an unreadable type (415), more than 10 files.
  - A box with uploads in flight can't be sent. A disabled box takes no files.
- Drawing editor (`annotate.tsx`): pen, box, arrow and text in four colours, with undo, redo, clear, Done and Cancel.
  - Clicking a ready PNG/JPG/WebP chip opens it (the chip says "click to draw"). It draws at the image's own resolution and uploads with `annotates=`; the chip gets a pencil badge.
- Sent files (`sent-files.tsx`) read `attachments_added` (folded into `state.attachments`). An original that has an annotated copy is hidden. Thumbnails come from `/files/raw`, and a click opens the file in the default app.
  - They show under the goal (intake view and Activity), the intake answers ("Files" row), follow-ups, decided approvals, and Timeline rows ("You attached N files with …").
- The design approval shows "Uses: …" per unit from `structure.children[].inputs`.
- Mock: `uploadFile`, `fileUrl`, and `attachments_added` emitted before the message (goal, intake, follow-up, approval, design edit).
- Real-backend check (`sutra --fake`, its own port and SUTRA_HOME): files land in `<ws>/inputs/<stamp>/` with `.annotated.png` and the converted `.md`; thumbnails load through `/files/raw`; a pasted image follows a follow-up; a real `.exe` gets 415 and an oversize file the 20 MB error. The engine sniffs content, so a tiny text-only `.exe` is accepted as text. Follow-ups: an annotated copy shows under its original's name with the pencil badge (chips and "Uses: mockup.png (marked up)"), and a failed file shows its icon, not a broken thumbnail.
- Seen in the mock: one Approve on the design resolves `ap-design` but leaves `design_decided` waiting (this was already so; it needs a second approve).

**Observer (docs/observer.md), UI part.** Done. Checked by build and by screenshots in light and dark: the mock (`p-split`) and the real API (Engine 6dcb738, `sutra --fake` on its own port, with a copy of p-d444fced). No new tests.
- A VSM | Flow switch sits at the top of the canvas (`flow/flow-canvas.tsx`) and is kept in localStorage `sutra.canvas-mode`. The VSM view is unchanged apart from the split badge.
- Flow (`flow/flow-view.tsx`): swim lanes You, S5–S2, then the child units (or Work), with time running down.
  - Each lane has a sticky contribution card (the Haiku line, or the stats alone). Lanes with nothing in view shrink to 112 px.
  - Lane chips: Project shows key steps in every lane; S5…S2 or a unit shows that lane, all steps. "Show all steps" is a toggle.
  - Step boxes show the caption (or the title), red/amber trouble, a Split tag, and a chevron that opens the events inside.
  - SVG connectors are measured from the boxes. Unit lane titles drill in, using the VSM breadcrumbs.
  - The meter reads "Observer $x / $1.00", with Raise cap +$1 when capped.
- A call step opens its role panel in the rail at the new first tab **Summary** (Asked · Did · Decided · Produced, or a pending note). The Flow stays at its level. A code step opens a small event card.
- Ask (`flow/ask.tsx`): "Ask about this agent" in every call panel uses the thread `call:<id>`.
  - The ask bar is docked under the Flow canvas and uses the thread `run`. Answers appear above it, with evidence chips that select the step; cited steps glow (`.flow-glow`).
  - It shows a thinking state, a capped note with Raise cap, and errors (503: "observer isn't available").
- The split badge "split ×N · why?" is on VSM unit nodes and the top bar. It opens `SplitDialog`: the proposal, S4's analysis, S3's verdict and reason, and the 8 factor scores. The unit panel's Splits section uses the same body.
- Live: the `observer` WS frame bumps `observerTick`. `/flow` refetches 700 ms after new events or frames, and at once when the level changes.
- Mock: `model/flow-build.ts` mirrors `steps.py` client-side (lanes, steps, links, trouble, captions, cards). Asks cite trouble steps. `observerSpend()` caps it for screenshots.
- Follow-up (review): lanes share the width. Busy lanes are `minmax(120px, 1fr)` and empty ones `minmax(72px, 0.4fr)`; the canvas scrolls sideways only below those minimums. Step text wraps to 3 lines (all of it on hover), with tags below it.
  - In Flow the right panel hides until something opens in it (a call, a unit, a view) or the "Panel" toggle shows it. At 1440 that fits all 9 chess lanes.
  - Lane cards without a Haiku line show a line from the steps ("5 calls; last: S3 · integrate"). Stats use singular and plural ("1 decision").
- Gotcha: newer Chromium returns a Promise from `scrollIntoView`, so an expression-bodied `useEffect(() => el.scrollIntoView())` crashes React on unmount. Use a block body.

**Packaging (docs/packaging.md), UI part.** Done. Built against the Contracts shapes: Runtime's `/api/version`, `/api/setup` and `/api/update` were not on main yet. Checked by build and by screenshots in light and dark (mock), with no new tests.
- `components/shell/app-status.tsx` fetches all three once per page load into a small shared store. Live mode treats a 404 as "nothing to show", so an older server shows none of this.
- Setup screen: when `setup.ready` is false it covers the app with one calm card. The card says what's missing, lists the server's `steps` (Markdown, so commands show as code), and has "Check again" and "Continue anyway". Continue is remembered for the browser session (`sutra.setup-continue`).
- Update banner: when `update.newer` is true, a slim row sits above the page: "Sutra VSM X is available", the `upgrade_command` in a code box with Copy, "What's new" linking `release_url`, and ✕. Dismissing remembers that version only (`sutra.update-dismissed`).
- The version shows as `v0.1.0` in the sidebar footer, small and muted.
- Mock: `?setup=missing|logout` and `?update=newer` fake the states.

**VSM unit codes.** Done. `model/unit-code.ts` (`unitCode`, `unitLabel`) numbers child units S1.1, S1.2, … in creation order (the fold's `children`, appended on `unit_created`). Nested units extend the code: S1.1.1, and so on. The root has no code.
- Used in: Flow chips (the code, then the name cut short, with the full name on hover); unit lane headers (the code in bold, the name small and grey); step subtitles in unit lanes ("S1.2 · start work"); the code-step card; breadcrumbs (Root › S1.2, then the current unit as "S1.2 Name"); VSM child circles (the code above the name); and the unit and role panel headers.
- Note for the orchestrator: `sutra/api/static`, a gitignored local copy of the packaged UI (17:54), takes priority over `ui/dist` in `find_ui_dir()`. Any server started from this checkout serves that stale UI until it is refreshed or removed.

## Waiting on others (not blocking)

Nothing.

## Questions for the orchestrator

1. ~~Events for editing/removing a queued change request~~: resolved by `change_request_edited` / `change_request_withdrawn`.
2. ~~Run output stream~~: resolved (run events + `run_output` frames).
3. ~~Approval ids~~: resolved (`change_request_id` / `signal_id` on `approval_requested`).
