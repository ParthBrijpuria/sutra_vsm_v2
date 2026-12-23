# Sutra v0.2: every change and decision, with the reason

**In short:** any unit can now notice that a job is too big for it and reorganise, by one rule: reuse; one worker, unless something stops it that only a split solves; do, check and improve, adapt. The bugs found while testing v0.1 are handled. A project usually costs more than in v0.1.

Codes like B3 and I5 number the bugs and improvements found while testing v0.1.

**Worth knowing first**, because they change what the user sees or pays:
1. Budget moves between units by itself. You are asked only when the whole project runs low, or one unit goes far past its plan (2 Flow, 7).
2. The worker checks and improves its work up to twice before the audit. This is most of the extra cost. The setting is `improve_rounds` (4 Recursion, 7).
3. One worker does the job. Work is split only when something stops one worker that a split can solve (7).
4. Finished work is kept and offered to later projects (5 Library).
5. A message during a run changes the running work (6 Steering).

Each entry says what changed, why, and what was rejected.

## 1. Runtime

### A resumed session is charged only what it added (B2)
- **What:** Sutra charges the difference from the session's previous total. A lower total is a fresh count and is charged whole. The raw total is kept in a new optional field, `session_total_usd`, on `agent_call_finished`.
- **Why:** Claude CLI 2.1.349 reports the running total of the session. Sutra added it up again on every resume, so budgets ran out at about half their real size.
- **Old projects:** v0.1.0 events have no such field. Their `cost_usd` was the raw total, so it is used as the previous total. Costs already recorded are not corrected.
- **When Sutra closes a call itself,** the CLI doesn't save its total, so the next call counts from the total before it.
- **`--max-budget-usd`:** no change needed. The test runs' transcripts show it starts at 0 in every process, also after a resume.
- **Rejected:** keeping the totals in memory (lost on restart), and reading the CLI's own `cost-state` line from the transcript (undocumented, could change without notice).
- **Known limit:** with an older CLI that reports each call on its own, a resumed call that costs more than the one before it is charged too little.

### A call ends with its answer (B3)
- **What:** 10 seconds after the agent's final answer, Sutra closes everything the call started and returns the result as usual. The same happens if the CLI has exited but a program still holds its output open.
- **Why:** the CLI waits for programs the agent left open. Runs froze this way.
- **A second round is not cut off:** if the agent starts answering again in those 10 seconds, Sutra waits for its next result.
- **macOS and Linux:** the CLI starts shells in their own process session, so closing one process group missed them. Every call now carries a `SUTRA_CALL` variable, and Sutra closes everything that has it, plus descendants.
- **Rejected:** closing at once (it would cut off the CLI's own saving of the session), and closing only the leftover programs (the CLI then pays for another round to comment on it).

### Real turns and duration
- **What:** when the CLI prints several result lines, turns and durations are added up.
- **Why:** each line covers only its own round. Two calls of 4 to 12 minutes were recorded as 3 seconds. Time spent only waiting for a left-open program is not counted.

### An agent may stop its own programs, and only those (B6, B3)
- **What:** a kill is allowed by owner, not by wording. Programs of the agent's own call can be stopped by PID, or by a command line that has the agent's own folder in it. All others are refused, also by PID. The message says what would work.
- **Why:** the old rule blocked an agent from closing its own Chrome, but let it force-close the user's Word by number.
- **Stricter than before:** `kill $(cat server.pid)` or `Stop-Process -Id $x.Id` is refused when Sutra can't see where the number came from. The agent looks the number up first, then uses it.
- **Own folder is not enough by itself:** the user may have a file from it open. If any program outside the call has the folder in its command line, the kill is refused.
- **Nested shells:** `bash -c "..."` and `powershell -Command "..."` are now checked like the command itself, for kills and for writes.
- **Rejected:** asking Sutra's server for each kill (one more thing that can fail in the hook), and adding `psutil` (a new dependency).
- **Known limit:** Word or Excel started through COM belongs to Windows, not to the call. The agent must use `Quit()`.

### Sutra's packages stay out of the agent's shell (B5)
- **What:** `PYTHONPATH` is set only for the MCP server. The hook is run by its file path and finds Sutra from there. The user's own `PYTHONPATH` still gets through.
- **Why:** an agent's plain `pytest` loaded plugins from Sutra's environment and crashed.
- **Rejected:** setting the variable inside the hook's command line. The syntax differs between shells.

### Temporary files go to the scratch folder (B7)
- **What:** `TMPDIR`, `TEMP` and `TMP` point at the unit's `scratch/`. Writing to `/tmp` is refused with a message that names the scratch folder.
- **Why:** agents naturally write small scripts to `/tmp`, and each block wasted a step.
- **Rejected:** making `/tmp` itself point there. I tried: Git Bash shares one `/tmp` between all its processes, so units running at the same time would get each other's. Rewriting the agent's command was rejected too, because it could change text inside a script.

### Only real outbound commands ask (B8)
- **What:** the check looks at command names and arguments, not at text anywhere in the command. The approval's title shows only the part that asks, and one line says why. The card still shows the whole command.
- **Why:** `s.shutdown()` in a Python test stopped a run for 7 minutes.
- **Still asks:** also inside `bash -c "..."`, `$(...)`, after `timeout` or `sudo`, and in a heredoc fed to a shell.
- **No longer asks:** sending to `localhost` or `127.0.0.1`. An address Sutra can't work out still asks.
- **Checked** against shell commands from past runs: no command that was allowed before is newly refused by the changed parser, assuming the processes it stops are its own.
- **Known limit:** Python code that itself runs `git push` is not seen.
- **Found on the way:** bash's `<<<` was read as a heredoc, which hid the rest of the command from the sandbox. Fixed.

### Tests whose expected behaviour changed
- `test_args_and_session_files`: the hook is now run by path, not with `-m`.
- `test_scenario_5_permission`: it used a POST to 127.0.0.1 as its outbound action, which no longer asks. It now uses another address.
- `fixtures/events/*.jsonl`: written again with the new optional field.

### Reading the log never blocks the next write
- **What:** Every read of the event log and of the live steps is now one step, never a query left open between two pieces.
- **Why:** The live steps write to the same file through a connection of their own. A query still open at that moment made the next write fail at once with "database is locked", a driver failed and the run waited for ever. A free dry run hit it. v0.1 has the same code.

### Only the worker is told its budget
- **What:** The CLI's own note about the money left is switched off for every role except the worker (`CLAUDE_CODE_DISABLE_ATTACHMENTS`). The hard limit per call stays.
- **Why:** The note came with the limit, and roles then planned and judged by the money left.
- **Rejected:** a fixed limit per role, with a new call when it is reached. It still leaks when less is left, it interrupts calls, and its number is one more thing to judge by.
- **Known limit:** the switch is documented for attachments, not for this note. A free test with the installed CLI fails if an update brings the note back.

### Every call records how full its context got
- **What:** `context_tokens` (the largest single request) and `context_window` on `agent_call_finished`. A cancelled or timed-out call keeps its tokens; its window is unknown.
- **Why:** a run should show when a worker gets near the limit of its context.

### The run report says what the money was spent on
- **What:** One table: planning the split, forming units, work, coordination, checking, joining, rework, talking to the user. Below it, calls per function.
- **Why:** What a split really costs could not be read from a run.

## 2. Flow

### Sutra joins the files itself (B10)
- **What:** An integration is now a copy list: which file, folder or glob goes where in `output/`. Sutra's code copies it byte for byte. It stays inside the unit's folder, refuses paths and links that lead out, and reports two different files that want the same place. By default every unit's `output/` is laid side by side. If that has no clash, every file the contract names is there, no interface joins the parts and the manifest is plain (files that only need opening), S3 is not called at all: Sutra writes the manifest and submits. Otherwise S3 sees what was copied and what is open, answers with another copy list if it wants one, and writes only the missing files.
- **Why:** S3 has no shell, so it retyped finished files by hand. That cost turns and could change bytes.
- **Edits are safe:** Sutra records a hash of every file it copied. A file S3 wrote or edited is never overwritten. If the unit below later changes its version, S3 is told once.
- **Questions:** An integration whose own question to the human is open submits nothing. The answer starts it again, and S3 reads the answer in its prompt.
- **Prompt:** The integrate prompt no longer says S3 can run tools.
- **Considered, rejected:** Giving S3 a shell: more power than it needs, and it still costs turns. A copy tool for S3: one more tool, and no way to skip S3. Copying the part of a list that works: a half copied result looks finished.

### Identical work is judged once (B11, part of I6)
- **What:** Every audit now records a fingerprint of what it judged: the submitted files, the interfaces the unit provides, the criteria, and the fingerprints of the units below. The same fingerprint means the same work. If that audit passed, it stands and no new audit runs. If it failed, the failure is repeated without an audit, marked `repeated`, and not counted as another failure. A submission that a newer one already replaced is not audited.
- **Exception:** When someone asked the unit for a change since its passed audit, it is audited again even if nothing changed.
- **Why:** In real runs the same files were audited again and again, and each repeat counted toward "keeps failing".
- **Considered, rejected:** Keeping the hash inside the audit's summary text: it showed up in the UI and had to be parsed out. Old logs that have it still open.

### Rework goes to the owners first (B11)
- **What:** When the auditor names the operational units that own a fault, S3 must route the rework to them. If it only wants to assemble again, it is asked once to reconsider. When both are needed, the units work first, and S3 is reminded of its own part when it assembles next.
- **Why:** Assembling the same files again can't fix a fault inside them. It cost a full round each time.
- **Considered, rejected:** Routing by code with the auditor's text: it often names other units, and a unit must not learn about its neighbours.

### One turn for everything that waited (B9)
- **What:** While a leaf works, notices, reworks, changes and unblocked inputs can pile up. They now go into one turn: the most important one picks the turn, the others are listed at its top. If that turn fails, the others run on their own.
- **Dropped work:** A waiting rework is dropped once newer work passed the audit it came from. A rework from the parent counts as answered only when the parent's own audit passed, because the unit's own audit doesn't judge what the parent asked for.
- **Late submissions:** A submission from a turn that began before the failure was known no longer counts as "submitted unchanged". Its rework comes first.
- **Considered, rejected:** Waiting a little to collect more wake-ups: it slows every run down to help a few.

### "Your input changed" is sent once, and costs only a look (B9, I6)
- **What:** When a unit publishes an interface again, its consumers hear nothing yet. After the unit's audit passed, each consumer that had already started gets one notice, and only if the file's bytes changed. A delivered consumer is reopened, so its parent waits for it. If it changes nothing, Sutra submits it again by code, its last passed audit stands and it is delivered again without an audit.
- **Why:** Consumers were woken by every draft of an input, and each wake-up led to another submission and audit.
- **Considered, rejected:** Comparing what changed inside the file to decide who is affected: the consumer knows better, and one short turn is cheap.

### Out of budget: hold and ask once, never fail
- **What:** A unit's budget is now a plan, not a wall. Before a call, a unit that runs low gets more from where the project has some to spare: its parents, then units that are done, then units still working. Nobody is asked. Only when the whole project is nearly out of money, turns or time does Sutra ask, once, for the whole project: what is spent, what is done, what is left, which criteria failed last, and three choices: add budget, deliver what exists, or stop.
- **While it waits:** Units that still have budget go on. Units that have none wait. The run never fails for lack of budget by itself.
- **Add budget:** Adds half of the approved budget in what is running out, plus what was overspent. The question shows the exact amount before the human decides.
- **Deliver what exists:** Hands over the current files marked unfinished and ends the run, with no failure analysis, because it was a choice and not a fault.
- **Time:** Only the project's deadline stops work. A unit's own share of the time is no longer a limit.
- **Agents:** An agent can't raise a low budget signal any more. Sutra handles budget itself.
- **Why:** One unit out of 15 turns used to fail a project that had most of its money left, and each unit asked the human separately.
- **Considered, rejected:** One shared budget with no shares per unit: simpler, but one runaway unit could spend everything before anyone notices. Letting the human type an amount: the approval has no field for it yet; asking again is cheap.
- **Old projects:** A budget question still open from v0.1 is answered as before; its "grant" adds budget to the project.

### A run that ends early hands over what exists (B12)
- **What:** When a run fails or is stopped, Sutra copies the files to `output/unfinished/` with a short `UNFINISHED.md`: what is done, what isn't, which criteria failed, and which unit each folder came from. If the joined result already has every unit's latest work, only that is copied. The run report is written at once too, not only after the failure analysis. A later finished run removes the folder.
- **Why:** A failed run left the files deep in `units/`, where a user doesn't look.
- **Considered, rejected:** Copying straight into `output/`: it could overwrite an earlier finished result, and unfinished files would look finished.

### Open questions are closed when they no longer matter (B4)
- **What:** A unit's open signals are closed when it becomes final. When the project is ready or has failed, all open signals and escalations are closed, with the choice "closed" and the reason. Old projects get this when they are opened.
- **Why:** A finished project kept asking for decisions.
- **Considered, rejected:** Hiding them in the UI only: the log would still say the human owes an answer.

### The run report counts the first structure (B13)
- **What:** The "Splits" section starts with the first structure the user approved. It used to say "No unit split." for a project with several units.

### The UI shows these changes
- **What:** The Output tab says where the unfinished files are and opens the folder. "Deliver what exists" is shown as your choice, not as a failure to fix. The budget question keeps its lines. A repeated failure is not counted as another one. Closed questions say "Closed", not "Denied". Budget moved between units is a quiet line in the timeline.
- **Why:** The events changed, and the old wording would have been wrong.
- **Considered, rejected:** Generating the UI types again: the committed ones are older than the generator's output and the result doesn't compile. The new fields were added by hand. A new project status for "delivered unfinished": every place that reads a status would need it, and a follow-up must reopen it just like a failed run.

## 3. Plan

**The user's words reach every unit (B1).** Every worker and auditor, at every level, gets the request, the intake answers, the notes and any later change the user made, above the contract and labelled as background. The contract says which part is theirs. The user's exact shapes, names and numbers win, and the auditor fails work that contradicts them.
- Why: workers saw only the contract, so anything S3 left out was lost or invented.
- A request over 8,000 characters is kept whole in `inputs/request.md`; the prompt has its start and the path.
- Later change requests are included because otherwise the old request would "win" over the user's own change.
- Rejected: only fixing S3's prompt (it still forgets); giving the words to the root only (words also get lost further down); a code check for contracts that refer to unseen text (one more list of word patterns; S3 is told instead).

**S4 names axes (replaces "complexity drivers").** An axis is an open name with one line of evidence, the most important first. Old projects' drivers load as axes.
- Why: four fixed drivers hid why a split happened.
- Rejected: a longer fixed list; a separate "main axis" field (it could disagree with the list).

**Fit is recorded, budget only limits.** S4 gives the chance that one worker does the whole job well, alone, with one line why. It first decided whether to split; now it is only a measure of difficulty, and a limit decides (see 7). S3 is only told how many units the budget can pay for.
- The eight-factor rubric is gone from the prompts. Old scores still load and show.
- Rejected: averaging several estimates (it costs more).

**The root can split its own job.** If the root does the work itself and finds it too much, its own S4 and S3 now judge the split. Before, nobody answered and the project waited for ever. If the user asked for one unit, the split is refused.

**Shape (I5).** S3 prefers units that run at the same time, turns independent repeats into parallel units, makes shared work its own unit (or writes it into each contract) and states the order in one line. Code asks S3 to look again when three or more units form one queue.
- Rejected: refusing a queue. Some work really is one.

**Fewer planning calls (I1).** A small clear goal took four calls before work started (S5 questions, S5 identity, S4, S3). It now takes two: S5 returns the identity when it has no questions, and S4 adds a draft contract unless it sees a reason to split. Code checks the draft with S3's own rules and signs it; if it fails, S3 writes the contract as before. With questions it was four calls and is now three. Identity, reasoning and approval are recorded and shown as before.
- Rejected: one call for everything (S5 and S4 would be one voice, and it is hard to see who decided what).

**Contracts (I2, I3).** Each contract has `reader`: who uses the result and what they need. Criteria are a floor: S3 and S4 may not invent numbers or limits a better result would break. Workers add no claims or extras unless they clearly help the reader and were checked; the auditor fails false statements.

**Why it split, on screen.** The design approval and the unit's Flow view show what stops one worker, the axis, the reason and the order in plain words. The full contract lists every axis with its evidence.

**Housekeeping.** The edited prompts together have the same number of words as before. The UI types were out of date, so they were regenerated; `gen_ui_types.py` now writes plain arrays instead of fixed-length tuples, which the UI code couldn't use.

**Tests changed because the behaviour changed.** The test that all eight factors are in the prompt, and the two that a missing factor is sent back, now test the fit. The `propose_split` test no longer expects an unknown axis to be refused. The fixture test checks that v0.1 recordings keep all their data, since they now load with new fields.

## 4. Recursion

**Any role can split its own decision.** Every big enough decision turn now has one more way to answer: "this is too much for one go", with the axis and the parts. Sutra runs the parts at the same time, as fresh sessions of the same role, each with only what it covers. A part may split again, once. The rule is in one place, `sutra/vsm/recursion.py`, called by `BaseDriver.decide`.
- Why: a single audit of a big result has to hold everything in its head, so it skims. Only S1 could split before.
- Code adds facts and limits only. Facts: how much there is to read, or the criteria and files. Limits: at most 5 parts, two levels, 10 turns per part left in the budget, no split when the budget is low.
- Small jobs (under 5,000 characters) are never offered a split, so they cost what they did before.
- Lists are joined by code. Judgements are joined by one short turn of the role that split.
- A failed part is tried once more, alone. If it fails again the whole decision fails, as a failed call did before.
- Rejected: one special case per role; code that decides when to split; a separate "should I split?" call (it costs a call on every job); making the answer's fields optional in the schema (a normal answer could then come back with holes).

**Who uses it.** The audit (S3*) covers its criteria: each has exactly one result, with one headline and one summary. Each part that can run things gets its own scratch folder and ports, so two servers don't collide. S4's analysis, the judging of a worker's split, and S5's and S3's decisions over long texts use the general form.
- Left out: integration (it writes one shared folder, and parts would overwrite each other); questions from the user and failure analysis (short, and outside the unit's budget); workers (they already have `propose_split`, which makes real units).

**Parts, money and the log.** A unit still has one call slot. The parts share it, so nothing else of the unit runs meanwhile. The limit on all running sessions still holds.
- Parts share what the unit has left: the cost ceilings of the running parts together never exceed it.
- Pause and cancel reach every part.
- The log has a new `role_split` event, and each part's call names its parent call. Old projects load as before.
- Rejected: a slot per part (other work of the unit could start in between); dividing the budget up front (a cheap part's leftover would be lost).
- Not done: after a restart in the middle of the parts, the whole decision runs again. Reusing finished parts needs their answers in the log.

**Flow view.** The step that split shows the axis, the reason and the parts, with their state and time; click one to open its call. The light blue of split steps came out pink on white (a colour mixing fault) and is fixed.

**Improve once before the audit (I4).** When a worker first submits, it gets one more turn in the same session, with the user's own words in view: run the result, fix the weakest parts or take another approach, or say nothing is left. `improve_rounds` in Settings: 0 to 3, default 1.
- Why: an auditor only finds what breaks the contract.
- Skipped for rework, changes and notices, and when under 30% of the unit's budget is left. If the turn fails, the audit goes on.
- Rejected: improving after the audit (the new version would be unchecked); a separate reviewer (it has to learn the work first).

**Could be better.** The auditor may name up to three things that would improve the result most. They never fail the work. The root's are shown with the result, each with a Send button that asks for it as a change, and are in the run report.
- Rejected: doing them without asking. They cost money and may not be what the user wants.

**Tests changed because the behaviour changed.** Four e2e tests (`test_leaf_stall`, `test_approval_wait`, `test_scenario_5_permission`, `test_scenario_8_crash`) expect the extra improve turn, and the prompt test lists it. The fake runner answers that turn by itself. New: `tests/orchestrator/test_parts.py` and `role-split.test.ts`.

## 5. Library

**A shared library of finished work (`sutra/library/`, stored in `<Sutra home>/library/`).**
What: SQLite plus a copy of each item's files. A project that becomes ready leaves its deliverables, its method (structure, axis, models, cost, time, rework, runnable scripts) and its lessons (criteria that failed and what fixed them, answers that differed from the default). A failed project leaves lessons only.
Why: every project started from nothing.
Considered: an LLM writing the summaries. Rejected: the event log already has the facts, and it would cost money on every project.

**It listens to the live event feed, like the observer.**
Why: the engine and the drivers don't need to know it, and a library error can't stop a project. After a crash the next start catches up.
Considered: a role driver or a call in the engine. Rejected: more edits in shared files, and a failure there would show up as a failed role.
Projects that finished before the library existed are not added. Considered adding them all; rejected because it copies old work nobody asked to keep.

**Updates, not duplicates.** Item ids come from the project and the item. A deliverable reused unchanged is not stored a second time. An item the user deletes never comes back.

**What stays out.** `.env` and other dot files, key files, `node_modules`, caches, links, files over 5 MB and items over 25 MB or 300 files. A file that looks like it holds a secret is left out whole; secrets in text are removed. Each item lists what was left out.
Considered: the existing `redact` for commands. Rejected for stored text: it also hides ordinary words ("basic calculator").

**Matching by words, with a high bar.** FTS5 finds candidates (plain search if FTS5 is missing), then at least 60% of the meaningful words of the shorter text must be shared, and one of them must say what the work is about. Form words (website, app, report) count for little. At most five items, and none when nothing is close.
Considered: FTS5's own score. Rejected: it has no fixed scale, so there is no honest cut-off. Considered embeddings. Rejected: new dependency. Cost: a goal worded very differently is missed.

**S4 decides on reuse.** Its activities turn gets "What we already have", only when there are matches, labelled as data and not instructions. It says use, adapt or ignore for each item, and why (`S4Analysis.reuse`, optional, so old logs still open). If it skips one it is asked once more; after that the item counts as ignored.
Considered: making a missing decision an error. Rejected: a library detail must not stop an intake.

**A reused item travels like an attached file.** It is copied into `inputs/library/`, which units can read and not write, and recorded as `AttachmentsAdded`. One page per item says what it is and how to run it; the files lie beside it.
Considered: attaching every file. Rejected: every turn lists all attachments, so a 100-file app would fill the prompts. Considered letting units read the library folder. Rejected: it is outside the workspace, and the project would change when the library does.

**Crystallising, by prompts and facts only.** S4 is told that a script did this before, or that none was kept and one should do it from now on. S3 asks for a script for exact, repeatable jobs; a leaf leaves it with a "Usage:" line, which is how the library recognises it next time.

**API, setting and page.** `/api/library` lists, searches, opens, shows files and deletes. `library_enabled` in Settings turns it off: nothing is stored or offered, and what finished meanwhile is not added later. A Library page in the UI, and "Reuses from your library" on the approval card.
Considered: regenerating `ui/src/contracts`. Not done here: the file was already out of date, so it would change thousands of unrelated lines. The UI reads the two new fields loosely, as it does for others.

## 6. Steering

**A change sent while the project runs starts at once.** S5 judges the message as before. A change goes to the root, whose S4 and S3 decide what it touches with the same routing as after Ready: an existing unit, a new unit, the unit itself, level by level. Only those units change course. Everyone else works on, and finished work that isn't touched stays.
- Why: a change used to wait until the project was Ready, so the old version was finished and paid for first.
- It is the follow-up machinery with a looser start condition, not a second path.
- No approval is asked during the run. Sending the message is the go, and the composer shows the budget that comes with it. Once the project is Ready, the user still approves, because the project is reopened.
- Rejected: a separate "interrupt" mechanism; stopping units in the middle of a turn (the work is lost, and often still fits).

**The contract includes the change.** S3 signs the contract of every unit on the path again. It may add criteria or rewrite those the change makes wrong. If it gives none, Sutra adds the instruction as a criterion. The root's contract gets the user's own words. The contract says that the change wins over older text.
- Why: workers and auditors already saw the change in the user's words, but the old criteria stayed in force, so right work could fail. This applies after Ready too.
- Rejected: letting S3 rewrite the whole contract (more to get wrong); telling only the auditor.

**Work from before the change isn't accepted.** Each leaf turn records which changes it takes up (new optional field `handles` on `agent_call_started`). What a unit submitted from an earlier turn is not audited. If the change comes in during an audit, a pass doesn't count and the timeline says so; a failure stays, because it is paid for and still useful.
- A unit in the middle of a turn finishes it and gets the change with its next one. A unit that hasn't started reads it in its first turn. A finished one gets a change turn.
- A unit that splits while a change comes in passes it on to its new units.
- Rejected: comparing times or turn names. A turn can wait a long time for a free slot, so its start time doesn't show what it knew.

**One place knows where a change is.** `sutra/core/changes.py` reads it from the log: which units it reached, who took it up, whether the submitted work includes it. The engine and the drivers use the same answer, also after a restart.
- The engine now sets the touched units to Working, not the driver. The driver's picture can be out of date by then.
- If a unit is reported done in the moment a change arrives, the engine reopens it. So Ready waits for every started change.
- A step of a role now waits until its decision is in the project state before that role's next step begins.

**Several changes.** They start in the order sent. The next one starts once the earlier one has reached its units; it doesn't wait for the work. A queued change can still be edited or withdrawn.
- If routing fails, the role shows "Retry" as before, and later changes and Ready wait for it.
- A change queued after Ready also starts by itself once an earlier approved change has the project running again.

**When it can't start.**
- During intake it waits for the approved design. Rejected: feeding it into the planning calls; a redesign note already does that.
- A paused project applies it on resume, and isn't Ready before that.
- Cancelled and failed projects behave as before.
- A message that S5 is still reading when the project becomes Ready is handled as a change after Ready. Rejected: holding Ready for every message, since most are questions.

**A stopped unit stays stopped.** A change during the run doesn't restart units the user stopped, unless it is routed to them. S3 is told which units the user stopped. It can't send a change to one with unfinished units below it, and to one that waits for a stopped unit only together with that unit: the others would never be woken.

**No "before" snapshot during the run.** There is no finished state to go back to. Changes made after Ready keep theirs.

**Screen.** The change card says "Applying now: Server, Page", "Done: ..." or "Queued" with the reason. The timeline says which unit gets the change and, at the end, which units were changed. The mock applies a change too.

**Old projects** open as before. Their change turns are recognised by name. A change still queued in a project that was running starts when it is opened.

**Tests changed because the behaviour changed.** Scenario 7 expected the change to wait for Ready. The scripted audits of scenarios 6 and 7 answer the new criterion. The routing tests expect a signed contract and no state change from the driver. New: `tests/orchestrator/test_steering.py`, more cases in `test_leaf_wakes.py`, `changes.test.ts`.

## 7. Later changes

**Planning no longer waits behind workers.** The limit on Claude processes (4) counted every turn alike. With four long worker turns running, four new projects sat for over five minutes without their first question, and a split project's other children waited for their identity. Workers' and audits' turns now fill the limit; short management turns (planning, questions, routing, decisions) may use two places more.
- Why: the managers are what keeps an organisation moving, and the user waits on them. Their turns take seconds.
- Rejected: raising the limit for all (more memory and rate-limit pressure, and the same queue again with more workers); a priority queue without extra places (it still waits for the first long turn to end).

**A unit can publish a folder.** `publish_interface` read only single files, so a contract that asked for "the folder of briefs" could never be met: every try said "nothing found", and the units tried again and told everyone about it. A folder with files in it can now be published, and a change in any of its files counts as a change.
- Rejected: forbidding folders in contracts. A set of files is a natural hand-over.

**A message about an interface wakes only its parties, wherever the interface is named.** Before, only the topic was looked at, and only when it was exactly the interface's id; everything else went to all units. One note about one folder cost five units a turn each, just to answer "not mine".
- Rejected: holding back all general messages until a unit's next turn. A unit that really needs an answer would wait for no reason.

**Being told how to stop a process is not a policy violation.** When Sutra refuses an unclear `kill`, it tells the agent the right way. That refusal counted as a violation, the command also had a `curl` to the local server in it, and the whole project stopped for a human with "tried an outbound action". These refusals still block the command but no longer raise an alarm.
- Rejected: allowing the command. It could stop Sutra or the user's own programs.

**Sutra publishes what a unit promised when it submits.** If the promised file or folder is in its place and valid but the unit forgot to publish it (or changed it afterwards), Sutra publishes it. A checking unit waited for a formal publish of files it could already read.
- Rejected: failing the unit's audit for the missing call. That pays for a rework to do what code does for free. A promised file that isn't there at all still keeps its consumers waiting.

**A unit that still waits for inputs isn't told about each change to them.** It has built nothing on them yet, and reads all of them as they are when the last one arrives. A checking unit was woken again and again to answer "still waiting".

**A self-check cut off by a restart is done again.** Before, it counted as done and the audit started on half-changed files.

**A failed turn stops being shown once its unit delivers.** The red "couldn't finish" bar stayed for the rest of the run, though the unit had done the work in its next turn. It also says "The worker", not "Leaf".

**The self-check goes on while it still finds something, at most twice.** It was one turn. One round often leaves something to fix. The turn also asks what an expert would call missing, out of date or not meant for this user's case.
- Rejected: no cap (a worker that always finds something would spend the unit's budget); a separate reviewer (the auditor is that, and a fresh session pays to read everything again).

**Tidying up a cache beside the user's files raises no alarm.** An auditor tried to delete the `__pycache__` its test had left in `inputs/`. Sutra refused, rightly, and also stopped the run with "tried a destructive action". That refusal now goes back to the agent, and counts towards the alarm after three in one turn. Trying to delete the user's real files, another unit's work or anything outside the workspace still alarms at once.
- Rejected: no alarm for anything inside the workspace. I tried it, and an existing test showed it would also hide one unit deleting another's folder.

**One unit can't drain the project unseen.** Since budget moves by itself, nothing stopped a unit that loops: a looping worker could go on for hundreds of calls. A unit that has used three times its contract now gets nothing more by itself. The user is asked: "Research keeps using budget", with what it used and what was planned. "Add budget" gives it its contract again; the other units go on meanwhile.
- Why three: a unit that works normally stays well below it.
- Rejected: a lower limit (it would bring back the questions that v0.2 removes), and stopping the unit (it may be right, only planned too small).

**A hidden Word or Excel that a script left open is closed.** A worker's script started Word to check the layout, and Word hung with the document open. Windows, not the script, owns such a Word, so Sutra didn't see it as the worker's: it refused to let the worker stop it, and it stayed open after the run. The worker couldn't save over its own file and delivered a second, nearly identical document. Now the worker may stop it, and Sutra closes it after the call.
- It is only the unit's if it was started for automation, has no window, and holds a document in the unit's own folder. The user's own Word never matches.
- This removes the "known limit" noted under 1 Runtime, for documents in the unit's folder.
- Rejected: closing every automated Word that started during the call (with several units running, it could be another's), and leaving unlisted files out of the delivery (workers do forget to list files that are needed).

**The self-check also reads the work as its reader would.** A document can be right and still hard to use: too dense, with the recommendation split over several conditions. The turn now asks for the answer first, and for the rest to be cut or moved to the end.
- Rejected: a word limit. The right length depends on the job.

**Plans say what the work needs before anyone looks at the money.** Whoever plans a unit (S3, a worker that splits, or S4 for a job one worker does) gives an estimate with a minimum, an expected and a high value, in the turn it already has. The turns that plan units for others no longer show the budget, because a planner that sees it plans to spend it: they hear only whether the plan fits, and by what share it doesn't. A worker still sees its own budget: it needs it to do its work. The estimate is never changed to match the money: what a unit gets is worked out separately (next entry). An estimate that makes no sense goes back once; after that the plan goes on and says the unit has none. Every estimate is an event (`estimate_recorded`).
- Also: the time plan now includes the splitting unit's own work after its children, and the unit's own share is kept by code instead of asking S3 for it.
- Rejected: a separate call for estimates (it costs money and has to read everything again); failing a plan over a bad estimate; filling in a missing one.

**A shortage of money is shown, never hidden in smaller numbers.** When a unit splits, `sutra/core/allocation.py` works out what each child gets: everyone's expected amount and one shared pot when there is enough; else every minimum first and an even step towards the expected amount. The plan is an event (`budget_planned`) with each child's grant and, when it is less than expected, the reason. When even the minimums don't fit, nothing starts yet: first comes what the units above don't need, then one replan, then the nearest unit above is asked for what it keeps for itself (its own S3 decides), and last the user. The user can add budget, go on anyway (recorded as their decision, `shortage_accepted`), not split, or stop.
- "Raise the budget" works the plan out again from the estimates, without a new call.
- A unit's own work and its pot are kept by code, so new units no longer set 15% aside. A child without an estimate gets an even share, and that 15% is then kept as before.
- A margin is kept once: a unit that splits doesn't keep what the pots above it already cover, at any depth.
- Replans may cost 5% of the project's budget together; after that a shortage goes straight to the user.
- Rejected: scaling every budget down to fit (it hid that the plan couldn't work), and letting S3 set the amounts.

**A working unit keeps what it still needs.** When a unit runs low, money comes first from what the units above haven't given out, then from finished units, then from the pots above, and last from working units: only what they hold above their own high estimate. Before, a working unit could lose everything it had left.
- A unit that used up its last top-up with nothing new delivered, checked or reported gets no more by itself. Its parent's S3 looks at it first, then the user. It hasn't yet been seen on a unit that was really stuck.
- A unit gives nothing while its own call runs, because that call may still spend it. Whoever needs that money waits for the call to end before the user is asked.
- When a unit asks for more than the units above it have, the user can add what is missing; the unit then gets all it asked for. Before, the card offered only to continue without it or to stop.
- Every plan and request that waits for the user gets its own question, also while another one is open on the same unit. Before, the second was dropped, and part of the user's change with it.
- "Add budget" adds what the card showed, never more. When that no longer covers what is missing, because more was used meanwhile, a new card says so and asks for the rest. The same goes for "Raise to $X" at the approval.
- New units of one change are planned together, so everyone's minimum comes before anyone's extra. A grant for a plan moves only what the plan is short of.
- A unit can't lift its own limit by estimating higher: its own estimate counts there only once a request with it was granted.
- What an event causes is stored together with the note that it was handled. Before, a crash between the two could add the user's budget twice.
- The limit on one unit is now twice its high estimate (that counts the bad case already), or three times its contract without one.
- Rejected: a new kind of call to diagnose a unit (the budget request already asks the right S3).

**Estimates see what similar work really took.** `sutra/library/outcomes.py` works out, from a finished run's events, what each unit was estimated, given and used (working, managing, joining, checking) and how it ended. The estimating prompt shows one line from it instead of a fixed one: verified units on similar work, the same model first, with the sample size. When nothing is comparable it says so.
- Left out: runs that aren't over, runs that only plan, demo runs, and units whose job was changed (they did two jobs). A copied project counts once. Failed, out-of-budget and interrupted units are kept apart and never shown as what work costs.
- Rejected: a second store for outcomes (the event log already has them); showing the old fixed numbers when nothing compares.

**A worker that needs more budget explains itself; code works out the amount.** `request_budget` now asks what is done, what is left, why the job takes more than was estimated, what happens without more, and a new estimate of the whole job. From that Sutra works out what it takes to finish, how much to ask for, and the least that helps (`allocation.request_terms`). A unit that has enough by its own estimate is told so at once and doesn't wait. The parent's S3 sees all of it, and a grant too small to help goes back once.
- Fixed: when the answer came before the asking turn's end was looked at, the worker got a "continue" turn as well as the turn for the answer: one paid call too many.
- Rejected: letting the worker name an amount (it doesn't know what its running turn costs, and it asked for round numbers).

**A change gives estimates, not amounts, and the old fixed limits are gone.** For a change, S3 estimates each part, also for a unit that exists; code works out what the unit gets and adds the part to its estimate. The warnings "less than $1 or 50 turns per unit" and the fixed 15% are removed: the plan's own result says what doesn't fit. When one unit does a job that something may stop it from doing well, the design says so whatever the budget is.
- Fixed: a human's answer that came before the turn's end was looked at also cost a second turn.
- Rejected: S3 naming an amount for a unit's part (it would need to see the budget, and then plans to spend it).

**Requirements can be traced.** When a unit splits, each child criterion says which of the unit's own criteria it helps to meet (`serves`), and the unit says which it keeps (`kept`) and how the parts become the whole (`join`). Code tells S3 once about a criterion nobody claims, or an id that doesn't exist; after that an unclaimed criterion is the splitting unit's own, so none is ever without an owner. The original words, from every level above, are shown to the worker, the judges of its split and its auditor. A contract review and a change keep the links. The run report has a table: who answers for each requirement, who helps, and what the audit saw.
- Why: the joined result could fail after every part had passed, because requirements became weaker on the way down.
- Everything except the three fields is derived from the log (`vsm/requirements.py`), so old projects load as before; their requirements simply count as the splitting unit's own.
- Rejected: copying the parent's words into each contract (two copies drift apart when one is changed), and refusing a split with an unclaimed criterion (it has an owner anyway).

**A requirement nobody could check is not a pass.** Each checked criterion says how it was checked: run, only read, or not possible. What couldn't be checked goes to the contract review by the unit above first, and otherwise to the user, who can accept it without a check, ask for another try or take what exists. When the work is checked again before they answer, the old question closes. Ready then names what was accepted unchecked.
- Why: work could pass with something nobody had tested.
- Known limit: whether "read" was enough where the check asks to run it is only in the auditor's prompt; code can't tell.
- Rejected: a separate record per requirement (contracts and audits in the log already say it).

**A passed check counts only for the inputs it was made with.** When the content of an interface a unit used changes, its next check is a real one.

**Stopping a unit no longer hangs the one above it.** The parent joins what exists and is told what is missing; the stopped unit gets no rework and no review; what fails only because of it goes to the user. Units that wait for its output stop too. Stopping a unit without a parent ends the project. A stop closes the unit's open questions, frees the budget it has left, and counts once. A stop from before this version reaches the parent when the project is opened.
- Known limit: a stop that an old log recorded only as an answer still hangs; stopping that unit again frees it.

**A split past the depth cap is refused in code.** The worker hears why and goes on. Before, the question to the user led nowhere after "continue". Projects that already hang on it are freed when opened.

**Conflicts and mismatches reach everyone they concern.** A conflict a worker raises goes to its parent's coordinator, and the ruling also reaches units that had finished: they work again (one extra turn each), and nothing is joined until they have looked. Files that didn't change keep the check they had. When two parts don't fit, the rework says once what holds for all of them (`agreed`), and every unit involved gets it.

**Contracts in prompts no longer show the budget.** Turns that need an amount get it in a line of its own; the others judged and planned by it.

**A split needs a limit that one worker has and a split solves.** One worker is the default, at the start and for a split proposed later, at every level. S4 says what stops one worker (`limits`, with evidence), the simplest `remedy`, and what one worker needs for the whole job (`alone`). Three limits can be a reason to split: too much work, too much to see at once, and too slow for a deadline or a wish for speed the user stated. The others (missing information or tool, a wrong requirement, a short budget, a fault that returns, a lost thread) have simpler remedies. The plan names the limit it answers.
- Why: a percentage says how hard a job is, not what stops one worker or whether dividing it would help.
- A plan without such a limit goes back once; so does "too slow" when the user's words show no hurry.
- When neither the plan nor S4 names such a limit after that, code doesn't split: at the start one worker does the job, later the proposal is refused with that reason. Either way what the plan settled is handed on. "Too slow" without a hurry stays S3's choice.
- When one worker does it although S4 named a limit, the design approval says so.
- A structure the user asked for needs no limit.
- too_slow needs the user's own words for the deadline, quoted in the evidence; the check works in any language.
- Rejected: a threshold on any number. The fit stays in the log as a measure of difficulty and decides nothing.

**What the parts share is settled in the plan.** A plan has `settled`: names, formats and choices several parts need, written exactly. S3 and the workers are told to settle first, and to let one worker finish when that does most of the job.
- Why: parts that each decide a shared thing decide it differently.
- Code writes it into the contract of every part, at every level: a part that splits hands on what it was given together with what its own plan settles. The unit that split sees it when it joins the parts, and so does its auditor.
- Known limit: a unit added later by a change doesn't get it from code; the planner writes there what that unit needs.

**A split is weighed once more when its plan exists.** S3 gets one more turn, `weigh_split`. It sees the limit, what is settled, and facts counted by code: what one worker needs, what the plan needs with the places there are, how many management calls the split adds, a part that alone serves every criterion, and how big the biggest part is beside the whole. It answers divide or not, with a reason. If not, one worker does the job and gets everything that was settled. The event is `split_weighed`.
- Why: what a split costs, and what is left to divide, can only be seen once there is a plan.
- A structure the user asked for isn't weighed.
- Rejected: code that decides from the numbers. They are estimates.

**The same split isn't judged twice.** When a unit's split was refused and it proposes one for the same limit with nothing new since (no check, no submission, no change to its contract, no decision that it should split), code refuses it without an agent call.
- Why: the answer would be the same, and each round costs two calls.

**One thing at a time from a worker.** A second split proposal, or a submission, is refused while its report or split is undecided. After a submission its check comes first.
- Why: a turn cut off by a restart proposed again, and both splits were carried out. A worker that reported a limit and submitted in one turn could finish the project, and its split then started units nobody would ever collect.

**A worker says what stops it, not what structure it wants.** The new tool `report_limit` takes the limit with its evidence, what is done, what is left and what was tried. Sutra adds facts from the log: how full the worker's context got, turns, what was spent and expected, failed checks, files, and earlier reports of the same kind. The S3 of the unit above picks the simplest remedy in one turn, `judge_limit`; a unit without a parent asks its own S3. The worker waits meanwhile and starts no other turn.
- The remedies: go on; guidance; a fresh worker; ask for more budget; a review of the contract; ask the user; propose a split, which is then judged like any other.
- A report of the same kind after "go on", with nothing new since, gets the same answer from code. After `limit_reports` reports by one worker (Settings, default 3) the user is asked.
- While a report is open the worker can't propose a split, ask for budget or report again. Stopping the unit closes the report.
- A worker with a sound plan may still propose a split directly. Without a limit that a split solves, the tool sends it back once.
- Why: a stuck worker had only a split, more budget or "blocked" to choose from, and most of what stops a worker needs none of these.
- Rejected: letting the worker choose the remedy. It sees only its own side.

**A fresh worker can take over a job.** The unit keeps its folder, contract and budget, but its next turn starts a new session with an empty memory. That turn says what stopped the old one, what it said is done and left, what it tried, the latest checks, and what to do now. The session's number comes from the log, so a restart finds the right one.
- Why: a worker with a memory full of wrong turns repeats them.

**The parts' checks are evidence for the check of the whole.** The auditor of a unit that split sees, for each of its criteria, which parts serve it and what their own auditors found. A check counts only while the part is still done and its criterion has the same words. The prompt says it is evidence and never a verdict: the unit's own criteria, in their own words, decide.
- Why: the auditor had to find again what was known, and couldn't see where nothing had been checked.

**The check of the whole can be focused.** The setting `parent_check` is `full` (default: every criterion again) or `focused`. Focused checks completely every criterion that the parts' checks don't fully show, and everything that crosses the parts. Of the others it takes a sample, with at least one criterion of each part, from the original evidence. A criterion outside the sample names the parts it rests on (`rests_on`), and code checks that it may. The run report shows it.
- A criterion can be sampled only if every part of it passed and its auditor really ran it, not only read it, and the unit doesn't keep it for itself.
- Rejected: accepting the parts' passes without a look. Parts can pass while the whole fails.

**A fault in the plan goes to whoever decided it.** The original requirements and the user's words stand above contracts, plans and decisions. When work follows what was agreed and that is wrong, the auditor fails it and says so in `plan_fault`. For a worker, the unit above reviews the contract, up to the usual two reviews. For a unit that split, S3 writes what holds instead in `agreed` and gives it to the units whose work changes.
- Why: a worker can't correct what it was told to do, and rework would bring the same fault back.

**What is agreed after a check holds for all the parts.** Before, a correction of the plan reached only the rework message, while every contract still held the old text. Now every worker, auditor and joining turn below that unit reads it after the contract, and it stands above what was settled while planning. A unit added by a change, a fresh worker, and one worker the user chose over a split also get what the plan settled.
- Why: a part that followed the correction would fail its check, and the parts would drift apart again.

**A refusal stands until something is new, in one rule for limits and splits:** a check, a submission, a contract, more budget, or the user's own words. A limit whose split was refused can't be answered with the same split again; S3 sees the refusal and picks another remedy. Work that passed its check can't report a limit.
- Why: the user's answer was overruled by code, and the same refused split was judged and paid for three times.

**A faulty split plan goes back to the unit that wrote it.** When a split is right but its plan isn't, S3 no longer writes the whole plan again. It rejects with `again` and says what must change; the unit corrects the plan and proposes again. After two times in a row a plan that can be used is taken as it is and weighed like any other, and an unusable one is refused. Old counter-proposals still open.
- Why: the unit knows the work best, and S3's answer stays short. Before, a plan rejected for its form couldn't be proposed again.

**What the user answers during the work counts as their words.** The answer to a worker's question reaches that unit, the units above and below it, and every auditor of theirs. The question's card is titled as a question.
- Why: an auditor failed right work because nobody had told it what the user had answered.

**Joining removes the folders it empties.** When a part renames or drops a folder, the old one goes from the joined result too.
- Why: an empty folder with an old name stayed, and nobody in the unit could remove it.

**A corrected summary is checked.** When work failed and comes back with the same files but another summary, the auditor checks it again, once. After that it counts as unchanged.
- Why: the auditor judges the summary too. A corrected one was taken for unchanged work, so finished work could never pass.

**A deadline is no criterion.** It stands in the goal. Where a criterion still names one and only the time is past, the auditor says so and the user decides. Too little time to check is no reason to rewrite or waive a criterion.
- Why: once the time is past, no rework can meet it, so the unit went round in circles.

**A stuck unit with no parent also offers "deliver what exists".** It ends the project and hands over the files, marked unfinished. A project that was stopped takes messages again: a change request goes on from its files.
- Why: the only choices were to go on or to stop, also when the files were good.

**What one script can do is one worker's job.** S4 counts the time to write and test the script, not the number of pieces, unless each piece needs reading or judgement.
- Why: many alike pieces looked like too much work, although a script makes them all in minutes.

**A decision is divided only while each part can be paid.** A unit's role may split its decision into as many parts as its money covers, at the cost of the biggest part so far. Otherwise one session does it all.
- Why: with little money left, all parts of a check were cut off, and their work was lost. One session goes on where it stopped.

**Tests are silent.** Agents run browsers headless and muted, never play sound, and close what they started.
- Why: they run on the user's own computer while the user works.

**The reasons are on screen.** The app, the run report and the observer's steps show what stops one worker and the evidence, the comparison of one worker with the split, and each reported limit with what was decided. Settings has "Problem reports per worker" and "Final check of split work".

**Old projects** open as before. Their analyses have no limits, and the recorded fit is still shown.
