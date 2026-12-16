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

## In progress
- Idle until Engine's gate e2e is green; the orchestrator routes any VSM bugs back here.

## Blocked on
- Nothing.

## Questions for the orchestrator
Q1–Q14 answered: Q12 handed to Engine; Q13 and Q14 deferred to FUTURE_FEATURES.md (acceptable for v1). Nothing open.

For reference:

12. **Engine's gate test needs audit steps now (FYI for Engine).** `tests/orchestrator/test_gate_e2e.py::test_gate_intake_design_split_and_leaf_work` fails since M3: its FakeRunner script has no `audit` steps, and S3* now audits every DeliverableSubmitted (`NoScriptedStep … role=s3*`), which the test reports as driver errors. The two xfail gate tests can now be enabled. Script shapes that work: S3* answers purpose `audit` with an `AuditResult` (one result per contract criterion; root criteria are the contract's own plus `root-manifest`, `root-usage`); parent S3 answers `integrate` with `{"summary", "paths"}`; `route rework` with `{"fix_here": false, "assignments": [{"unit_id", "reason"}]}`; leaves answer `rework` / `change request` turns (with a `submit_deliverable` tool call). The root audit also needs a valid `output/deliverable.json` in the workspace. Ask VSM for the smoke scripts (smoke3/smoke4: one-leaf and split+rework runs on the real Engine) if useful.
13. **S5 escalation rulings (Q21.4) have no trigger.** There's no event for "S3 and S4 disagree"; the `settle_escalation` prompt and `Ruling` schema exist, but nothing wakes S5 for it. Proposal for later: leave it to Phase 2 (if real transcripts show S3/S4 deadlocks, add an `EscalationRaised` event); until then a deadlock reaches the human only through the agent's own `raise_signal`.
14. **Contract changes from conflict rulings.** When S3 rules that an interface or contract must change, the ruling is recorded and posted to the board, but no new `ContractSigned`/`InterfaceRegistered` is emitted (changing a signed contract mid-work wasn't specified). Fine for v1, or should S3 re-sign the affected contracts?

Answered: 8–11 (fan-out, `replaces`, `check_interface`, split hand-off).

(Older:)
Q1–Q7 answered (0e7898c, d4cd7a0, 851eaa1).

8. **One event, several units (Engine).** `target_unit` returns one unit, but a routed `S2MessagePosted` has several recipients, each of which needs a leaf turn. Proposal: let `target_unit` return `str | list[str] | None` (one job per unit). Until then `LeafDriver` wakes only the first recipient.
9. **Superseded board decisions.** When S2 settles a conflict (for example "integer paise everywhere" replaces "float rupees"), the replaced decisions stay on the board after replay because no event records the withdrawal. Proposal: `ConflictResolved.replaces: list[str] = []` (decision ids no longer in force); the engine's board projection and my coordinator drop them.
10. **Interface shape check in the MCP server (Runtime).** `SutraToolHandlers.interface_validator` can use VSM's registry check: `Coordinator.from_events(project_id, parent_id, history).registry.check(interface_id, path, content)` returns the problems (path must be the contracted one, file must exist, JSON must match `shape`). Happy to wrap it as one function if Runtime wants.
11. **Who does what at a split (FYI, as built):** the leaf calls `propose_split` (tool → SplitProposed); VSM's `SplitJudgeDriver` on the parent emits AnalysisRecorded + SplitDecided; Engine applies it (kind, units, budgets, contracts, interfaces); VSM's parent S5 writes each ChildIdentityWritten (triggered by the child's ContractSigned, so the contract is known); VSM's S2CoordinationDriver emits UnitBlocked for waiting consumers; the leaf starts on ChildIdentityWritten.

Earlier questions (kept for reference):
1. **Shape of `context` in `RoleDriver.handle`.** What the drivers need, per unit: the `Project` (id, goal, workspace, status); the `Unit`; its signed `Contract`; its effective policy chain (organisation policy, goal brief, its own child identity); the project `IdentityStatement` (and the root's answers to intake questions); its `UnitBudget`; its parent id; its operational units as (`Unit`, `Contract`, latest `DeliverableSubmitted` summary + paths); `Settings` (max_depth, reserve_fraction, models); and the project's event history (S2 state is rebuilt from it by `Coordinator.from_events`, and follow-up answers read it). Proposal: a `UnitContext` model in `sutra/core/protocols.py` with exactly those fields plus `history: list[Event]`.
2. **Who builds `AgentSessionSpec` and who emits `AgentCallStarted/Finished` + `BudgetConsumed`?** Proposal: VSM renders the system prompt and turn prompt and picks the json schema; the engine supplies the rest of the spec (session id, cwd, model, tools, sandbox) through the context — e.g. `context.session(role) -> (AgentSessionSpec without system_prompt, resume: bool)` — and **the engine wraps the runner** so call and budget events are emitted in one place for every role. Until told otherwise, drivers return only decision events.
3. **Interfaces between children that don't exist yet.** `InterfaceSpec.provider/consumers` are `UnitId`s, but in a `SplitProposal` (and root S3's first structure) the children have no ids yet, and `ProposeSplitIn` has no `interfaces` field at all, so a leaf can't declare interfaces in its split. Proposal: add `key: str` to `ProposedChild`; in proposals `InterfaceSpec.provider/consumers` hold child keys and are rewritten to unit ids when the split is applied; add `interfaces: list[InterfaceSpec]` to `ProposeSplitIn`. For now the prompts use `"child:<title>"` placeholders.
4. **VSM-internal decision documents.** Some LLM decisions have no model in `documents.py`: S2's decision check (conflicts?, which ids, description, proposed fix), S2's conflict resolution (resolution, decisions replaced, needs contract change), S3's rework routing (list of {unit id, reason} + fix-here flag), S3's conflict decision and S5's escalation ruling. Their results land in existing events (`ConflictRaised`, `ConflictResolved`, `ReworkRouted`…), so I plan to define these schemas inside `sutra/vsm/`. Say if you'd rather have them in `sutra/core`.
5. **Interface paths leak siblings (ADR 0002).** `split.jsonl` puts `i-api` at `units/root/u-be/api.json`, inside the provider's folder, so the consumer learns the provider's folder name. I place interfaces at `<parent folder>/_interfaces/<interface-id>/<file>` instead. Runtime's workspace layout/sandbox should allow the provider to write there; the fixture could be updated to match. (The coordinator still accepts provider-folder paths, so the current fixture replays.)
