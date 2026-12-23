# Sutra

Sutra turns a goal into a self-organising team of AI agents structured as a Viable System Model (Stafford Beer): every unit is a viable system that can unfold into child units when its task is too complex.

## Organisation

**Unit**:
Any node in the organisation tree. Every unit is a viable system with its own meta-system.
_Avoid_: node, agent, team

**Leaf unit**:
A unit with no child units. Only leaf units do the actual work.
_Avoid_: worker, S1 (as a standalone noun)

**Root unit**:
The top unit of a project's organisation tree, holding the project's identity.
_Avoid_: orchestrator, master agent

**Operational units (S1)**:
A unit's child units. S1 names a relation ("a unit's S1s"), not a kind of unit.
_Avoid_: "an S1", sub-agents

**Meta-system**:
A unit's S2–S5: the functions that coordinate, control, audit, adapt and hold identity for its operational units.
_Avoid_: management layer, supervisor

**S2 (Coordination)**:
The function that stops a unit's operational units from interfering with each other. It has no authority.
_Avoid_: scheduler, coordinator agent

**S3 (Control)**:
The function that allocates resources, signs contracts, judges split proposals and integrates children's work.
_Avoid_: manager, planner

**S3\* (Audit)**:
The function that independently checks deliverables against acceptance criteria instead of trusting reports.
_Avoid_: reviewer, tester, judge

**S4 (Intelligence)**:
The function that looks outward and forward: activities, axes, fit, impact and alternatives.
_Avoid_: researcher, strategist

**S5 (Identity)**:
The function that holds the unit's identity and policy and settles what S3 and S4 can't.
_Avoid_: CEO, boss

**Identity statement**:
A one-paragraph definition of what a unit transforms, for whom and within which limits, built with TASCOI.
_Avoid_: mission, goal summary

**Split**:
A unit unfolding its task into child units, proposed by the unit and judged by its parent's S3.
_Avoid_: spawn, fork, decomposition

**Axis**:
Something that changes who should do the work, or how, as you move along it: skill, audience, place. Named by S4, never picked from a fixed list.
_Avoid_: complexity driver, dimension

**Fit**:
The chance that one unit does its whole job well, alone. At 80% or more it does; below that, it splits along the main axis.
_Avoid_: rubric score, complexity

**Split proposal**:
A request to split, listing the child units, the axis, the reason, an estimate per child and of the unit's own work, commitments and interfaces.
_Avoid_: spawn request

## Commitments and resources

**Contract**:
The agreement between a parent's S3 and a child unit: goal, acceptance criteria, budget bundle and interfaces.
_Avoid_: task, assignment, ticket

**Acceptance criteria**:
The concrete conditions, fixed in a contract, that S3* checks a deliverable against.
_Avoid_: definition of done, requirements

**Budget bundle**:
Estimated cost, agent turns and wall-clock time. Cost and turns are carved from the parent's and are used up. Time is a deadline the whole project shares, not a balance: handing it on takes nothing from the giver, and a unit's own seconds are an estimate, never a cut-off.
_Avoid_: quota, credits, tokens

**Estimate**:
What a unit's whole job needs to be done well, what is already spent included: a minimum, an expected and a high amount. It is never changed to match the budget.
_Avoid_: request, quote

**Grant**:
The cost and turns a unit actually gets. It equals the expected amount when the budget allows it, and is never more because there is plenty.
_Avoid_: estimate, share

**Protected amount**:
What a unit that splits keeps from its children: its own remaining work plus the shared contingency.
_Avoid_: own share, holdback

**Shared contingency**:
One amount a parent keeps for whichever of its units runs over. It is as large as the biggest gap between expected and high among its units, where units that share a risk count together. In code: `pot`, and `reserve` in a unit's budget.
_Avoid_: buffer, slack, a reserve per unit

**Shortage**:
What is missing for the expected amounts, said for cost and turns separately. When not even the minimums fit, the plan is not feasible, and says so.
_Avoid_: scaling, cut

**Interface**:
A declared artifact one operational unit provides to another through S2, registered when a split is approved.
_Avoid_: API (unless it literally is one), handoff

**Decision board**:
The shared record of decisions in force within a unit, presented to its operational units without authors.
_Avoid_: blackboard, shared memory

## Policy and signals

**Organisation policy**:
Rules set once by the user or company that bind every project: permissions, limits, forbidden actions.
_Avoid_: global config, settings

**Goal brief**:
The per-project statement of scope, definition of done and things that must not be done.
_Avoid_: prompt, requirements doc

**Child identity**:
A child unit's policy, written by its parent's S5, that may only narrow its parent's policy.
_Avoid_: sub-policy

**Algedonic signal**:
An alert that bypasses the normal channels and escalates a critical condition to the human.
_Avoid_: alert, error, exception

**Escalation**:
A normal upward request for a decision a unit can't make itself, handled by its parent's meta-system.
_Avoid_: algedonic signal (which bypasses levels)

## Unit states

**Working**:
The unit is producing or reworking its deliverable.

**Delivered**:
The unit's own S3* has passed its deliverable.

**Accepted**:
The parent's S3* has passed the deliverable as part of the parent's work.

**Final**:
The root's deliverable has been accepted; nothing below it is pending.
_Avoid_: done, complete (ambiguous across levels)

## Projects

**Project**:
One goal, one workspace and its single organisation, open for follow-ups for as long as it exists.
_Avoid_: run (in v1), job, session

**Workspace**:
The folder a project's units work in; the boundary of what Sutra may touch.
_Avoid_: repo, directory, sandbox

**Intake**:
The opening of a project: clarifying questions, identity statement and first structure, ending in the user's approval.
_Avoid_: onboarding, setup

**Follow-up**:
Any message the user sends to a project after intake, classified as a question or a change request.
_Avoid_: prompt, chat message

**Question**:
A follow-up answered from the project's state and history, starting no work.

**Change request**:
A follow-up that asks for new or changed work, queued and approved before it runs.
_Avoid_: feature request, follow-up task

**Deliverable manifest**:
The root's audited list of what a project produced and how each item is opened or run.
_Avoid_: output list, artifacts file

**Library**:
What finished projects left behind (deliverables, methods and lessons), shared by every project on this computer.
_Avoid_: memory, cache, knowledge base

**Reuse**:
S4's decision to use or adapt a library item in a new project; the project gets its own read-only copy.
_Avoid_: import, recall

**Run report**:
The account of how a project's organisation formed and performed: identity, tree, splits, conflicts, rework and budget.
_Avoid_: log, summary
