# Handing mechanical work to Antigravity (`agy`)

To save Claude usage, threads may hand **purely mechanical work** to the Antigravity CLI (`agy`, Gemini models). It's installed at `C:\Users\Parth\AppData\Local\agy\bin\agy.exe`, verified working headless. It's slow (about 75 s even for a trivial reply), so batch the work into fewer, larger handoffs.

## The rule: Opus does all logic
**All logical work is done by Opus (you), never by agy.** That covers: design and architecture, contracts, anything involving VSM behaviour, algorithms, the orchestration loop, budget and state machines, error handling, security (hook, permission bridge), role prompts, and every decision about *what* the code should do.

agy is only a typist for work whose content is already fully decided:
- boilerplate and scaffolding from a spec you've written (files, classes, routes with signatures already fixed)
- repetitive tests whose cases you list explicitly
- UI markup and styling from a precise component spec (structure, props, classes or tokens)
- data files, fixtures, mock data, type mappings
- mechanical refactors (renames, moving code, formatting)

If you would have to explain *how to think* about it, it's logic: do it yourself.

## How to call it
Run from the repo root, naming exactly which files it may touch (all inside the paths your thread owns):

```bash
agy -p "<precise spec: files to create or edit, exact contents or structure, what NOT to touch>" \
    --output-format json --mode accept-edits --model gemini-4-hydrogen-medium \
    --print-timeout 900s
```

- The spec must say: "Only create or edit these files: …. Do not run commands. Do not touch any other file."
- The JSON reply has `status` (`SUCCESS`), `response`, `num_turns` and `usage`. Check `status`.
- Use `gemini-4-hydrogen-high` only for larger mechanical jobs; `medium` is the default.

## After every handoff (mandatory)
1. `git diff -- <your paths>`: **review every line yourself** (Opus). Reject or fix anything wrong.
2. Check that no file outside your paths changed (`git status`). Revert anything that did.
3. Run your tests, then commit yourself as usual (`git add <your paths>`). agy never commits.
4. Note in your thread log what was delegated to agy.
