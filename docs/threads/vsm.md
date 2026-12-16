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

## In progress
- Milestone 1 (S2 code + prompt templates).

## Blocked on
- Nothing yet.

## Questions for the orchestrator
See bottom of file (kept up to date).
