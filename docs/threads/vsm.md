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

## In progress
- Milestone 3: audits (S3*, tools first, LLM judge otherwise), integration by the parent S3, state machine Working→Delivered→Accepted→Final, rework routed one level down, follow-up classification + questions, change-request routing level by level, failure analysis, run report from the log, S3 decision on escalated conflicts, S5 escalation rulings.

## Blocked on
- Nothing.

## Questions for the orchestrator
Q1–Q7 answered (0e7898c, d4cd7a0, 851eaa1). Open:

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
