import type { Role } from '@/contracts/types'
import type { EventOf, SutraEvent } from '@/model/events'
import type { AgentStep, CallPrompt, CallRecord, CallTranscript, FeedItem } from './types'

/**
 * The mock's role-panel data (docs/vsm-view.md 14): call records, streamed steps, transcripts and
 * prompts, made up deterministically from a call's role, purpose and unit, so the mock projects show
 * a realistic panel. A running call has streamed its first `STEPS_AT_START` steps; the rest arrive
 * when it finishes. Times sit inside the call's own window, so replay cuts them like real ones.
 */

export const STEPS_AT_START = 2

type Started = EventOf<'agent_call_started'>
type Finished = EventOf<'agent_call_finished'>

/** The started and finished events of every call in the log. */
function index(events: readonly SutraEvent[]) {
  const started = new Map<string, Started>()
  const finished = new Map<string, Finished>()
  for (const e of events) {
    if (e.type === 'agent_call_started') started.set(e.call_id, e)
    else if (e.type === 'agent_call_finished') finished.set(e.call_id, e)
  }
  return { started, finished }
}

export function mockUnitCalls(events: readonly SutraEvent[], unitId: string, role?: Role): CallRecord[] {
  const { finished } = index(events)
  const lastSeq = events.at(-1)?.seq ?? 0
  const mine = events.filter((e): e is Started => e.type === 'agent_call_started' && e.unit_id === unitId)
  return mine
    .map((s, i) => {
      const f = finished.get(s.call_id) ?? null
      const next = mine[i + 1]
      return {
        call_id: s.call_id,
        unit_id: unitId,
        role: s.role,
        purpose: s.purpose,
        model: s.model,
        session_id: s.session_id,
        started_at: s.ts,
        finished_at: f?.ts ?? null,
        duration_ms: f?.duration_ms ?? null,
        turns: f?.turns ?? null,
        cost_usd: f?.cost_usd ?? null,
        ok: f ? f.ok : null,
        error: f?.error ?? '',
        started_seq: s.seq,
        finished_seq: f?.seq ?? null,
        events_to_seq: next ? next.seq - 1 : lastSeq,
      }
    })
    .filter((c) => !role || c.role === role)
}

// ---------------------------------------------------------------- steps
interface Script {
  narration: string[]
  tools: { tool: string; summary: string; result: string; fails?: boolean }[]
  done: string
}

function slug(text: string) {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 24) || 'notes'
}

function script(role: Role, purpose: string, unitId: string, ok: boolean): Script {
  const file = `output/${slug(unitId.replace(/^u-/, ''))}.md`
  const p = purpose.toLowerCase()
  if (role === 'leaf') {
    const rework = p.startsWith('rework')
    return {
      narration: [rework ? `Reworking: ${purpose.replace(/^rework:\s*/i, '')}.` : "I'll read the contract, then write the deliverable."],
      tools: [
        { tool: 'Read', summary: 'read CONTRACT.md', result: '# Contract' },
        { tool: 'Glob', summary: 'find **/*.md in output', result: rework ? file : 'No files found' },
        { tool: 'Write', summary: `write ${file}`, result: `File created successfully at: ${file}` },
        ok
          ? { tool: 'Bash', summary: `python -m markdown_check ${file}`, result: 'All checks passed' }
          : { tool: 'Bash', summary: `python -m markdown_check ${file}`, result: 'Exit code 1', fails: true },
        { tool: 'mcp__sutra__submit_deliverable', summary: `submit_deliverable {"files": ["${file}"]}`, result: '{"ok": true}' },
      ],
      done: ok ? 'Submitted the deliverable for audit.' : 'The check fails; stopping here.',
    }
  }
  if (role === 's3*') {
    return {
      narration: ['Checking the submission against its acceptance criteria.'],
      tools: [
        { tool: 'Read', summary: `read ${file}`, result: '# Notes' },
        { tool: 'Grep', summary: "search 'Sources' in output", result: ok ? `${file}:12:## Sources` : 'No matches found' },
        { tool: 'mcp__sutra__record_check', summary: 'record_check {"criterion_id": "c1", "passed": true}', result: '{"ok": true}' },
      ],
      done: 'Audit recorded.',
    }
  }
  if (role === 's4') {
    return {
      narration: ['Looking at how the work could be split.'],
      tools: [
        { tool: 'WebSearch', summary: "web search 'how to structure study notes'", result: 'Found 8 results' },
        { tool: 'mcp__sutra__record_analysis', summary: 'record_analysis {"summary": "two parts"}', result: '{"ok": true}' },
      ],
      done: 'Recommended two parts.',
    }
  }
  if (role === 's5') {
    return {
      narration: ['Setting the identity and the rules for this unit.'],
      tools: [{ tool: 'mcp__sutra__write_identity', summary: 'write_identity {"rules": 3}', result: '{"ok": true}' }],
      done: 'Identity written.',
    }
  }
  if (role === 's2') {
    return {
      narration: ['Checking the board for clashes between siblings.'],
      tools: [{ tool: 'mcp__sutra__post_board_decision', summary: 'post_board_decision {"topic": "shared terms"}', result: '{"ok": true}' }],
      done: 'Posted to the board.',
    }
  }
  return {
    narration: [`Planning: ${purpose}.`],
    tools: [
      { tool: 'Read', summary: 'read units/root/STATUS.md', result: '# Status' },
      { tool: 'mcp__sutra__sign_contract', summary: 'sign_contract {"criteria": 3}', result: '{"ok": true}' },
    ],
    done: 'Contracts signed.',
  }
}

/** Every step the call makes, in order. A running call has made only the first `STEPS_AT_START`. */
export function mockCallSteps(events: readonly SutraEvent[], callId: string): AgentStep[] {
  const { started, finished } = index(events)
  const s = started.get(callId)
  if (!s) return []
  const f = finished.get(callId) ?? null
  const sc = script(s.role, s.purpose, s.unit_id ?? '', f ? f.ok : true)
  const raw: Omit<AgentStep, 'project_id' | 'unit_id' | 'role' | 'call_id' | 'ts' | 'index'>[] = [
    { kind: 'text', summary: sc.narration[0] },
  ]
  sc.tools.forEach((t, i) => {
    raw.push({ kind: 'tool', tool: t.tool, summary: t.summary, tool_use_id: `${callId}-t${i}` })
    raw.push({ kind: 'result', tool: t.tool, summary: t.result, ok: !t.fails, tool_use_id: `${callId}-t${i}` })
  })
  raw.push({ kind: 'text', summary: sc.done })
  const start = Date.parse(s.ts)
  const end = f ? Date.parse(f.ts) : start + 6000
  const span = Math.max(1000, end - start)
  const steps = raw.map((r, i) => ({
    ...r,
    project_id: s.project_id,
    unit_id: s.unit_id ?? '',
    role: s.role,
    call_id: callId,
    index: i,
    // the first steps come at once; the rest spread over the call, all before it ends
    ts: new Date(i < STEPS_AT_START ? start + 200 * (i + 1) : start + Math.round((span * (i + 1)) / (raw.length + 1))).toISOString(),
  }))
  return f ? steps : steps.slice(0, STEPS_AT_START)
}

// ---------------------------------------------------------------- transcript and prompt
export function mockCallPrompt(events: readonly SutraEvent[], callId: string): CallPrompt | null {
  const s = index(events).started.get(callId)
  if (!s) return null
  const contract = [...events].reverse().find((e): e is EventOf<'contract_signed'> => e.type === 'contract_signed' && e.unit_id === s.unit_id && e.seq < s.seq)
  const goal = contract?.contract.goal ?? 'the unit goal'
  const criteria = contract?.contract.acceptance.map((a) => `- ${a.id}: ${a.description}`).join('\n') ?? '- (none yet)'
  return {
    call_id: callId,
    unit_id: s.unit_id ?? '',
    role: s.role,
    system_prompt: SYSTEM[s.role] ?? SYSTEM.s3,
    system_prompt_hash: `mock-${s.role}`,
    message: `# ${s.purpose}\n\nGoal: ${goal}\n\nAcceptance criteria:\n${criteria}\n\nWork only in your folder. Use scratch/ for temporary files.`,
    json_schema: s.role === 'leaf' ? null : { type: 'object', properties: { decision: { type: 'string' } }, required: ['decision'] },
    resume: false,
    session_id: s.session_id,
  }
}

export function mockCallTranscript(events: readonly SutraEvent[], callId: string): CallTranscript | null {
  const prompt = mockCallPrompt(events, callId)
  if (!prompt) return null
  const steps = mockCallSteps(events, callId)
  const start = index(events).started.get(callId)!
  const items: FeedItem[] = [{ role: 'user', kind: 'text', text: prompt.message, ts: start.ts }]
  const tools = new Map<string, FeedItem>()
  for (const s of steps) {
    if (s.kind === 'text') items.push({ role: 'assistant', kind: 'text', text: s.summary, ts: s.ts })
    else if (s.kind === 'tool') {
      const item: FeedItem = { role: 'assistant', kind: 'tool', tool: s.tool ?? '', text: s.summary, ts: s.ts }
      tools.set(s.tool_use_id ?? '', item)
      items.push(item)
    } else {
      const item = tools.get(s.tool_use_id ?? '')
      if (item) {
        item.ok = s.ok ?? true
        item.detail = `${s.summary}\n${s.ok === false ? '' : '(full output in the transcript)'}`.trim()
      }
    }
  }
  return { call_id: callId, session_id: prompt.session_id, found: true, items }
}

const SHARED = 'You are part of Sutra, an organisation of agents built as a Viable System Model. Work only through your tools.'
const SYSTEM: Record<string, string> = {
  leaf: `${SHARED}\n\nYou are a Worker (S1). Do the unit's work in its folder and submit it with submit_deliverable when every acceptance criterion holds.\n\n- Write only in your folder; use scratch/ for temporary files.\n- Report progress with report_progress.\n- If the work is too big, propose a split.`,
  s2: `${SHARED}\n\nYou are the Coordinator (S2). Keep sibling units in step: post board decisions for shared terms and raise conflicts you can't settle.`,
  s3: `${SHARED}\n\nYou are the Manager (S3). Plan the work, sign contracts with child units, integrate their results and route rework.`,
  's3*': `${SHARED}\n\nYou are the Auditor (S3*). Check the submission against each acceptance criterion with evidence. Record one check per criterion.`,
  s4: `${SHARED}\n\nYou are the Strategist (S4). Look ahead: analyse the goal, propose splits and designs, and explain failures.`,
  s5: `${SHARED}\n\nYou are Policy (S5). Set the unit's identity and rules, and answer the human's questions.`,
}
