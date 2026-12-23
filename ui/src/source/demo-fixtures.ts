import type { DesignPlan, Role } from '@/contracts/types'
import type { SutraEvent } from '@/model/events'

/**
 * Generated recordings for the VSM view's demo and tests (docs/vsm-view.md):
 * - `vsm`: one project with every interaction the diagram shows: contract, submission, audit pass
 *   and fail, rework, split, alarm, approval, plus coordination, an interface and a question;
 * - `big`: a 50-unit organisation (1 + 7 + 42), still running, for performance.
 * They play through the mock like the recorded fixtures.
 */

type Fields = Record<string, unknown>
const amount = (cost_usd: number, turns: number) => ({ cost_usd, turns, seconds: 0 })
const POLICY = { kind: 'child_identity', rules: [], forbidden: ['Spend money'], allowed_connectors: [], outbound_requires_approval: true, scope: '' }

class Recording {
  readonly events: SutraEvent[] = []
  private t: number
  private seq = 0
  private calls = 0
  readonly projectId: string
  constructor(projectId: string, start: string) {
    this.projectId = projectId
    this.t = Date.parse(start)
  }
  add(type: string, unitId: string | null, fields: Fields = {}, gapMs = 1200) {
    this.t += gapMs
    this.events.push({ seq: ++this.seq, ts: new Date(this.t).toISOString(), project_id: this.projectId, unit_id: unitId, type, ...fields } as unknown as SutraEvent)
    return this.seq
  }
  /** A whole agent call: started, finished, charged. */
  call(unit: string, role: Role, purpose: string, ms = 6000, opts: { model?: string; ok?: boolean } = {}) {
    const id = this.start(unit, role, purpose, opts.model)
    this.finish(unit, role, id, ms, opts.ok ?? true)
  }
  start(unit: string, role: Role, purpose: string, model = role === 'leaf' ? 'sonnet' : role === 's2' ? 'haiku' : 'opus', link: Fields = {}) {
    const id = `c${++this.calls}`
    this.add('agent_call_started', unit, { call_id: id, role, session_id: `s-${unit}-${role}`, model, purpose, ...link }, 400)
    return id
  }
  finish(unit: string, role: Role, callId: string, ms: number, ok = true) {
    this.add('agent_call_finished', unit, { call_id: callId, role, ok, cost_usd: 0.04, turns: 5, duration_ms: ms, error: ok ? '' : 'the call failed' }, ms)
    this.add('budget_consumed', unit, { role, amount: { cost_usd: 0.04, turns: 5, seconds: Math.round(ms / 1000) } }, 100)
  }
  unit(id: string, parent: string | null, depth: number, title: string, budget: Fields, goal: string, criteria: string[]) {
    this.add('unit_created', id, { parent_id: parent, depth, title, path: parent ? `units/root/${id}` : 'units/root', policy: POLICY }, 500)
    this.add('budget_allocated', id, { from_unit_id: parent, amount: budget, reserve: amount(0, 0) }, 200)
    if (parent) this.add('child_identity_written', id, { policy: { ...POLICY, scope: goal }, written_by: parent }, 200)
    this.contract(id, goal, criteria)
  }
  contract(id: string, goal: string, criteria: string[], gap = 300) {
    this.add('contract_signed', id, { contract: { id: `k-${id}`, unit_id: id, goal, acceptance: criteria.map((d, i) => ({ id: `c${i + 1}`, description: d, check: '' })), budget: B.small, provides: [], consumes: [], notes: '' } }, gap)
  }
  /** S3* splits its own audit; the last part splits again into `inner`. */
  splitAudit(unit: string, axis: string, reason: string, titles: string[], inner: string[]) {
    const brief = (t: string) => ({ title: t, brief: `Check every page on ${t.toLowerCase()}`, covers: ['c1', 'c2'] })
    const top = this.start(unit, 's3*', 'audit')
    this.finish(unit, 's3*', top, 3000)
    this.add('role_split', unit, { call_id: top, role: 's3*', purpose: 'audit', split: { axis, reason, parts: titles.map(brief) } }, 50)
    const run = (parent: string, label: string, t: string) => this.start(unit, 's3*', `${label}: ${t}`, 'sonnet', { parent_call_id: parent, part: t })
    const calls = titles.map((t) => run(top, 'audit', t))
    const last = calls.pop()!
    this.finish(unit, 's3*', last, 2000)
    const lastTitle = titles.at(-1)!
    this.add('role_split', unit, { call_id: last, role: 's3*', purpose: `audit: ${lastTitle}`, split: { axis: 'kind of check', reason: 'Drawing mechanisms and checking spectra need different tools', parts: inner.map(brief) } }, 50)
    calls.push(...inner.map((t) => run(last, `audit: ${lastTitle}`, t)))
    calls.forEach((c, i) => this.finish(unit, 's3*', c, 9000 + 4000 * i))
  }
  audit(auditor: string, subject: string, level: 'unit' | 'parent' | 'root', results: boolean[], summary: string, reworkFor: string[] = [], better: string[] = []) {
    this.add('audit_completed', auditor, {
      result: { unit_id: subject, level, passed: results.every(Boolean), results: results.map((p, i) => ({ criterion_id: `c${i + 1}`, passed: p, evidence: p ? 'checked' : 'missing' })), summary, rework_for: reworkFor, could_be_better: better },
    })
    this.add('check_recorded', subject, { level, passed: results.every(Boolean) }, 300)
  }
}

const B = {
  root: { cost_usd: 8, turns: 500, seconds: 6000 },
  mid: { cost_usd: 2.5, turns: 150, seconds: 1800 },
  small: { cost_usd: 0.9, turns: 50, seconds: 600 },
}

/** An estimate: minimum, expected and high, each [dollars, turns, seconds]. */
function est(min: number[], mid: number[], high: number[], work: string[], more: Fields = {}): Fields {
  const [minimum, expected, top] = [min, mid, high].map(([cost_usd, turns, seconds]) => ({ cost_usd, turns, seconds }))
  return { minimum, expected, high: top, activities: work.map((w) => ({ driver: 'volume', work: w })), basis: 'breakdown', ...more }
}
const E = {
  notes: est([1.5, 90, 900], [2.5, 150, 1800], [3.5, 210, 2700], ['Twelve topic pages', 'checking each against the syllabus'], { uncertainty: 'sources may be hard to find', assumptions: 'One page per topic', shared_risks: ['syllabus changes'] }),
  practice: est([1.5, 90, 900], [2.5, 150, 1800], [3, 180, 2400], ['120 questions', '240 flashcards'], { uncertainty: 'more rounds to get the questions right' }),
  style: est([0.4, 20, 300], [0.6, 40, 600], [0.8, 50, 900], ['One stylesheet and a sample page'], { basis: 'past_outcomes', evidence: 'Two finished style guides cost $0.50 and $0.65' }),
  cards: est([0.8, 40, 400], [1.6, 80, 900], [2, 100, 1200], ['240 cards', 'a second pass on organic chemistry'], { basis: 'observed_rates' }),
  practiceOwn: est([0.2, 20, 200], [0.4, 40, 400], [0.6, 60, 600], ['Checking both parts', 'joining them']),
}

function project(r: Recording, name: string, budget: Fields) {
  r.add('project_created', null, {
    name,
    goal: name,
    workspace: `C:/work/${r.projectId}`,
    budget,
    goal_brief: { ...POLICY, kind: 'goal_brief', scope: name },
    organisation_policy: { ...POLICY, kind: 'organisation', rules: ['Be honest about uncertainty'] },
  }, 0)
}

function vsmDemo(): SutraEvent[] {
  const r = new Recording('p-vsm', '2026-12-17T09:00:00Z')
  const root = 'u-root'
  project(r, 'Build a study kit for a chemistry exam', B.root)
  r.unit(root, null, 0, 'Root', B.root, 'A study kit for the chemistry exam', ['Notes cover every topic', 'A quiz and flashcards to practise'])
  // Intake: Policy asks, you answer; identity, analysis, design, your approval.
  r.call(root, 's5', 'intake questions', 5000)
  r.add('intake_questions_asked', root, { questions: { questions: [{ question: 'Which exam board?', why: 'Topics differ' }] } })
  r.add('intake_answered', root, { answers: ['AQA A-level'] }, 3000)
  r.call(root, 's5', 'identity', 5000)
  r.add('identity_proposed', root, { identity: { tascoi: { transformation: 'Syllabus into a study kit', actors: ['Sutra units'], suppliers: ['Syllabus'], customers: ['Student'], owners: ['Student'], interveners: [] }, statement: 'Turns the AQA chemistry syllabus into notes, a quiz and flashcards.' } })
  r.call(root, 's4', 'activities and complexity drivers', 6000)
  const analysis = { activities: [{ name: 'Notes', description: 'Topic notes' }, { name: 'Practice', description: 'Quiz and flashcards' }, { name: 'Style guide', description: 'One look for everything' }], axes: [{ name: 'craft', evidence: 'Explaining, testing and design are different skills' }, { name: 'topic', evidence: 'Twelve topics, all alike' }], fit: { chance: 55, reason: 'One worker would have to write, test and design for twelve topics at once' }, notes: '', affected_unit_ids: [],
    limits: [{ kind: 'too_much_work', evidence: 'Twelve topic pages, 120 questions and 240 flashcards, each checked against the syllabus.', threatens: ['Notes cover every topic'] }],
    remedy: 'split',
    alone: est([3, 200, 3600], [4.6, 300, 6600], [6.5, 420, 9000], ['Notes, quiz and flashcards one after another']),
  }
  r.add('analysis_recorded', root, { analysis })
  r.call(root, 's3', 'first structure', 6000)
  const child = (key: string, title: string, goal: string, estimate: Fields | null = null) => ({ key, title, goal, estimate, acceptance: [{ id: 'c1', description: `${title} done`, check: '' }], budget: B.mid, provides: [], consumes: [] })
  const structure = { unit_id: root, reason: 'Notes and practice are separate crafts; both need the same look, so that comes first.', driver: 'craft', order: 'Style guide first; then Notes and Practice at the same time.', children: [child('notes', 'Notes', 'Notes for every topic', E.notes), child('practice', 'Practice', 'A quiz and flashcards', E.practice), child('style', 'Style guide', 'One style for the kit', E.style)], interfaces: [], keep_completed_work: '' }
  Object.assign(structure, { limit: analysis.limits[0], settled: 'Topics are numbered as in the syllabus; every part uses the same stylesheet.' })
  r.add('split_weighed', root, { decided_by: root, weighing: {
    divide: true, left: 'Nearly all of it: only names and the look are settled.', buys: 'The kit is ready in half the time, and each part gets full attention.',
    reason: 'The parts hardly depend on each other, and each is much more work than planning and joining them.',
    alone: { cost_usd: 4.6, turns: 300, seconds: 6600 }, divided: { cost_usd: 6.5, turns: 400, seconds: 3300 }, extra_calls: 9,
  } })
  const plan = {
    own: amount(0.9, 60), pot: amount(1, 60), unallocated: amount(0.5, 40),
    cases: { cost_usd: 'expected', turns: 'expected' }, short: amount(0, 0), short_minimum: amount(0, 0),
    units: [{ key: 'notes', grant: amount(2.5, 150) }, { key: 'practice', grant: amount(2.5, 150) }, { key: 'style', grant: amount(0.6, 40) }],
  }
  r.add('design_proposed', root, { analysis, contract: { id: 'k-root', unit_id: root, goal: 'A study kit', acceptance: [{ id: 'c1', description: 'Notes cover every topic', check: '' }], budget: B.root, provides: [], consumes: [], notes: '' }, structure, plan })
  r.add('approval_requested', root, { approval_id: 'ap-design', kind: 'design', title: 'Approve identity and first structure', detail: '3 units: Notes, Practice, Style guide', tool_name: null, tool_input: null, options: [], change_request_id: null, signal_id: null })
  r.add('approval_resolved', root, { approval_id: 'ap-design', approved: true, scope: null, choice: '', note: '' }, 4000)
  r.add('design_decided', root, { approved: true, edit_notes: '' })
  r.contract(root, 'A study kit for the chemistry exam', ['Notes cover every topic', 'A quiz and flashcards to practise'])
  r.add('unit_kind_changed', root, { kind: 'viable' })
  r.add('project_status_changed', null, { status: 'running', reason: '' })
  // The split: three children, each with its identity and contract.
  r.add('budget_planned', root, { ...plan, units: plan.units.map(({ key, grant }) => ({ unit_id: `u-${key}`, estimate: E[key as 'notes'], grant, reason: '' })) })
  r.unit('u-notes', root, 1, 'Notes', B.mid, 'Notes for every topic', ['Every syllabus topic has a page', 'Sources are cited'])
  r.unit('u-practice', root, 1, 'Practice', B.mid, 'A quiz and flashcards', ['A quiz per topic', 'Flashcards per topic'])
  r.unit('u-style', root, 1, 'Style guide', { cost_usd: 0.6, turns: 40, seconds: 600 }, 'One style for the kit', ['A stylesheet the others use'])
  const estimated = (id: string, by: string, estimate: Fields, reason: string, more: Fields = {}) =>
    r.add('estimate_recorded', id, { estimate, own_work: false, by_unit_id: by, by_role: 's3', reason, revises: null, ...more }, 50)
  estimated('u-notes', root, E.notes, 'First structure')
  estimated('u-practice', root, E.practice, 'First structure')
  estimated('u-style', root, E.style, 'First structure')
  r.add('interface_registered', root, { interface: { id: 'i-style', name: 'Style sheet', description: 'Shared CSS', path: 'units/root/_interfaces/i-style/style.css', shape: {}, provider: 'u-style', consumers: ['u-notes', 'u-practice'] } })
  r.call(root, 's2', 'brief the units', 3000)
  r.add('s2_message_posted', root, { topic: 'kick-off', text: 'Use the style sheet from Style guide once it is published.', delivered_to: ['u-notes', 'u-practice', 'u-style'] })
  // Style guide works, submits, passes its own audit, publishes the interface.
  r.call('u-style', 'leaf', 'work', 8000)
  r.add('deliverable_submitted', 'u-style', { summary: 'Stylesheet ready', paths: ['output/style.css'] })
  r.call('u-style', 's3*', 'audit', 4000)
  r.audit('u-style', 'u-style', 'unit', [true], 'The stylesheet is complete')
  r.add('unit_state_changed', 'u-style', { state: 'delivered', reason: '' })
  r.add('interface_published', root, { interface_id: 'i-style', path: 'units/root/_interfaces/i-style/style.css', valid: true, problems: [] })
  // Notes needs your permission to fetch the syllabus.
  const fetch = r.start('u-notes', 'leaf', 'work')
  r.add('approval_requested', 'u-notes', { approval_id: 'ap-fetch', kind: 'permission', title: 'Fetch the AQA syllabus', detail: 'WebFetch https://www.aqa.org.uk/…', tool_name: 'WebFetch', tool_input: { url: 'https://www.aqa.org.uk/' }, options: [], change_request_id: null, signal_id: null })
  r.add('approval_resolved', 'u-notes', { approval_id: 'ap-fetch', approved: true, scope: 'unit', choice: '', note: '' }, 3500)
  r.finish('u-notes', 'leaf', fetch, 9000)
  r.add('deliverable_submitted', 'u-notes', { summary: 'Notes for 12 topics', paths: ['output/notes.md'] })
  r.call('u-notes', 's3*', 'audit', 4000)
  r.audit('u-notes', 'u-notes', 'unit', [true, true], 'Every topic has a page')
  r.add('unit_state_changed', 'u-notes', { state: 'delivered', reason: '' })
  // Root's Auditor fails Notes: rework.
  r.call(root, 's3*', 'audit Notes', 5000)
  r.audit(root, 'u-notes', 'parent', [true, false], 'No sources section', ['u-notes'])
  r.add('rework_routed', root, { from_unit_id: root, to_unit_id: 'u-notes', reason: 'Add a sources section to every page' })
  r.add('unit_state_changed', 'u-notes', { state: 'working', reason: 'rework: add sources' })
  r.add('reserve_drawn', 'u-notes', { from_unit_id: root, amount: { cost_usd: 0.1, turns: 8, seconds: 120 }, reason: 'rework' })
  // Practice asks to split; root's Manager approves; Practice gets two children.
  r.call('u-practice', 's4', 'activities', 4000)
  r.add('split_proposed', 'u-practice', { proposal: { unit_id: 'u-practice', reason: 'Quiz and flashcards are separate crafts', driver: 'craft', order: 'Both at the same time.', children: [child('quiz', 'Quiz', 'A quiz per topic'), child('cards', 'Flashcards', 'Flashcards per topic')], interfaces: [], keep_completed_work: '', limit: { kind: 'too_slow', evidence: 'You need the kit this week; one after another, quiz and cards take 50 minutes.', threatens: ['c1', 'c2'] }, settled: 'Quiz and cards use the same topic names.' }, mid_work: false })
  r.call(root, 's3', 'judge split', 5000)
  r.add('split_weighed', 'u-practice', { decided_by: root, weighing: {
    divide: true, left: 'All questions and all cards.', buys: 'Both are ready 20 minutes sooner.', reason: 'They can be made at the same time and share only the topic names.',
    alone: { cost_usd: 2.5, turns: 150, seconds: 3000 }, divided: { cost_usd: 2.9, turns: 175, seconds: 1800 }, extra_calls: 7,
  } })
  r.add('split_decided', 'u-practice', { verdict: { scores: [], fit: { chance: 60, reason: 'A quiz that tests well and cards that stick need different thinking' }, axis: 'craft', verdict: 'approve', reason: 'Independent crafts, little coordination', counter: null }, decided_by: root })
  r.add('unit_kind_changed', 'u-practice', { kind: 'viable' })
  r.add('budget_planned', 'u-practice', {
    own: amount(0.4, 40), pot: amount(0.2, 5), unallocated: amount(0, 0),
    cases: { cost_usd: 'minimum', turns: 'minimum' }, short: amount(0.7, 30), short_minimum: amount(0, 0),
    units: [
      { unit_id: 'u-quiz', estimate: null, grant: amount(0.9, 50), reason: "no estimate: an even share of what isn't kept" },
      { unit_id: 'u-cards', estimate: E.cards, grant: amount(0.9, 50), reason: 'money: between its minimum and what is expected; turns: between its minimum and what is expected' },
    ],
  })
  r.unit('u-quiz', 'u-practice', 2, 'Quiz', B.small, 'A quiz per topic', ['10 questions per topic'])
  r.unit('u-cards', 'u-practice', 2, 'Flashcards', B.small, 'Flashcards per topic', ['Cards for every key term'])
  estimated('u-cards', 'u-practice', E.cards, 'The split of Practice')
  estimated('u-practice', 'u-practice', E.practiceOwn, 'What it still does itself after the split', { own_work: true })
  // Coordination inside Practice: a conflict found and settled.
  r.add('board_decision_posted', 'u-quiz', { decision: { id: 'b1', text: 'Topics use the syllabus numbering', tag: 'decision', posted_by: 'u-quiz' }, board_of: 'u-practice' })
  r.add('board_decision_posted', 'u-cards', { decision: { id: 'b2', text: 'Topics named by title only', tag: 'decision', posted_by: 'u-cards' }, board_of: 'u-practice' })
  r.call('u-practice', 's2', 'decision conflict check', 3000)
  r.add('conflict_raised', 'u-practice', { conflict: { id: 'cf1', description: 'Numbering vs titles', unit_ids: ['u-quiz', 'u-cards'], proposed_fix: 'Number and title', needs_contract_change: false }, detected_by: 'auto_check' })
  r.add('conflict_resolved', 'u-practice', { conflict_id: 'cf1', resolution: 'Use "3.1 Atomic structure" everywhere', escalated_to_s3: false, replaces: ['b1', 'b2'] })
  // Notes reworks and passes.
  r.call('u-notes', 'leaf', 'rework: add sources', 7000)
  r.add('deliverable_submitted', 'u-notes', { summary: 'Sources added to every page', paths: ['output/notes.md'] })
  r.call(root, 's3*', 'audit Notes', 4000)
  r.audit(root, 'u-notes', 'parent', [true, true], 'Sources cited throughout')
  r.add('unit_state_changed', 'u-notes', { state: 'accepted', reason: '' })
  // Quiz works; Flashcards runs low on budget: the alarm goes straight to you.
  // Quiz can't go on: it says what stops it, and Practice's Manager decides.
  r.call('u-quiz', 'leaf', 'work', 8000)
  r.add('limit_reported', 'u-quiz', {
    report_id: 'lr-1', limit: { kind: 'missing_information', evidence: "The syllabus doesn't say which equations students must know by heart.", threatens: ['c1'] },
    done: '84 questions for the topics without equations.', left: '36 questions on energetics and kinetics.', tried: 'Searched the syllabus and two past papers.',
    facts: { context_used: 61000, context_window: 1000000, turns: 5, spent: amount(0.04, 5), expected: null, failed_checks: 0, same_failure: [], files: 1, refused_before: 0 },
  })
  r.call('u-practice', 's3', 'judge limit', 4000)
  r.add('limit_decided', 'u-quiz', { report_id: 'lr-1', remedy: 'guide', reason: 'The exam board publishes this, so nobody has to be asked.', guidance: 'The data sheet at the back of the exam lists the equations that are given. Test every other one.', decided_by: 'u-practice' })
  r.call('u-quiz', 'leaf', 'work', 6000)
  r.add('deliverable_submitted', 'u-quiz', { summary: 'Quiz with 120 questions', paths: ['output/quiz.md'] })
  r.call('u-cards', 'leaf', 'work', 9000)
  r.add('algedonic_signal_raised', 'u-cards', { signal_id: 'sig1', trigger: 'low_budget', detail: 'low on turns', }, 600)
  r.add('approval_requested', 'u-cards', { approval_id: 'ap-sig1', kind: 'signal', title: 'Flashcards is low on turns', detail: 'Grant 20 more turns from the reserve?', tool_name: null, tool_input: null, options: ['grant', 'deny'], change_request_id: null, signal_id: 'sig1' })
  r.add('approval_resolved', 'u-cards', { approval_id: 'ap-sig1', approved: true, scope: null, choice: 'grant', note: '' }, 4000)
  r.call('u-cards', 'leaf', 'finish the cards', 5000)
  r.add('deliverable_submitted', 'u-cards', { summary: '240 flashcards', paths: ['output/cards.csv'] })
  // Practice audits its children, integrates, submits up.
  // Twelve topics are too much for one audit: the Auditor splits it, and one part splits again.
  r.splitAudit('u-practice', 'topic group', '120 questions and 240 cards to check against the syllabus are too much for one go', ['Physical chemistry', 'Inorganic chemistry', 'Organic chemistry'], ['Mechanisms', 'Analysis'])
  r.audit('u-practice', 'u-quiz', 'parent', [true], 'Quiz complete')
  r.audit('u-practice', 'u-cards', 'parent', [true], 'Cards complete')
  r.call('u-practice', 's3', 'integrate', 4000)
  r.add('integration_completed', 'u-practice', { summary: 'Quiz and cards share topic numbering' })
  r.add('deliverable_submitted', 'u-practice', { summary: 'Quiz and flashcards', paths: ['output/practice/'] })
  r.call(root, 's3*', 'audit Practice', 4000)
  r.audit(root, 'u-practice', 'parent', [true, true], 'Practice complete')
  // A question from you, answered by Policy.
  r.add('follow_up_received', null, { follow_up_id: 'f1', text: 'Why split Practice?', budget: null })
  r.call(root, 's5', 'classify follow-up', 3000)
  r.add('follow_up_classified', null, { follow_up_id: 'f1', classification: { kind: 'question', reason: 'Asks about a decision', identity_change: false }, overridden_by_user: false })
  r.add('question_answered', null, { follow_up_id: 'f1', answer: 'Quiz writing and flashcards are different crafts, so each got its own unit.' })
  // Root integrates and the project is ready.
  r.call(root, 's3', 'integrate', 5000)
  r.add('integration_completed', root, { summary: 'Kit assembled' })
  r.audit(root, root, 'root', [true, true], 'The whole kit holds together', [], ['Add a one-page exam plan at the front', 'Give each wrong quiz answer a one-line explanation'])
  for (const u of ['u-quiz', 'u-cards', 'u-practice', 'u-notes', 'u-style', root]) r.add('unit_state_changed', u, { state: 'final', reason: '' }, 200)
  r.add('deliverable_manifest_written', null, { manifest: { items: [{ name: 'Study kit', type: 'document', entry_point: 'output/notes.md', run_command: '', setup_steps: [], serve_command: '', description: '' }], summary: 'Notes, quiz and flashcards' } })
  r.add('project_status_changed', null, { status: 'ready', reason: '' })
  return r.events
}

/** 1 root, 7 departments, 6 teams each: 50 units, with work in flight. */
function bigOrg(): SutraEvent[] {
  const r = new Recording('p-big', '2026-12-17T08:00:00Z')
  const root = 'u-root'
  project(r, 'Plan a city food festival', B.root)
  r.unit(root, null, 0, 'Root', B.root, 'A city food festival plan', ['A complete plan'])
  r.add('unit_kind_changed', root, { kind: 'viable' })
  r.add('project_status_changed', null, { status: 'running', reason: '' })
  const depts = ['Venues', 'Vendors', 'Music', 'Safety', 'Marketing', 'Volunteers', 'Finance']
  const teams = ['Research', 'Shortlist', 'Contracts', 'Schedule', 'Budget', 'Review']
  depts.forEach((d, i) => {
    const id = `u-d${i}`
    r.unit(id, root, 1, d, B.mid, `${d} for the festival`, [`${d} plan complete`])
    r.add('unit_kind_changed', id, { kind: 'viable' })
    teams.forEach((t, j) => r.unit(`${id}-${j}`, id, 2, `${d} ${t.toLowerCase()}`, B.small, `${t} for ${d.toLowerCase()}`, [`${t} done`]))
  })
  // Work across the organisation: most teams finish and pass; some are still at it.
  depts.forEach((_, i) => {
    teams.forEach((_t, j) => {
      const id = `u-d${i}-${j}`
      if ((i + j) % 4 === 3) return
      r.call(id, 'leaf', 'work', 3000 + j * 400)
      r.add('deliverable_submitted', id, { summary: 'Done', paths: [] }, 300)
      r.audit(`u-d${i}`, id, 'parent', [j % 5 !== 4], j % 5 !== 4 ? 'Complete' : 'Missing figures', j % 5 !== 4 ? [] : [id])
    })
  })
  depts.forEach((_, i) => {
    if (i % 2 === 0) r.start(`u-d${i}-${(i + 3) % 6}`, 'leaf', 'work')
    if (i % 3 === 0) r.start(`u-d${i}`, 's3', 'integrate')
  })
  r.start(root, 's4', 'review progress')
  return r.events
}

/** The same project on $3: it waits at an approval whose plan doesn't fit. */
function shortOfMoney(vsm: SutraEvent[]): SutraEvent[] {
  const plan = vsm.slice(0, vsm.findIndex((e) => e.type === 'approval_resolved'))
  const text = JSON.stringify(plan).replaceAll('p-vsm', 'p-short').replaceAll('Build a study kit for a chemistry exam', 'Build a study kit on a small budget')
  const events = JSON.parse(text.replaceAll(JSON.stringify(B.root), JSON.stringify({ cost_usd: 3, turns: 250, seconds: 6000 }))) as SutraEvent[]
  const fixes = [
    { kind: 'raise_budget' as const, label: 'Raise to $7.50 (expected need)', budget: { cost_usd: 7.5, turns: 460, seconds: 6000 } },
    { kind: 'use_units' as const, label: 'Use fewer units (2)', units: 2 },
  ]
  const under = 'money: under its minimum; turns: between its minimum and what is expected'
  const shares: DesignPlan = {
    own: amount(0.45, 32), pot: amount(0, 5), unallocated: amount(0, 2),
    cases: { cost_usd: 'not_feasible', turns: 'minimum' }, short: amount(4.5, 210), short_minimum: amount(1, 0),
    units: [{ key: 'notes', grant: amount(1.125, 95), reason: under }, { key: 'practice', grant: amount(1.125, 95), reason: under }, { key: 'style', grant: amount(0.3, 21), reason: under }],
  }
  return events.map((e) => (e.type === 'design_proposed' ? { ...e, plan: shares, warnings: [{ code: 'not_feasible', text: 'The budget is $1.00 short of the least this plan needs.', fixes }] } : e))
}

/** The same project, where Flashcards asks for more than the units above it have: the request waits for you. */
function askForMore(vsm: SutraEvent[]): SutraEvent[] {
  const before = vsm.slice(0, vsm.findIndex((e) => e.type === 'algedonic_signal_raised'))
  const events = JSON.parse(JSON.stringify(before).replaceAll('p-vsm', 'p-ask').replaceAll('Build a study kit for a chemistry exam', 'Build a study kit that needs more budget')) as SutraEvent[]
  const { seq, ts } = events.at(-1)!
  const unit = 'u-cards'
  const estimate = est([1.3, 70, 700], [1.7, 90, 1000], [2.1, 110, 1300], ['240 cards', 'redrawing the organic chemistry cards'], { basis: 'observed_rates' })
  const reason = 'Organic chemistry needs a drawing on every card; the estimate counted text only.'
  const detail = 'The request of Flashcards needs more budget than the units above it have left'
  const more = [
    { type: 'estimate_recorded', estimate, own_work: false, by_unit_id: unit, by_role: 'leaf', reason, revises: null },
    { type: 'budget_requested', request_id: 'br-1', amount: amount(0.8, 40), least: amount(0.4, 20), estimate, reason, done: '150 of 240 cards, checked against the syllabus.', left: '90 organic chemistry cards.', if_refused: 'The organic chemistry topics have no cards.' },
    { type: 'algedonic_signal_raised', signal_id: `sig-${seq! + 2}-0`, trigger: 'limit_exceeded', detail },
    { type: 'approval_requested', approval_id: `ap-sig-${seq! + 2}-0`, kind: 'signal', title: 'Not enough budget', detail, tool_name: null, tool_input: { top_up: amount(0.8, 40), amount: amount(0.8, 40), request_id: 'br-1' }, options: ['add budget', 'go on without it', 'stop'], change_request_id: null, signal_id: null },
  ]
  return [...events, ...more.map((e, i) => ({ seq: seq! + 1 + i, ts, project_id: 'p-ask', unit_id: unit, ...e }) as unknown as SutraEvent)]
}

/** The same project with one requirement nobody could check: you are asked, accept it, and the result says so. */
function uncheckedDemo(vsm: SutraEvent[]): SutraEvent[] {
  const last = vsm.findLastIndex((e) => e.type === 'audit_completed')
  const text = JSON.stringify(vsm).replaceAll('p-vsm', 'p-unchecked').replaceAll('Build a study kit for a chemistry exam', 'Build a study kit that opens in Anki')
  const events = JSON.parse(text) as SutraEvent[]
  const anki = { id: 'c3', title: 'The flashcards open in Anki on a phone', description: 'The flashcards open in Anki on a phone, with their drawings.', check: 'Import the deck on a phone' }
  for (const e of events) {
    if (e.type === 'contract_signed' && e.unit_id === 'u-root') e.contract.acceptance.push(anki)
    if (e.type === 'audit_completed') e.result.results.forEach((r, i) => (r.how = i ? 'ran' : 'read'))
  }
  const audit = events[last] as Extract<SutraEvent, { type: 'audit_completed' }>
  const c3 = { criterion_id: 'c3', passed: false, evidence: 'I tried to import the deck here: there is no phone and no Anki on this computer.', how: 'not_possible' as const }
  const result = (accepted: boolean) => ({ ...audit.result, passed: accepted, results: [...audit.result.results, { ...c3, accepted }] })
  // The texts of `ask_unchecked` in sutra/vsm/drivers/hold.py.
  const ask = {
    type: 'approval_requested', approval_id: 'ap-unchecked-u-root-1', kind: 'escalation', title: "1 requirement couldn't be checked",
    detail: `Everything else passed. Sutra couldn't check:\n- ${anki.title}: ${c3.evidence}\n\n"accept without a check": the work counts as done, and the result says what was not checked.\n"try again" checks once more. Do this after you have made the check possible, and say in the note how.\n"deliver what exists" ends the project and hands over the files as they are, marked unfinished.`,
    tool_name: null, tool_input: { criteria: ['c3'] }, options: ['accept without a check', 'try again', 'deliver what exists'], change_request_id: null, signal_id: null,
  }
  const base = { ts: audit.ts, project_id: 'p-unchecked', unit_id: 'u-root' }
  const asked = [
    { ...audit, result: result(false) },
    { ...base, ...ask },
    { ...base, type: 'approval_resolved', approval_id: ask.approval_id, approved: true, scope: null, choice: 'accept without a check', note: '' },
    { ...audit, result: result(true) },
  ] as unknown as SutraEvent[]
  return [...events.slice(0, last), ...asked, ...events.slice(last + 1)].map((e, i) => ({ ...e, seq: i + 1 }))
}

const vsm = vsmDemo()
export const DEMO_FIXTURES: Record<string, SutraEvent[]> = { vsm, short: shortOfMoney(vsm), ask: askForMore(vsm), unchecked: uncheckedDemo(vsm), big: bigOrg() }
