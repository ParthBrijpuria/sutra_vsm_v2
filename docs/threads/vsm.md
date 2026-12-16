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

## In progress
- Milestone 2: role-driver base (prompt → `AgentRunner` → events), intake (S5 questions → identity → S4 activities → root S3 first structure → design approval), split proposal + rubric verdict + child identity with `Policy.narrows`. Using an in-test scripted runner until Runtime's `FakeRunner` lands.

## Blocked on
- Nothing hard. Drivers are being written against my own `UnitContext` proposal (question 1) and will be adapted once the orchestrator fixes it in `sutra/core`.

## Questions for the orchestrator
1. **Shape of `context` in `RoleDriver.handle`.** What the drivers need, per unit: the `Project` (id, goal, workspace, status); the `Unit`; its signed `Contract`; its effective policy chain (organisation policy, goal brief, its own child identity); the project `IdentityStatement` (and the root's answers to intake questions); its `UnitBudget`; its parent id; its operational units as (`Unit`, `Contract`, latest `DeliverableSubmitted` summary + paths); `Settings` (max_depth, reserve_fraction, models); and the project's event history (S2 state is rebuilt from it by `Coordinator.from_events`, and follow-up answers read it). Proposal: a `UnitContext` model in `sutra/core/protocols.py` with exactly those fields plus `history: list[Event]`.
2. **Who builds `AgentSessionSpec` and who emits `AgentCallStarted/Finished` + `BudgetConsumed`?** Proposal: VSM renders the system prompt and turn prompt and picks the json schema; the engine supplies the rest of the spec (session id, cwd, model, tools, sandbox) through the context — e.g. `context.session(role) -> (AgentSessionSpec without system_prompt, resume: bool)` — and **the engine wraps the runner** so call and budget events are emitted in one place for every role. Until told otherwise, drivers return only decision events.
3. **Interfaces between children that don't exist yet.** `InterfaceSpec.provider/consumers` are `UnitId`s, but in a `SplitProposal` (and root S3's first structure) the children have no ids yet, and `ProposeSplitIn` has no `interfaces` field at all, so a leaf can't declare interfaces in its split. Proposal: add `key: str` to `ProposedChild`; in proposals `InterfaceSpec.provider/consumers` hold child keys and are rewritten to unit ids when the split is applied; add `interfaces: list[InterfaceSpec]` to `ProposeSplitIn`. For now the prompts use `"child:<title>"` placeholders.
4. **VSM-internal decision documents.** Some LLM decisions have no model in `documents.py`: S2's decision check (conflicts?, which ids, description, proposed fix), S2's conflict resolution (resolution, decisions replaced, needs contract change), S3's rework routing (list of {unit id, reason} + fix-here flag), S3's conflict decision and S5's escalation ruling. Their results land in existing events (`ConflictRaised`, `ConflictResolved`, `ReworkRouted`…), so I plan to define these schemas inside `sutra/vsm/`. Say if you'd rather have them in `sutra/core`.
5. **Interface paths leak siblings (ADR 0002).** `split.jsonl` puts `i-api` at `units/root/u-be/api.json`, inside the provider's folder, so the consumer learns the provider's folder name. I place interfaces at `<parent folder>/_interfaces/<interface-id>/<file>` instead. Runtime's workspace layout/sandbox should allow the provider to write there; the fixture could be updated to match. (The coordinator still accepts provider-folder paths, so the current fixture replays.)
