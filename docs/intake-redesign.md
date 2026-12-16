# Intake, approval and user-set splits: design spec

Decided with the user on 2026-12-17 (12 questions). The intake chat and the design approval were walls of text, and
a split the user asked for ("divide this into three viable systems") never reached the step that decides the
structure. Workers: build check only before each commit (no e2e, new tests or screenshots unless asked).

## Decisions

| # | Decision |
|---|---|
| 1 | Fix it at both ends: roles write short, and the UI shows the short version first with detail on demand. |
| 2 | Intake questions are cards: one short line, 2–4 option chips plus "Other…", Sutra's default pre-selected and marked, and "why we ask" behind an ⓘ. |
| 3 | One answer per question. A "Skip, use defaults" button answers all of them, and an optional, collapsed "Anything else?" box takes free notes. |
| 4 | The design approval is a one-screen summary: what we'll build (one sentence), how it's organised (unit cards), the budget, and "Done when" (4–6 criterion titles with ✓). "Show full contract" opens everything. |
| 5 | Every criterion has a short title (≤12 words). A clean dropdown opens the full description and, separately, "how it's checked" in normal text, never monospace. |
| 6 | The Approve/Edit/Cancel bar is a fixed footer below the card and never covers content. |
| 7 | A structure the user states (in the goal, the intake answers or the edit notes) is **binding** on S3. S3 may note a disagreement, but it follows the user. |
| 8 | The structure is editable in the approval screen: switch between "do it itself" and "split", add or remove units, rename them, edit each unit's one-line goal. Approving uses the edited structure. |
| 9 | Instructions about a deeper unit ("split the engine into rendering and simulation") go into that unit's policy. It splits as told at the start, and its parent approves automatically. |
| 10 | After an approval with an edited structure, work starts at once. S3 writes the contracts for it, and they show in the unit panels. No second approval. |
| 11 | A user structure that can't be done as stated (one unit, past the depth cap, a budget too small) is never changed silently. The approval shows a warning beside the structure with quick fixes: raise the budget to $X, use N units, or let Sutra decide. |
| 12 | "Short first, detail on demand" everywhere a person reads: identity (one sentence, TASCOI in a dropdown), audit results ("✓ 6/6" or "✗ failed: <title>", evidence in a dropdown), rework (a one-line reason, the full instruction in a dropdown), chat answers (short), run report (a summary card first). Every role prompt gets a "write short for people" rule. |

## Schema changes (core)

- **`IntakeQuestion`:**
  - Adds `options: list[str]`: 0–4 short choices, ≤8 words each.
  - Adds `default: str`: one of the options, or a short assumption.
  - `question` must be one sentence, ≤25 words. `why` is one sentence.
- **`IntakeAnswersRequest.answers: list[str]`:** "" means "use the default". Adds `notes: str = ""` for "Anything else?".
- **`AcceptanceCriterion`:** adds `title: str` (≤12 words). `description` is the detail; `check` is unchanged. On old data, the UI falls back to the first sentence of `description`, cut to fit.
- **`IdentityStatement`:** adds `summary: str`, one sentence. The UI falls back to the paragraph's first sentence.
- **`DesignDecisionRequest`:** adds `structure: StructureEdit | None`. Its shape is `{split: bool, units: [{title, goal}]}`, the user's edited structure. With approved=true and a structure, the engine applies that structure, and root S3 writes the contracts for it (decision 10).
- **`ReworkRouted` / audit results:** a short `title` or reason line beside the full text, where one is missing.

## Binding structure (7, 9, 11)

- Root S3's `first_structure` turn gets the raw goal, the goal brief, the intake Q&A, the notes and the edit notes, plus the user's structure if one was given. Today it sees none of these.
- The S3 prompt says: "If the user stated how to divide the work, use exactly that structure. Note any disagreement in notes."
- This overrides the rubric's "one leaf can do it" and "two children, not four".
- **Parsing:** S5 (or a small parse step) extracts the user's structure instructions into a structured field, `user_structure`. It has a root split, plus per-unit sub-splits keyed by unit title.
- **Deeper levels (9):** a sub-split goes into that child's policy. The child's S3 splits at its start, and the parent's split judgement approves a split that matches the user's structure without a model call.
- **Feasibility (11):** before showing the approval, code checks:
  - fewer than 2 units;
  - deeper than `max_depth`;
  - the budget per unit is below a floor, e.g. under $1 or 50 turns each.

  Each problem becomes a warning in the design proposal, with suggested fixes. A user structure is never silently scaled away. Budget scaling still applies, but it is listed.

## Build split

- **VSM:**
  - The S5 intake prompt: short questions with options and a default.
  - S5 extracts `user_structure`.
  - S3 `first_structure` gets the raw inputs, plus the binding rule.
  - Criterion `title`s, identity `summary`, short rework and audit lines.
  - The "write short" rule in every prompt.
  - Child-policy sub-splits and the automatic parent approval.
  - The feasibility warnings.
  - May edit `sutra/core/documents.py` for these fields.
- **Engine:**
  - `IntakeAnswersRequest` (defaults, notes).
  - `DesignDecisionRequest.structure`: apply the edited structure, then root S3 writes the contracts, then work starts.
  - Expose the warnings and quick fixes on the approval.
  - May edit `sutra/core/api.py`.
- **UI:**
  - Intake cards (2, 3).
  - The approval summary with the structure editor and the warnings (4, 6, 8, 11).
  - Criterion titles with dropdowns (5).
  - The dropdown pattern for identity, audits, rework, chat answers and the run report (12).
  - Builds against the shapes above, with fallbacks for old data.
