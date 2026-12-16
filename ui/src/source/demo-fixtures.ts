import type { Role } from '@/contracts/types'
import type { SutraEvent } from '@/model/events'

/**
 * Generated recordings for the VSM view's demo and tests (docs/vsm-view.md):
 * - `vsm`: one project with every interaction the diagram shows: contract, submission, audit pass
 *   and fail, rework, split, alarm, approval, plus coordination, an interface and a question;
 * - `big`: a 50-unit organisation (1 + 7 + 42), still running, for performance.
 * They play through the mock like the recorded fixtures.
 */

type Fields = Record<string, unknown>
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
  start(unit: string, role: Role, purpose: string, model = role === 'leaf' ? 'sonnet' : role === 's2' ? 'haiku' : 'opus') {
    const id = `c${++this.calls}`
    this.add('agent_call_started', unit, { call_id: id, role, session_id: `s-${unit}-${role}`, model, purpose }, 400)
    return id
  }
  finish(unit: string, role: Role, callId: string, ms: number, ok = true) {
    this.add('agent_call_finished', unit, { call_id: callId, role, ok, cost_usd: 0.04, turns: 5, duration_ms: ms, error: ok ? '' : 'the call failed' }, ms)
    this.add('budget_consumed', unit, { role, amount: { cost_usd: 0.04, turns: 5, seconds: Math.round(ms / 1000) } }, 100)
  }
  unit(id: string, parent: string | null, depth: number, title: string, budget: Fields, goal: string, criteria: string[]) {
    this.add('unit_created', id, { parent_id: parent, depth, title, path: parent ? `units/root/${id}` : 'units/root', policy: POLICY }, 500)
    this.add('budget_allocated', id, { from_unit_id: parent, amount: budget, reserve: { cost_usd: 0.1, turns: 8, seconds: 120 } }, 200)
    if (parent) this.add('child_identity_written', id, { policy: { ...POLICY, scope: goal }, written_by: parent }, 200)
    this.contract(id, goal, criteria)
  }
  contract(id: string, goal: string, criteria: string[], gap = 300) {
    this.add('contract_signed', id, { contract: { id: `k-${id}`, unit_id: id, goal, acceptance: criteria.map((d, i) => ({ id: `c${i + 1}`, description: d, check: '' })), budget: B.small, provides: [], consumes: [], notes: '' } }, gap)
  }
  audit(auditor: string, subject: string, level: 'unit' | 'parent' | 'root', results: boolean[], summary: string, reworkFor: string[] = []) {
    this.add('audit_completed', auditor, {
      result: { unit_id: subject, level, passed: results.every(Boolean), results: results.map((p, i) => ({ criterion_id: `c${i + 1}`, passed: p, evidence: p ? 'checked' : 'missing' })), summary, rework_for: reworkFor },
    })
    this.add('check_recorded', subject, { level, passed: results.every(Boolean) }, 300)
  }
}

const B = {
  root: { cost_usd: 8, turns: 500, seconds: 6000 },
  mid: { cost_usd: 2.5, turns: 150, seconds: 1800 },
  small: { cost_usd: 0.9, turns: 50, seconds: 600 },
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
  const analysis = { activities: [{ name: 'Notes', description: 'Topic notes' }, { name: 'Practice', description: 'Quiz and flashcards' }, { name: 'Style guide', description: 'One look for everything' }], drivers: ['specialisation'], notes: '', affected_unit_ids: [] }
  r.add('analysis_recorded', root, { analysis })
  r.call(root, 's3', 'first structure', 6000)
  const child = (key: string, title: string, goal: string) => ({ key, title, goal, acceptance: [{ id: 'c1', description: `${title} done`, check: '' }], budget: B.mid, provides: [], consumes: [] })
  const structure = { unit_id: root, reason: 'Three specialisms', driver: 'specialisation', children: [child('notes', 'Notes', 'Notes for every topic'), child('practice', 'Practice', 'A quiz and flashcards'), child('style', 'Style guide', 'One style for the kit')], interfaces: [], keep_completed_work: '' }
  r.add('design_proposed', root, { analysis, contract: { id: 'k-root', unit_id: root, goal: 'A study kit', acceptance: [{ id: 'c1', description: 'Notes cover every topic', check: '' }], budget: B.root, provides: [], consumes: [], notes: '' }, structure })
  r.add('approval_requested', root, { approval_id: 'ap-design', kind: 'design', title: 'Approve identity and first structure', detail: '3 units: Notes, Practice, Style guide', tool_name: null, tool_input: null, options: [], change_request_id: null, signal_id: null })
  r.add('approval_resolved', root, { approval_id: 'ap-design', approved: true, scope: null, choice: '', note: '' }, 4000)
  r.add('design_decided', root, { approved: true, edit_notes: '' })
  r.contract(root, 'A study kit for the chemistry exam', ['Notes cover every topic', 'A quiz and flashcards to practise'])
  r.add('unit_kind_changed', root, { kind: 'viable' })
  r.add('project_status_changed', null, { status: 'running', reason: '' })
  // The split: three children, each with its identity and contract.
  r.unit('u-notes', root, 1, 'Notes', B.mid, 'Notes for every topic', ['Every syllabus topic has a page', 'Sources are cited'])
  r.unit('u-practice', root, 1, 'Practice', B.mid, 'A quiz and flashcards', ['A quiz per topic', 'Flashcards per topic'])
  r.unit('u-style', root, 1, 'Style guide', B.mid, 'One style for the kit', ['A stylesheet the others use'])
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
  r.add('split_proposed', 'u-practice', { proposal: { unit_id: 'u-practice', reason: 'Quiz and flashcards are separate crafts', driver: 'specialisation', children: [child('quiz', 'Quiz', 'A quiz per topic'), child('cards', 'Flashcards', 'Flashcards per topic')], interfaces: [], keep_completed_work: '' }, mid_work: false })
  r.call(root, 's3', 'judge split', 5000)
  r.add('split_decided', 'u-practice', { verdict: { scores: [], verdict: 'approve', reason: 'Independent crafts, little coordination', counter: null }, decided_by: root })
  r.add('unit_kind_changed', 'u-practice', { kind: 'viable' })
  r.unit('u-quiz', 'u-practice', 2, 'Quiz', B.small, 'A quiz per topic', ['10 questions per topic'])
  r.unit('u-cards', 'u-practice', 2, 'Flashcards', B.small, 'Flashcards per topic', ['Cards for every key term'])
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
  r.call('u-quiz', 'leaf', 'work', 8000)
  r.add('deliverable_submitted', 'u-quiz', { summary: 'Quiz with 120 questions', paths: ['output/quiz.md'] })
  r.call('u-cards', 'leaf', 'work', 9000)
  r.add('algedonic_signal_raised', 'u-cards', { signal_id: 'sig1', trigger: 'low_budget', detail: 'low on turns', }, 600)
  r.add('approval_requested', 'u-cards', { approval_id: 'ap-sig1', kind: 'signal', title: 'Flashcards is low on turns', detail: 'Grant 20 more turns from the reserve?', tool_name: null, tool_input: null, options: ['grant', 'deny'], change_request_id: null, signal_id: 'sig1' })
  r.add('approval_resolved', 'u-cards', { approval_id: 'ap-sig1', approved: true, scope: null, choice: 'grant', note: '' }, 4000)
  r.call('u-cards', 'leaf', 'finish the cards', 5000)
  r.add('deliverable_submitted', 'u-cards', { summary: '240 flashcards', paths: ['output/cards.csv'] })
  // Practice audits its children, integrates, submits up.
  r.call('u-practice', 's3*', 'audit', 5000)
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

export const DEMO_FIXTURES: Record<string, SutraEvent[]> = { vsm: vsmDemo(), big: bigOrg() }
