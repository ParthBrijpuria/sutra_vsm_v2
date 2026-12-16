# Sutra: future features (not in v1)

Things deliberately left out of v1, collected from the design interview ([DESIGN_DECISIONS.md](DESIGN_DECISIONS.md)). Each item notes the question it came from.

## Organisation and VSM behaviour
- **Create S2–S5 in a sub-unit only when it needs them.** Define and parameterise when a sub-unit needs its own S4/S5. v1 hard-codes the full S2–S5 in every unit. _(Q4)_
- **Active restructuring:** merge, dissolve or reorganise units mid-run, for example a unit that is no longer needed merging back into its parent. _(Q27)_
- **A computed split rule** (`subdivision_is_beneficial()`), learned from the logged per-factor rubric scores of S3 split decisions. _(Q25)_
- **Positive ("pleasure") algedonic signals**, for things that went better than expected. v1 has only alarm signals. _(Q21)_
- **Use cousin coordination as a restructuring hint:** frequent coordination between units under different parents suggests the split was drawn in the wrong place. _(Q37d)_

## Verification
- **Study in depth how S3* should choose its verification method** for each kind of deliverable. v1 uses acceptance criteria fixed at contract time, checked by tools or an LLM judge. _(Q7)_

## Human control
- **Instructions mid-run:** add tasks or give new instructions while the run is working. _(Q29)_
- **Edit policies and budgets mid-run**, with re-validation of the "a child can only narrow its parent's policy" rule. _(Q29)_
- **A "start immediately" option** that skips the identity and structure approval for trusted use. _(Q42, suggested)_

## Projects and runs
- **Several runs per project:** separate follow-up runs and retries from a snapshot. v1 has exactly one run per project, and follow-ups happen inside it. _(Q48)_
- **Reopen an earlier run's organisation tree** and resume its agents' sessions. _(Q48a)_
- **Close or archive projects** (closing their CLI sessions), and an Archived section in the sidebar. _(Q56, Q61)_

- **S5 settles S3/S4 deadlocks:** an event that wakes S5 when S3 and S4 keep disagreeing. The prompt and schema exist; decide the trigger once Phase 2 transcripts show real deadlocks. _(VSM Q13)_
- **Re-sign contracts after an S3 ruling:** when a ruling changes a contract or interface, issue a new signed contract to the affected children. v1 records the ruling and posts it to the board only. _(VSM Q14)_

## Tools, safety and backends
- **Codex CLI backend** alongside the Claude Code CLI. The CLI runner must stay swappable. _(Q14)_
- **More connectors and tools** beyond what the Claude CLI provides. _(Q13)_
- **Hard sandbox:** run each S1 in a container or WSL with only its workspace mounted. v1 uses CLI permissions plus a PreToolUse hook. _(Q22)_
- **Public deployment** of web deliverables (Vercel, Netlify and so on), as an approved outbound action. v1 hosts on localhost only. _(Q51)_

## Product and platform
- **Hosted or self-hosted server version** for companies. v1 runs locally only. _(Q17)_
- **Organisations can override the role prompt templates.** _(Q43)_

## Evaluation
- **Baseline comparisons:** a single CLI session and a fixed planner-plus-workers team, against Sutra, on a benchmark of goals measuring quality, cost, time and rework. _(Q6, Q40)_
