# VSM thread log

Owns `sutra/vsm/`, `prompts/`, `tests/vsm/`, this file. Scope: BLUEPRINT.md "Thread 3: VSM logic".

## Milestone 1 plan

**S2 as plain code** (`sutra/vsm/s2/`), no runner needed, rebuilt from events so replay works:

| Module | What it does | Enforces or announces (Q37a) |
|---|---|---|
| `graph.py` `DependencyGraph` | operational units as nodes, interfaces as provider→consumer edges; `blocked_on`, `release` on publish, topological order; a new edge that would close a cycle is refused with the cycle path | enforces order |
| `shape.py` | small JSON-schema subset checker (type, properties, required, items, enum, min/max length) so no new dependency is needed | — |
| `registry.py` `InterfaceRegistry` | register `InterfaceSpec`s, publish with shape check (problems listed), content hash per version, change notice to consumers when a published interface changes | enforces shape, announces changes |
| `ownership.py` `FileOwnership` | each operational unit owns its unit folder; extra claims; `can_write(unit, path)`; overlapping claims refused | enforces ownership |
| `board.py` `DecisionBoard` | decisions in force; authorless view for operational units; `decision`-tagged posts queued for the Haiku check | announces only |
| `pubsub.py` `MessageRouter` | topic subscriptions; delivery lists that never include or name the sender | routing |
| `coordinator.py` `Coordinator` | one per viable unit: composes the above, `apply(event)` to rebuild from the log, operations return the new events (`InterfacePublished`, `UnitBlocked/Unblocked`, `S2MessagePosted`, `BoardDecisionPosted`, `ConflictRaised`); `view_for(child)` = what a child may see (inputs/outputs without provider or consumer ids, authorless decisions) | ADR 0002 |

**Prompt templates** (`prompts/<role>.md` for s5, s4, s3, s3_star, s2, leaf): one fixed `system` section per role (F2: never changes for a session's life) plus named `turn:` sections carrying everything that changes, with `{{placeholders}}`. A loader in `sutra/vsm/prompts.py` parses sections and refuses missing or unknown placeholders.

**Tests:** `tests/vsm/` for each module, plus replaying `fixtures/events/split.jsonl` through the coordinator, plus a check that every template renders.

## Done
- Read BLUEPRINT, DESIGN_DECISIONS (Q1–Q65, F1–F5), GLOSSARY, ADRs, cli-facts, `sutra/core`, split fixture.
- **Milestone 1 complete.**
  - `sutra/vsm/s2/`: `shape`, `graph` (cycle refused atomically, with the cycle path), `registry` (shape + path + provider checks, sha256 per version, change notices), `ownership` (unit folders, prefix-safe, overlap refused), `board` (authorless view, `decision` posts produce a `CheckRequest` for the Haiku check), `pubsub` (sender never in or named by a delivery), `coordinator` (rebuilt from events with `apply`, operations return events, `view_for(child)` is the only thing a leaf prompt may be built from). Replays `fixtures/events/split.jsonl` for `u-root` and `u-be`.
  - Interfaces live at `<parent folder>/_interfaces/<interface-id>/…` (`neutral_interface_path`); the provider gets ownership of that path on registration. See question 5.
  - `prompts/_common.md`, `s5.md`, `s4.md`, `s3.md` (includes the fixed 8-factor rubric), `s3_star.md`, `s2.md`, `leaf.md`, `README.md`; loader `sutra/vsm/prompts.py` (system section fixed per session, `turn:` sections per turn, missing placeholder = error).
  - 61 tests in `tests/vsm` (`uv run pytest tests/vsm`).
- **Milestone 2 complete** (149 tests). Wired to core d4cd7a0/851eaa1 (`UnitView`, `UnitRunner`, `ChildIdentityWritten`, `DesignProposed(analysis, contract, structure|None)`, child keys).
  - `drivers/base.py`: render prompt → `UnitRunner.call` → validate `structured` against the document schema plus domain checks; one repair turn in the same session listing the problems, then `DriverError`. Drivers return decision events only.
  - `drivers/intake.py`: `S5Driver` (root UnitCreated → 0–5 questions, straight to identity when none; IntakeAnswered → identity; DesignDecided(edit notes) → redesign; non-root ContractSigned → parent's S5 writes `ChildIdentityWritten`, made to narrow with `enforce_narrowing`, written once). `S4IntakeDriver` (IdentityProposed → AnalysisRecorded). `S3IntakeDriver` (intake AnalysisRecorded → `DesignProposed` with the root contract = S3's goal and criteria + the fixed manifest/usage requirements, and the normalised first structure or None).
  - `drivers/splits.py` `SplitJudgeDriver` (on the proposer's parent): depth cap checked first (reject + limit_exceeded signal, no agent call); else parent's S4 split analysis then S3 rubric verdict; proposal and counter normalised (keys, `child:<title>` refs, neutral interface paths, provides/consumes) and checked (keys, unknown refs, cycles, budget vs the proposer's carve-able budget); an approve of an unusable proposal becomes a reject with Sutra's reason.
  - `rubric.py`: `normalise_proposal`, `check_proposal`, `check_verdict` (all 8 factors exactly once, counter iff counter), `enforce_narrowing` (property-tested over random policies, incl. grandchildren).
  - `drivers/leaf.py` `LeafDriver`: start (ChildIdentityWritten, or the root's ContractSigned when the root works itself), unblocked, rejected split, rework, coordination notice. The prompt's situation (`situation.py`) comes only from the unit's own contract, policy chain and budget plus S2's `ChildView`; tested that sibling ids, titles and authors never appear.
  - `drivers/s2.py` `S2Driver` (Haiku): `decision` posts checked against the decisions in force → ConflictRaised(auto_check); conflicts resolved → ConflictResolved, resolution posted to the board tagged `resolution` (not re-checked), or escalated to S3 when a contract/budget/interface would change.
  - `drivers/s2_code.py` `S2CoordinationDriver` (no LLM): UnitBlocked on registration, UnitUnblocked on publish, change notices on re-publish, routing of `post_to_s2` messages (topic = interface id → that interface's other parties; else every other operational unit), re-posted by the coordinating unit so the sender stays hidden.
  - `drivers.default_drivers()` returns all of them.
  - Smoke-tested (not committed) through the real `Engine` + `FakeRunner`: intake → design approval → root leaf start; and intake → split design → children + interfaces → two child identities → UnitBlocked → both leaves start. No engine errors.

- **Milestone 3 done** (182 tests in `tests/vsm`).
  - `lifecycle.py` (pure): own-S3* pass → unit check + Delivered, its Delivered children get the parent check + Accepted; at the root every unit not yet Final gets the root check + Final. `ready_to_integrate` (all children Delivered or better, one awaiting acceptance, no integration submitted since the last delivery, so it's idempotent and works for change requests where untouched siblings stay Final). `rework_events` (failed parent check, ReworkRouted, back to Working).
  - `drivers/audit.py` `AuditDriver` (S3*, on DeliverableSubmitted): code checks first (submitted paths exist; at the root `output/deliverable.json` via `manifest.py`), then S3* checks every criterion (exactly one result per criterion, `rework_for` only names its own children, `passed` recomputed from the results). The root can't pass with a missing or invalid manifest (forced fail on `root-manifest`). Root pass → Final everywhere + `DeliverableManifestWritten` + run report written + `RunReportWritten`.
  - `drivers/control.py`: `IntegrationDriver` (parent S3 when a child is Delivered; returns `IntegrationReport` → IntegrationCompleted + DeliverableSubmitted), `ReworkDriver` (own audit failed: a leaf reworks itself; a viable unit's S3 routes to the children that own it or fixes the integration itself; S4 advises after 2 failures in a row; a rework arriving from the parent at a viable unit is routed one level further), `ConflictDecisionDriver` (S3 rules on escalated conflicts, with `replaces`, posted to the board).
  - `drivers/followups.py`: `FollowUpDriver` (root S5 classifies; questions answered immediately from `summary.project_summary`; a user override to question is answered once), `ChangeDriver` (ChangeRequestStarted at the root, or ChangeRouted to a viable child: S5 revises identity if the change alters it, S4 impact, S3 `ChangePlan` with one route per part to an existing child (optional extra budget) or a new child; touched units go back to Working; a leaf root routes to itself), `FailureDriver` (root S4 on Failed: cause, failed vs completed units corrected from the tree, suggestions as change requests; report written).
  - `LeafDriver` also handles ChangeRouted (its part of a change) and returns all recipients of an S2 message (Q8 shape; Engine landed it).
  - `summary.py` (facts from the log), `report.py` (`output/run-report.md`: identity, tree with checks and budgets, splits with rubric scores, conflicts, audits and rework, budget, signals, change requests, deliverables), `interfaces.check_interface` (Q10; Runtime already calls it), `ConflictResolved.replaces` used by the coordinator and S2 driver (Q9).
  - Engine smoke runs (throwaway, real `Engine` + `FakeRunner` + `SutraToolHandlers`), no driver errors:
    - one-leaf project: intake → design → work → audit → Final → manifest + report → Ready → question answered → change request approved → routed → reworked → re-audited → Ready, CR completed;
    - split project: two leaves audited → Delivered → root integrates → root audit fails → rework to the owning child → re-audit → re-integrate → root passes → children Accepted → all Final → manifest + report → budgets returned → Ready.

- **Phase 2**
  - **Task 1, scenarios** in `tests/e2e/` for BLUEPRINT scenarios 1, 2, 3, 4 and 7:
    - `scenarios.py`: each scenario has a spec (the intended path in words), a goal text and brief, a small budget, a FakeRunner script and a `check(state)`. The goal texts state the shape of the work outright (part count, split or not, explicit acceptance criteria) so real models take the path.
      - s4 forces the rejection with a cross-links criterion that belongs to the root only. The children have no interface and their contracts exclude it, so the root's audit fails and rework goes down.
      - s3 tells the Practice unit to write the deck first, then call `propose_split`, which makes it a mid-work split to depth 2.
      - s7 sends a question and a change while the root leaf runs.
    - `harness.py`: in-process driver (the real Engine, `default_drivers()`, `FakeRunner`, `SutraToolHandlers`) plus `drive()`, which answers intake, approves, and sends follow-ups when their moment comes.
    - `test_scenarios_fake.py`: in-process runs, each asserted by the scenario's `check`.
    - `test_scenarios_live.py`: the same scenarios through Engine's `live.py` (`sutra --fake` over REST; real CLI with `SUTRA_REAL_CLI=1`). The cost cap is 1.25× the scenario budget unless `SUTRA_E2E_COST_CAP` is set.
    - Status: all five are green both ways. s3 went green once Engine fixed the session race (1f4d42a) and I corrected its interface path to `units/root/u-practice/_interfaces/…` (unit folders are `<parent>/<unit id>`).
  - **Task 2, prompt readiness for real models:**
    - `sutra/vsm/structured.py`:
      - `schema_of` sends the CLI self-contained schemas: `$ref`s inlined and pydantic `title` keywords dropped, about 20–30% smaller, with no reliance on `$defs` support.
      - `answer_of` reads a JSON object out of the reply text when `structured_output` is missing (fenced block first, then the first balanced object). Validation and the repair turn still decide.
    - Leaf turns now carry a small `LeafOutcome` schema (submitted / split_proposed / waiting_for_inputs / needs_more_turns). On `needs_more_turns` the driver sends a `continue` turn, at most 3 (`LEAF_CONTINUES`), so a turn that stops halfway no longer leaves a unit idle with nothing submitted. A missing or unreadable outcome counts as finished, so scripts without one behave as before.
    - Prompts:
      - `_common.md`: only the structured answer is read; put everything in its fields, with no JSON or questions in prose, and state assumptions.
      - `leaf.md`: an "Ending a turn" section and a `continue` turn.
      - `s5 answer_question`: the reply text is the answer the user reads.
      - Removed the unused `s3_star audit_manifest` turn (the root manifest is checked in code plus the `root-manifest` criterion).
    - Route-change rule, enforced in code (`followups.fund_accepted_children`): a route to an existing child that has no budget left (Accepted or Final, so its leftover went back to the parent, or nothing available) always carries `extra_budget`. If S3 leaves it out or empty, the child gets an equal share of what remains after the budgets S3 did ask for, capped at its original contract budget. The route_change prompt now shows each child's state and budget left, and says so.
    - Every decision goes through `decide()` with a schema. The only schema-free turn is `answer_question`, whose free text is the answer.

- **Real-run fix, s1 manifest guessing** (from the orchestrator's first real s1 run):
  - `manifest.py`:
    - `read_manifest` now reports every validation error with its field path and the bad value, for example `items.0.type: Input should be 'web_app', … (got "pdf")`. Before, it kept only pydantic's "N validation errors" header line.
    - `manifest_help()` returns the exact DeliverableManifest JSON schema (from `schema_of`) and a minimal valid example (`EXAMPLE`, built from the model), so it can't drift.
  - `manifest_help()` is appended to every root leaf turn's situation and to the root's integrate turn.
  - The audit evidence for a failed `root-manifest` lists each problem on its own line and points at the schema in the turn message. The rework reason carries it.
  - `_common.md`: `.sutra/` is Sutra's own and off-limits, and everything needed is in the turn messages or from tools.
  - Tests:
    - `tests/vsm/test_manifest.py`;
    - `tests/e2e/test_manifest_rework.py`: a scripted root leaf writes a wrong manifest; the rework reason names each error; the schema and example are in the start and rework turns; the leaf fixes it; Ready.
    - `drive()` gained an `on_tick` hook.

- **Real-run fix, the stall after rework** (real s1: the rework turn ended without `submit_deliverable` and the project sat Running forever). No leaf turn ends in silence now (`drivers/stall.py`):
  - Every leaf turn ends with a marker event written by the job that ran it: `ProgressReported` "Leaf's report: [status] words".
  - `LeafWatchDriver` (role leaf, so it shares the leaf's session lock) wakes on that marker. Its view then holds the turn's tool events and anything the leaf job returned.
    - If the unit owes a deliverable and is waiting on nothing, it sends a `continue` turn that states what's missing ("You haven't called submit_deliverable since …", including the rework reason). "Waiting" means a submission since its latest assignment, a pending split proposal, an S2 block, or a pending approval.
    - After 3 continues it raises an escalation approval for the human, `ap-stuck-<unit>-<seq>`, with the leaf's words. The options are "continue with my note" and "stop this unit".
    - On approval, the human's note comes back as a `guidance` turn, and the continue count restarts. On "stop this unit", Sutra does nothing more.
  - A leaf reporting the new `blocked` outcome is escalated at once.
  - The events decide whether a submission happened; a missing outcome no longer counts as done.
  - LeafDriver's in-turn continue loop is gone; the watcher replaces it.
  - Why the marker and not AgentCallFinished: the leaf job's own events (an escalation) are appended after AgentCallFinished. A job woken by AgentCallFinished could build its view before they were applied (seen in the blocked branch).
  - Tests: `tests/vsm/test_drivers_stall.py` covers every branch: silent turn, needs_more_turns words, the continue limit leading to escalation, blocked, submitted or waiting, guidance and stop. `tests/e2e/test_leaf_stall.py` runs the continue, escalate and blocked branches end to end with FakeRunner to Ready. `drive()` answers escalations with a note.

- **Real-run fix, the output path bug** (real s1 rerun: the leaf wrote `units/root/output/`, but the code checked `<workspace>/output/`, while the S3* LLM said PASSES; 7 identical audits):
  1. **Canonical location:** a unit's output is `<unit folder>/output/`, and the root's is `units/root/output/`.
     - `manifest.read_manifest(workspace, unit_path="units/root")` reads `units/root/output/deliverable.json`.
     - Entry points are relative to the root folder and must lie inside `output/`.
     - Submitted paths resolve against the unit's folder first, then the workspace.
     - The situation's folder line gives the relative and absolute path and says it is the working directory. `manifest_help(root_folder)` gives the absolute manifest path. The leaf, S3 integrate and S3* prompts say paths are relative to the unit's folder.
     - Transitional fallback: when only `<workspace>/output/deliverable.json` exists (Engine's gate test, scenarios 5, 6 and 8, the DemoRunner), it is still read from there, with entry points relative to the workspace. This keeps other threads green. Remove it once their fixtures move.
       - **Runtime: moved.** Scenario 5 writes `units/root/output/` and asserts the published `<workspace>/output/`. `tests/mcp/test_handlers.py`'s `check_manifest` tests use the canonical layout too, including an entry point outside `output/`. Nothing in Runtime depends on the fallback any more. (`sutra/workspace/deliverables.py` reads the published `<workspace>/output/deliverable.json` for the Run button, which is unaffected.)
  2. **Publishing is done by VSM:** on the root's passing audit (Final, and again after every change request, since the root is re-audited), `publish_output` copies `units/root/output/` to `<workspace>/output/` before the manifest event and the run report. The `output/...` entry points then resolve from the workspace, for the Run button and links.
  3. **Runtime `check_manifest`:** no change needed. `read_manifest(workspace)` keeps working, because `unit_path` defaults to `units/root`, and the "not found" message is unchanged.
  4. **S3* is told the code checks:** they come as "FAILED. These are facts from Sutra's code checks…". Missing submitted paths and manifest problems are now authoritative: the audit fails whatever the LLM says, and its summary leads with "Sutra's code checks failed (files <fingerprint>): …".
  5. **Waste guard:** if a resubmission's files (submitted paths plus the manifest at the root) are byte-identical to the last audit's, which failed a code check, the LLM audit is skipped. The result is reused with "unchanged since last audit: <problems>".
  6. `manifest_help` now ends with "Call the check_manifest tool and fix every problem it reports before you call submit_deliverable."
  7. Single-line commands (matching Engine 9314162): `read_manifest`, and therefore `check_manifest` and the root audit, reports "<run_command|serve_command|setup_steps.N> of '<item>' must be a single line; put each step in setup_steps". Windows cmd.exe stops at the first newline. A trailing newline alone is fine. `manifest_help` states the rule.
  - Tests: `test_drivers_audit_control.py` covers code checks told and authoritative, the reuse guard, the canonical location published on pass, and entry points inside output. `test_manifest.py` covers the root folder winning over the transitional location. The e2e scenarios now use the canonical layout and assert the published `<workspace>/output/`.

- **Real-run fix, the s2-webapp criterion loop** (real s2 failed out of budget at $1.16: root S3 gave the frontend a criterion, fe-a3, that needed a live browser run against the backend. The frontend failed audit 9 times on it with unchanged files. Each round the leaf said it was blocked, a human was asked, answered "continue" with an empty note, and the same thing ran again):
  1. **Criteria a unit can check itself.** The S3 system prompt now says an operational unit's criteria must be checkable inside that unit with its own files and tools, and that joint or end-to-end checks belong to the parent's own criteria. It gives frontend and backend examples.
     - Code check `rubric.joint_criteria` flags a child criterion that names a sibling (key or title), or says "live", "end-to-end", "<backend/server/api> running" or "against the backend". A unit's own server running isn't flagged.
     - It is **advice**: `BaseDriver.decide(advise=...)` asks for one repair turn and never fails the decision, so S3 may keep its answer. It is wired into first_structure, judge_split counter-proposals (plus a note on the leaf's own proposal) and route_change new children.
  2. **The parent renegotiates** (`drivers/review.py`, `ContractReviewDriver`, role S3 on the unit's parent, turn `review_criterion`, decision model `CriterionReview`).
     - **Request:** `ProgressReported` "Contract review requested: [criterion] why" on the unit. It is sent when:
       - the same criterion failed the unit's last two audits (since its contract was last signed or reviewed);
       - the leaf reports blocked, or ran out of continue turns;
       - a human answered "continue" with an empty note.
     - **revise:** `ContractSigned` for the child with the criterion rewritten or waived (new contract id `<id>~rN`, note added). If a parent criterion is given, `ContractSigned` for the parent with the joint check appended (unique id). Then the child's last submission is re-submitted, so S3* audits it under the new contract. If it never submitted, it gets a rework instead.
     - **guide:** `ReworkRouted` parent→child with the guidance, and the child goes back to Working.
     - **escalate:** the stuck escalation for the child (`ap-stuck-<child>-…`), so the human's note comes back as a guidance turn.
     - Every decision is recorded as `ProgressReported` "Contract reviewed by the parent: [decision] reason". After `MAX_REVIEWS` (2) reviews, or at the root (no parent), the human is asked directly.
     - The stall watcher treats a pending review as waiting. Shared escalation helpers moved to `drivers/escalation.py`.
  3. **"Continue" with an empty note** on a child's stuck escalation never reruns the leaf unchanged. It requests the parent's review instead. At the root the guidance turn runs as before.
  4. **Waste guard extended:** every failed audit summary now ends with "Sutra audited files and contract <key>". The key hashes the submitted files (plus the manifest at the root) and the contract's acceptance criteria.
     - A resubmission with the same key reuses that failed result without an S3* call: "Resubmitted unchanged (same files, same contract), so the last audit stands: …".
     - This now applies to any failed audit at a leaf. At a viable unit it applies only to code-check failures, because a child's rework can matter even when the integrated files look the same; Engine's gate rework test and scenario 4 rely on that.
     - A reused failure counts as the second failure of the criterion, so it goes straight to the parent's review. A revised contract changes the key, so the same files get a real audit.
     - The code-failure summary prefix is now "Sutra's code checks failed: …"; the fingerprint moved to the trailer.
  5. **Smaller child identity:** the turn gets only the parent's identity statement (no TASCOI), a one-line "what it inherits" (rule and prohibition counts, connectors, outbound approval) and the child's contract. Parent rules and prohibitions are inherited in code (`enforce_narrowing`), as before.
     - The real run's cost was mostly cache creation for the resumed S5 session (12.4k tokens: Claude Code's own system prompt plus the intake turns). The prompt itself was about 1.1k tokens, so the saving is modest. A fresh session for child identities would save more (see Q17).
  - Also done:
    - Runtime's sandbox line ("Write only inside your folder; temporary files in scratch/; read anything in the workspace") is in the leaf (plus "and the interface folders you provide"), S3* and S3 integrate prompts.
    - The transitional `<workspace>/output/deliverable.json` fallback is removed, as Engine asked. The full suite is green without it.
  - Tests:
    - `tests/vsm/test_drivers_review.py`: joint criteria; advice heard once and kept; reuse after a judged failure until the contract changes; a viable unit audited again; the same criterion twice goes to the parent (different criteria and the root keep reworking); revise / waive / guide / escalate; repair of an unknown criterion; the review limit.
    - `test_drivers_stall.py`: blocked and continues go to the parent, the root to a human, an empty note goes to the parent.
    - **e2e** `tests/e2e/test_criterion_renegotiation.py` replays the s2 loop with FakeRunner in two branches, `identical` and `blocked` + empty-note continue. Both end Ready with the frontend's criterion rewritten and `root-e2e` in the root contract, with exactly two frontend S3* audits.

- **Q17 applied (core 2e0d1bf) and the signal add-on:**
  - Review markers replaced by the core events:
    - `ContractReviewRequested(unit=child, parent_unit_id, criterion_id, trigger, reason)`, where trigger is repeated_failure (ReworkDriver), leaf_blocked / continues_exhausted / empty_note (stall.py);
    - `ContractReviewed(unit=child, parent_unit_id, request_seq, decision, notes)`.
    - `ContractReviewDriver` triggers on `contract_review_requested` and targets `parent_unit_id`. Reviews are counted from `ContractReviewed`.
  - Child identity turns set `AgentTurn.ephemeral=True`. `decide(ephemeral=True)` makes the repair turn ephemeral too, and the repair prompt restates the original request, since a one-off session has no memory of it.
  - **No repeated signals** (`sutra/vsm/signals.py`, `redundant_signal(events, unit_id, trigger, now) -> reason | None`). For Runtime's `raise_signal` handler to call before appending, and for Engine's detector if wanted. A signal is redundant when:
    - one for the same (unit, trigger) is pending;
    - the human decided one in the last 10 min and nothing changed materially: no new failing criterion (repeated_audit_failure) and the budget not below 5%;
    - it is repeated_audit_failure from a unit with a parent whose 2 contract reviews aren't used up (the parent renegotiates first; the reason tells the leaf to report "blocked").
    - Under 5% budget left always goes through.
  - `_common.md` says Sutra declines repeats and that an operational unit's repeated audit failures go to its parent first. The leaf is told to report "blocked" rather than raise a signal for a criterion it can't meet.
  - **Asked of Runtime (via the orchestrator):** in `_t_raise_signal`, call `redundant_signal(await self.store.read(ctx.project_id), ctx.unit_id, data.trigger, utc_now())`. If it returns a reason, return `{"ok": false, "declined": reason}` without appending.
  - Tests: `tests/vsm/test_signals.py` (pending, the window and a new criterion, the low-budget override, the parent first, the root); the ephemeral child identity in `test_drivers_review.py`. The review and e2e tests use the new events (trigger and decision sequence, `request_seq` points at the request).

- **Process kills (orchestrator asked, after the real s2 run and the demo server died at about 15:35 UTC):** VSM killed nothing.
  - This session's commands were only pytest, git, uv and Python scripts that read files. There was no kill, taskkill, pkill or Stop-Process, by name, by filter or by PID; I checked the full session transcript.
  - VSM's code and tests contain no process-killing code (grep of `sutra/vsm`, `tests/vsm` and VSM's `tests/e2e` files).
  - The only kill on VSM's test paths is Engine's `tests/e2e/live.py` `SutraServer.kill()`, which `taskkill /F /T /PID`s the server it started. My full-suite runs (e.g. about 15:23 UTC) exercised it through `test_scenarios_live[fake-*]` and scenarios 5, 6 and 8.
  - Rule from now on: kill only process trees I started, by PID, never by name or a broad filter.

- **Real s2 attempt 3 fixes** (failed on budget at $1.77. Both children passed first time and the app ran; then the root audit failed 7 times on the manifest with unchanged bytes):
  1. **Stale built-in criteria.** `root-manifest` / `root-usage` now follow manifest.py:
     - entry points are relative to the root unit's folder, inside output/;
     - commands run from the folder that contains output/;
     - `<workspace>/output/` appears only after the root passes;
     - the check says Sutra's manifest checks (= check_manifest) are authoritative on schema and path form.
     - New `manifest.MANIFEST_RULE` paragraph. The root S3* audit gets it plus "don't fail any criterion over the manifest's format or path form when Sutra found no manifest problem; check that it works" (`{{manifest_rule}}`, empty for other audits).
     - `manifest_help`'s schema no longer shows core's stale `entry_point` description, "Path relative to the workspace".
  2. **Root criteria with manifest fields that don't exist.** R8 came from root S3's first_structure (not S5). The design turn now carries MANIFEST_RULE (in the root requirements text).
     - `rubric.manifest_field_problems` is a hard check in first_structure: a root criterion that mentions the manifest and requires cwd / workdir / working directory, or a `<snake_case> field` outside the schema, gets a repair turn.
  3. **No re-auditing identical work.** The waste-guard key now also covers, at a viable unit, its children's latest deliveries ("the same work" = same files, same contract, nothing new from below). Any failed audit is reused for the same key, so a re-integration with nothing new is never audited again. A child's rework still gets a real audit (Engine's gate tests and scenario 4 unchanged).
     - A reused failure is never looped:
       - at the root it is held (`drivers/hold.py`, `amend_or_hold`);
       - at a non-root viable unit it goes to the parent's review;
       - at a leaf it counts toward the repeated criterion (review).
     - The S4 audit-failure advice is now ephemeral; it cost $0.11–0.24 per call on its growing session.
  4. **Human-approved amendments are applied** (the root has no parent).
     - Held root: S3 turn `amend_criteria`. If it proposes revise, an escalation `ap-amend-<unit>-<seq>` asks the human to approve that concrete amendment. It shows old and new criterion and the reason; the amendment is carried in `tool_input`; options are "accept the amendment" / "reject the amendment and keep the criterion".
     - Otherwise, or once an amendment was tried under this contract, the stuck escalation goes to the human. While any approval for the unit is pending, it waits.
     - `HoldDriver` applies the answer:
       - Accepted (approved with an empty choice counts): `ContractReviewed(revise, parent_unit_id = the root itself)`, the root's `ContractSigned`, and the last submission resubmitted, so it is audited once under the amended contract.
       - Rejected: `ContractReviewed(guide)`, and the unit reworks with the human's note (a viable unit integrates again; a leaf gets a rework).
       - A stuck escalation answered "continue" on a viable unit integrates again with the note.
     - The S3 integrate prompt says not to call submit_deliverable (Sutra submits) and not to ask about criteria wording with request_approval.
  - Tests: `tests/vsm/test_drivers_hold.py` (all four items) and the updated viable-key test in `test_drivers_review.py`. The e2e `tests/e2e/test_root_hold.py` replays the loop: one failure, then identical re-integration reused, held, amendment approved, re-signed, audited once more, Ready, with exactly 2 S3* root audits and no S4 advice.
  - For the orchestrator:
    - core `DeliverableItem.entry_point` still says "Path relative to the workspace"; it should say "relative to the root unit's folder, starting with output/".
    - The root's S3 integrate turn called `submit_deliverable` itself as well as Sutra submitting (two submissions per integration in the run). Consider dropping `submit_deliverable` from S3's `ROLE_TOOLS`.
    - The pending amendment rides in `ApprovalRequested.tool_input`. A dedicated field (e.g. `proposal`) would be cleaner if the UI should render it.

- **Real s3 run 1: the escalation loop.** Practice was blocked (propose_split raised an exception; sent to Runtime). Root S3's review escalated, and the approver answered "continue" with an empty note. That requested another review; once the review limit was hit, `request_review` escalated directly with no LLM call. Result: 580 approval pairs in 3 minutes. Fix in `stall.py`:
  - An empty-note "continue" moves things on **once** (a contract review, or at the root / for a platform fault a guidance turn).
  - If an earlier stuck escalation of the unit was also answered with an empty note and nothing has changed for the unit since, the unit is **held**: `ProgressReported` "Held: … waits for a human note or a stop", said once, nothing raised.
    - "Changed" means a delivery, a contract, an unblock, a split decision, a rework or change routed to it, an S2 message to it, or a new child.
    - Review events, escalations and leaf turn markers don't count.
  - **Platform faults:** a leaf that reports blocked because one of Sutra's tools failed (e.g. "propose_split fails with an exception") gets an escalation titled "<unit>: a Sutra tool failed", saying it is a fault in Sutra, not the contract. No contract review. An empty "continue" on it retries the leaf once; then the hold rule applies. The review prompt also says a tool failure is a platform fault, never a reason to revise the contract.
  - `escalate(..., heading=)` overrides the approval title.
  - Tests: `test_drivers_stall.py` (same empty answer, then held and said once; a change re-arms it; the platform fault). The e2e `tests/e2e/test_no_escalation_loop.py` replays the run with an approver that always answers empty: 2 escalations, 2 answers, reviews [leaf_blocked, empty_note], one hold, then quiet, nothing pending.
  - Note: once held there is no open approval to answer. The human moves it on with a follow-up (a change routed to the unit) or by stopping the project.
- **Explicit hold (core a941f96: `UnitHeld` / `UnitReleased`).** The hold is now machine-readable:
  - `hold()` emits `UnitHeld(reason="\"<unit>\" can't go on without you: <leaf's last words>", needs="note_or_stop")` instead of the progress text. It is emitted once while held: `is_held(history, unit)` is true from a `UnitHeld` until a `UnitReleased`.
  - `UnitReleased(by="note")` (from Engine's `POST .../units/{uid}/note`): LeafWatch runs one "human guidance" turn with the note, which counts as a change for the hold rule. `by="stop"` does nothing more.
  - **Auto-release on new work:** `HoldReleaseDriver` (S2, code only) emits `UnitReleased(by="new_work")` when a change event reaches a held unit (a delivery, a contract, an unblock, a split decision, a child identity, a new child, a rework or change routed to it, an S2 message to it).
  - `waiting_on` says "held for a human note".
  - Tests: `test_drivers_stall.py` (UnitHeld once; note, stop, new-work release). The e2e `test_no_escalation_loop.py` now asserts one `unit_held` and quiet, then appends `UnitReleased(by="note")`; the guidance turn fixes the page and the project reaches Ready.
- **Real s3 run 2: "Out of budget: Root (no turns left)", $0.82 of $4 spent.** The split worked. Practice's integration then failed audit five times on P3, "propose_split is called once, with exactly two children…". The split had happened, but S3* can't read Sutra's records. Two reviews answered guide ("make the files match"), and the root ran out of turns.
  1. **Process criteria:**
     - `rubric.process_criteria` flags criteria about Sutra actions: a Sutra tool called or used, "reports progress", Sutra's or the parent's records or approval.
     - It is a hard check (repair turn) in first_structure (root and children), in a judge_split counter-proposal and in a review's revised_criterion. It is advice on a leaf's own proposal and on route_change new children.
     - S3*'s audit gets "What Sutra recorded about this unit's actions" (`facts.sutra_facts`): propose_split calls with children, kept work and justification; the split verdict; children created; interfaces registered and published; report_progress calls. The system prompt says to judge such criteria from these facts, never "could not verify".
     - The s3 prompt's criteria rule now has an example.
  2. **First review revises what can't be seen:**
     - The review prompt gets the same facts.
     - If the auditor's evidence says it couldn't see the evidence (`review.unverifiable`: "could not verify", "off-limits", "relayed claim"…), or the criterion is a Sutra action, a guide answer gets advice to revise or waive.
     - A guide kept after that advice becomes an escalation, never guidance back to the unit.
     - A model that leaked a field into a string as tool markup (`…</reason>\n<parameter name="revised_criterion">{…}`; review 195 waived P3 that way) is salvaged in `structured.answer_of`.
  3. **Turns:**
     - S4's audit-failures advice is reused until a fresh (not reused) audit (`control.earlier_advice`). In the run, S4 was asked three times, 18 turns, $0.17.
     - S4 is told to answer without reading files.
     - route_rework is ephemeral and told the same; one call took 7 turns on the resumed S3 session.
     - First structure hears (advice) when the children's budgets leave the splitting unit fewer than max(25, 15%) turns or under 15% of the cost. In the run the children took 200 of the root's 221 turns, and the root's own identity, reviews and 13-turn integration needed more.
  - Tests: `tests/vsm/test_process_criteria.py`.
  - Note: the run's DB under pytest-of-Parth/pytest-1085 was deleted by pytest's tmp retention when I ran the suite (it keeps the last 3 basetemps). I now run the suite with `--basetemp` in my scratchpad.
- **Real s3 run 3: Ready ($0.41, 5.5 min, every audit passed first time). One race in the test:** `_ready_and_final` read output/run-report.md right after Ready and found no "**Status:** ready".
  - The root's passing audit already writes "ready" before Ready (events 156 → 159 in the run).
  - But `ReportDriver` rewrote the file in place at 160 (truncate, then write) as Ready was observed.
  - `report.write_atomic`: temp file + `os.replace` (retries briefly while a Windows reader holds the file); an identical report isn't rewritten.
  - Tests: `tests/vsm/test_report_write.py` (a concurrent reader never sees a partial report).
- **Real s4-rejection: correct behaviour, the check failed on the id.** The real root S3 named the cross-links criterion "r2", not "c-links".
  - `_check_s4` now finds it by what it says ("link"/"href" plus about.html/menu.html) in the root contract signed before the first root audit. It asserts that criterion failed, that rework after it went only to the page units, and that the last root audit passed.
  - s1 and s2 now accept the expected manifest item anywhere in the list, not only first.
  - Checked by replaying the kept real runs through the checks: s4a passes `_check_s4`, s3c passes `_check_s3`. The fake scripts keep their ids.
- **Real s5 (permission): the leaf waited for an approval nobody gives in advance.** It read "outbound or irreversible actions: ask the human first; wait for the answer" as "wait until someone approves". It never ran the curl, so the permission prompt never fired. Two empty "continue" answers, then held.
  - **The rule, wherever the policy reaches the leaf:** `render.OUTBOUND_RULE` is "just run the command. Sutra pauses it and asks the human for you; … Never wait for, or ask for, approval yourself, and never report blocked or waiting on approval". It is in `leaf.md`'s system prompt and the new `approval` turn; `render.policy` now says "the human approves each one when you run it (just run it: Sutra asks them for you)".
  - **Stall handling:** `stall.awaiting_approval(words)` detects "waiting/blocked/needs … approval/permission".
    - A leaf turn ending that way gets one "approval guidance" turn with the rule, not a continue, contract review or escalation; a blocked report raises no review before that correction.
    - An empty "continue" on a stuck escalation about approval runs the correction (up to two per unit) before the hold logic.
  - **S3 criteria:** "the human approved…", "approved by the human", "human-approved" are process criteria now (the run's contract had "ra-2: the first POST ran only after the human approved that exact outbound action").
  - Tests: `tests/e2e/test_approval_wait.py` (replay: waiting, then blocked; each corrected once, then Ready with no escalation, review or hold), plus unit tests in `test_drivers_stall.py`.
- **Real s8: the first structure failed on interfaces with no consumers.** Each child's file for the root was modelled as an interface ("poem-file", "facts-file"); the repair turn kept them, so DriverFailed and the project stalled.
  - **Harmless slips are now fixed in `normalise_proposal`** (with notes in `fixes=`):
    - consumers that are the provider, repeated or unknown are dropped;
    - an interface left with no consumers is dropped ("an output for the parent is the child's deliverable");
    - a repeated interface id gets a suffix;
    - with `available` (the first structure only), over-budget children are scaled down so they leave the unit its own share.
  - **Still hard:** an unknown provider, cycles, a child without criteria, fewer than two children, process criteria and manifest field problems.
  - **Where the fixes show:** in the first structure, the fixes go into the design's analysis notes ("Sutra fixed in the structure: …"). For a leaf's split proposal they go into S3's judge notes. Budgets aren't scaled there, because the engine applies an approved proposal as the leaf sent it.
  - The s3 prompt says an interface joins children.
  - Tests: `tests/vsm/test_structure_fixes.py` (the s8 case passes with no repair turn). `test_drivers_intake` over-budget now expects scaling, not a repair.
- **Real s4 rerun (s34d): a child criterion contradicted the root's, and the loop burnt the root's turns.** The menu unit's m3 ("no link or src to external files") forbade the link the root's r2 needed. The menu auditor failed the link the root's rework asked for, so the leaf removed it, twice. The root's integrate also held back output/ and the manifest "because r2 is blocked", so every root audit led with the missing manifest.
  - **The first structure** (`rubric.cross_reference_conflicts`): a parent criterion that makes one child's file reference a sibling's file (both named in the children's goals), plus a child criterion forbidding references without naming that file, gets advice and one repair turn. It is advice, not a hard rule, because the detection reads words. It also applies to a judged split and its counter-proposal, using the proposer's contract. The s3 prompt has the rule.
  - **At run time** (`review.rework_conflict`): it fires on the first audit since the parent's rework, when a criterion that passed before the rework now fails and its evidence names a file or `code` that the rework asked for and that neither the criterion nor the unit's own files mention. The parent's contract review is then requested at once (reason starts with `REWORK_CONFLICT`); the leaf isn't reworked. The review is pushed from guide to revise, and if it still guides, a human decides. A revise re-audits the submission that has the change. Any other self-rework after a parent rework now says "keep what it asked for".
  - **Integration:** the integrate prompt says to always assemble output/ and the manifest, even with a criterion unmet, and not to re-check the children's work. At the root, a missing or invalid manifest after integrate gets advice (one repair turn, never a failure; skipped when the unit's folder doesn't exist). The audit summary now puts the criteria first and Sutra's code checks after.
  - Tests: `tests/vsm/test_rework_conflict.py`, which replays the real log up to event 99 (`tests/vsm/data/s34d_to_99.jsonl`, workspace path redacted).
- **Intake redesign (docs/intake-redesign.md), the VSM part.** Shapes agreed with Engine (9b86652, 13c0ebe):
  - VSM's in core: `UserStructure {stated, split, count, units[UserUnit{title, goal}], sub_splits{title → [UserUnit]}, quote}` on `IdentityStatement.user_structure`, plus `IdentityStatement.summary`, `IntakeQuestion.options/default`, `AcceptanceCriterion.title` and `AuditResult.headline`.
  - Engine's: `DesignWarning`/`QuickFix` on `DesignProposed.warnings`; `DesignDecided.structure/budget/sutra_decides`; `StructureWritten`.
  - **S5:** asks card questions (2–4 options and a default) and writes a one-sentence `summary`, which code fills from the statement if empty. It extracts `user_structure` from the goal, the answers, the notes and the redesign notes. A skipped answer renders as the default.
  - **Root S3 `first_structure`:** gets the raw goal, the brief, the Q&A, the notes, the redesign notes and the user's structure. A stated structure is binding and overrides the rubric. A departure gets one repair turn and, if it's still there, a `differs` warning. `sutra_decides` lifts the binding. Every criterion gets a `title` (the model's, else the description's first sentence).
  - **Warnings** (`sutra/vsm/feasibility.py`): `too_few_units`, `too_deep`, `budget_per_unit` (under $1 or 50 turns per unit), `differs` and `scaled`, each with quick fixes (raise_budget with a new total, use_units, sutra_decides).
  - **`StructureDriver`:** on `DesignDecided(approved, structure.split)`, root S3 writes contracts for exactly the user's units (their titles and goals win) and answers with `StructureWritten`.
  - **Deeper levels:** a child the user said to split gets a policy rule ("The user asked for this split: … call propose_split with exactly …"). Its parent approves a matching proposal with no model call.
  - **Short first:** a "write short for people" rule in `_common.md`. Audit summaries open with a short line. Rework reasons start with a one-line title (S3's `ReworkAssignment.title`, or the audit headline).
  - Tests: `tests/vsm/test_intake_redesign.py`.
- **Attachments (docs/attachments.md), the VSM part.** `sutra/vsm/attachments.py` reads `attachments_added` (by its type; `UnitView.attachments` when present).
  - **Who reads the files:** `BaseDriver.act/decide(attached=…)` appends the files sent with the message the turn answers. Paths are absolute, because agents run in their unit folder. An annotated image comes first ("look at this one first"), then any conversions and notes. The receiving roles: S5 intake questions and identity (all files so far), S5 follow-up classify and answer (`follow-up:<id>`), and the leaf guidance turns for a held note and for an approval answer (`approval:<id>`, else the files recorded between the request and the answer).
  - **Safety net:** every agent turn ends with one line naming every project attachment.
  - **S3 assigns files:** `ProposedChild.inputs` and `Contract.inputs` (core, defaulted). first_structure and write_structure get the attachment list, and a system rule covers counters and route_change. Unknown paths are dropped with a note. `DesignProposed.structure.children[].inputs` is the approval's "Uses:" line.
  - **The worker's situation** lists its contract inputs as absolute paths. It falls back to the creating proposal's inputs until Engine copies `child.inputs` into the contract (orchestrator/splits.py).

## From Engine
- **Contract reviews and ephemeral turns (core 2e0d1bf):**
  - **Ephemeral turns:** `AgentTurn.ephemeral=True` runs in a fresh one-off session with a new random id. It is never resumed (a retry starts another one), never recorded as the (unit, role) session, and takes no session lock. The unit pays for it. Your child-identity turns and their ephemeral repairs get this as they are.
  - **Reviews in the projection:** `ProjectState.contract_review_requests[child]`, `contract_reviews[child]`, `reviews_of(child)` and `review_pending(child)`. A review is pending when the latest request has no `ContractReviewed` with its `request_seq`.
  - **UnitView:** I haven't added reviews to it, because `review.py` counts from `view.history` and works as it is. If you'd rather read counts from the view (e.g. `child_reviews: dict[child, int]`), say so here. UnitView is in core, so the orchestrator would add the field and I'd fill it in.
  - **Your `redundant_signal`:** I'll use it in the engine's repeated_audit_failure detector once `sutra/vsm/signals.py` is committed.
- **(Done: fallback removed with the s2 fix.)** **Engine's writers use the canonical layout (engine commit after 2ad1433), so the transitional fallback can go.** The DemoRunner (`sutra --fake`), the gate e2e (`tests/orchestrator/test_gate_e2e.py`) and scenarios 6 and 8 now write the root's output, `deliverable.json` included, to `units/root/output/`. Entry points are relative to the root's folder (`output/...`). Nothing of Engine's writes `<workspace>/output/deliverable.json` any more. The demo and gate tests assert the published `<workspace>/output/` copy. Engine's suites and the full suite pass with the fallback still in place. Please rerun them after you remove it.
- Thanks for the single-line command rule in `read_manifest` (item 7 above): the run route keeps its 409 as a safety net.

- **Real s1 passed** after 2ad1433 ($0.13, 1m39s, one audit, no rework). Follow-up fix for the run report's status line, which said "running" because the report was written before ProjectStatusChanged(ready):
  - The root's passing audit writes it with status `ready`; the engine records Ready right after the root goes Final.
  - The new code-only `ReportDriver` (`drivers/report_driver.py`) rewrites the report on every ProjectStatusChanged(ready), so it stays true after change requests too.
  - Failure reports already show `failed (<reason>)`, because FailureDriver runs after the Failed status (now asserted).
  - Tests: unit tests for all three cases, and every e2e scenario check asserts "**Status:** ready".

- **(Done: in the leaf, S3* and S3 integrate prompts.)** **From Runtime (sandbox, 2026-12-16):** the hook now allows reads anywhere except `.sutra/` and credential stores. Writes are allowed only in the unit's folder plus the `_interfaces/<id>/` folders it provides (`docs/sandbox.md`). Please add one line to the leaf and S3* prompts (and S3 integrate): "Write only inside your folder; put temporary files in scratch/ inside it. You may read anything else in the workspace, including interface files, and run any installed tool." The CLI's own scratchpad (`...\Temp\claude\...\scratchpad`) is blocked for writes, and models used it in the real run.

- **From Runtime (processes, 2026-12-16):** everything a turn starts is now killed when the turn ends (Job Object), so units never need to clean up servers from earlier turns. The sandbox blocks killing processes by name, port or pattern (`Stop-Process -Name`, `Get-NetTCPConnection ... | Stop-Process`, `pkill`, `taskkill /IM`; see docs/sandbox.md). Please add to the leaf and S3* prompts: "A server you start stops when your turn ends; start it again in the turn that tests it. Stop only a process you started, by its PID (Stop-Process -Id $p.Id, kill $!). Never stop processes by name, port or pattern." Also: "Prefer a free port (e.g. 0, or check first) over taking over a busy one."

## In progress
- Waiting for real transcripts from the orchestrator to tune the prompts.

## Blocked on
- Nothing.

## Questions for the orchestrator
- (s34d) `ContractReviewRequested.trigger` has no value for "the unit's own audit failed what its parent's rework asked for"; VSM sends `repeated_failure` with a reason starting with `REWORK_CONFLICT`. A `rework_conflict` trigger in core would make it explicit; nothing else depends on it.
Q1–Q14 answered: Q12 handed to Engine; Q13 and Q14 deferred to FUTURE_FEATURES.md (acceptable for v1).
15. **(Fixed by Engine in 1f4d42a.) Engine session race:** `EngineUnitRunner` decides `resume` from `state.sessions` before the previous call's AgentCallFinished is applied, so two back-to-back jobs for one (unit, role) can both start the session fresh ("Session ID … already in use"). The real CLI fails the same way. Scenario 3 (two S5 child identities after a mid-work split) hits it. Suggested fix: `wait_applied` after appending AgentCallFinished. Also consider keying the session lock by the role actually called.
16. **New MCP tool spec for Runtime: `check_manifest`** (so a unit can validate the manifest before it submits):
    - Roles: `leaf` and `s3`. Add it to `ROLE_TOOLS` in `sutra/core/tools.py`; S3 writes the manifest in the root's integrate turn.
    - Input: `{}`. The path is always `output/deliverable.json` in the project workspace.
    - Behaviour: call `sutra.vsm.manifest.read_manifest(workspace)` and return `{"ok": bool, "problems": [str, ...]}`, the same checks and messages the root audit uses (schema errors with field paths, missing entry points). Read-only, so no event and no permission prompt.
    - **Runtime: landed.** `check_manifest` is in `ROLE_TOOLS` for leaf and s3 and returns `{"ok", "problems"}` from `read_manifest`. If VSM can't be imported, or the project has no workspace, it returns `ok: false` with the reason. You can add the `manifest_help()` line now.
    - Once it exists, VSM adds one line to `manifest_help()`: "Call check_manifest and fix every problem before submit_deliverable."
17. **(Decided: core 2e0d1bf, applied.)** **A core event for contract reviews?** The review request and decision are `ProgressReported` markers with fixed prefixes ("Contract review requested: [criterion] …", "Contract reviewed by the parent: [decision] …"), and a revision is a second `ContractSigned` for an existing unit (the projection just replaces the contract). Dedicated events (`ContractReviewRequested(unit, criterion_id, why)`, `ContractReviewed(unit, decision, reason)`) would let the UI show them properly and the engine count them. Also, for cost: child identities run on the parent's resumed S5 session and pay cache creation for its whole history (12.4k tokens, about $0.11 each in the s2 run). A fresh, non-resumed session per child identity would cost less. That is Engine's call (the session is keyed per unit and role).
