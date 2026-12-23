# Role prompt templates

One file per role (`s5.md`, `s4.md`, `s3.md`, `s3_star.md`, `s2.md`, `leaf.md`) plus `_common.md`,
loaded by `sutra/vsm/prompts.py`.

- `## system` is the session's system prompt. The CLI fixes it for the session's whole life
  (docs/cli-facts.md, F2), so it holds only what never changes for that (unit, role): the role,
  its rules and its output discipline. `_common.md`'s system section is put in front of every role's.
- `## turn: <name>` sections are sent as the turn prompt. Everything that can change (contract,
  policy, budget, inputs, board, rework reasons, follow-ups) goes here. Those in `_common.md` are for every role.
- Placeholders are `{{name}}`. Rendering fails if a placeholder has no value, so a typo shows up in tests.
- Decisions are returned through `--json-schema` (F3): the turn says what to decide; the schema
  fixes the shape. Don't describe JSON fields in prose beyond what helps judgement.

These prompts will need tuning from real transcripts (Phase 2). Keep glossary words.
