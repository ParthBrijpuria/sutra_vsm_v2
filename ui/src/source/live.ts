import type { ProjectSummary, Settings, StreamMessage } from '@/contracts/types'
import { API_BASE } from '@/config'
import { parseEvent, type SutraEvent } from '@/model/events'
import type { StreamHandlers, SutraSource, TranscriptLine } from './types'

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) throw new Error(`${method} ${path}: ${res.status} ${await res.text().catch(() => '')}`)
  const text = await res.text()
  return (text ? JSON.parse(text) : undefined) as T
}

/** The real engine: REST for actions, `/api/stream` for events (sutra/core/api.py). */
export class LiveSource implements SutraSource {
  readonly kind = 'live' as const

  listProjects = () => call<ProjectSummary[]>('GET', '/projects')
  createProject: SutraSource['createProject'] = (req) => call('POST', '/projects', req)

  subscribe(projectId: string, afterSeq: number, h: StreamHandlers) {
    let closed = false
    let ws: WebSocket | null = null
    let last = afterSeq
    let retry = 0
    let buffer: SutraEvent[] = []
    let flushQueued = false
    const flush = () => {
      flushQueued = false
      if (buffer.length) h.onEvents(buffer)
      buffer = []
    }
    const open = () => {
      if (closed) return
      h.onStatus?.('connecting')
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${location.host}${API_BASE}/stream?project=${encodeURIComponent(projectId)}&after=${last}`)
      ws.onopen = () => {
        retry = 0
        h.onStatus?.('open')
      }
      ws.onmessage = (m) => {
        const msg = JSON.parse(m.data as string) as StreamMessage
        if (msg.kind === 'event' && msg.event) {
          const e = parseEvent(msg.event)
          last = Math.max(last, e.seq)
          buffer.push(e)
          if (!flushQueued) {
            flushQueued = true
            queueMicrotask(flush)
          }
        } else if (msg.kind === 'run_output' && msg.run_output) {
          h.onRunOutput?.(msg.run_output)
        } else if (msg.kind === 'backlog_done') {
          flush()
          h.onBacklogDone?.()
        }
      }
      ws.onclose = () => {
        h.onStatus?.('closed')
        if (closed) return
        retry = Math.min(retry + 1, 6)
        setTimeout(open, 250 * 2 ** retry)
      }
    }
    open()
    return () => {
      closed = true
      ws?.close()
    }
  }

  answerIntake: SutraSource['answerIntake'] = (p, answers) => call('POST', `/projects/${p}/intake/answers`, { answers })
  decideDesign: SutraSource['decideDesign'] = (p, approved, edit_notes = '') =>
    call('POST', `/projects/${p}/design`, { approved, edit_notes })
  sendFollowUp: SutraSource['sendFollowUp'] = (p, text, budget) =>
    call('POST', `/projects/${p}/follow-ups`, { text, budget: budget ?? null })
  reclassifyFollowUp: SutraSource['reclassifyFollowUp'] = (p, f, kind) =>
    call('POST', `/projects/${p}/follow-ups/${f}/reclassify`, { kind })
  editChangeRequest: SutraSource['editChangeRequest'] = (p, c, text) =>
    call('PATCH', `/projects/${p}/change-requests/${c}`, { text })
  removeChangeRequest: SutraSource['removeChangeRequest'] = (p, c) => call('DELETE', `/projects/${p}/change-requests/${c}`)
  control: SutraSource['control'] = (p, req) => call('POST', `/projects/${p}/control`, req)
  decideApproval: SutraSource['decideApproval'] = (_p, id, req) => call('POST', `/approvals/${id}`, req)

  diff = async (p: string, from: string, to: string) =>
    (await call<{ diff: string }>('GET', `/projects/${p}/diff?from=${from}&to=${to}`)).diff
  rollback: SutraSource['rollback'] = (p, to_commit) => call('POST', `/projects/${p}/rollback`, { to_commit })
  openDeliverable = async (p: string, i: number) =>
    (await call<{ url: string | null }>('POST', `/projects/${p}/deliverables/${i}/open`)).url
  revealDeliverable: SutraSource['revealDeliverable'] = (p, i) => call('POST', `/projects/${p}/deliverables/${i}/reveal`)
  runDeliverable = async (p: string, i: number) =>
    (await call<{ run_id: string }>('POST', `/projects/${p}/deliverables/${i}/run`)).run_id
  stopDeliverableRun: SutraSource['stopDeliverableRun'] = (p, r) => call('POST', `/projects/${p}/deliverables/runs/${r}/stop`)
  deliverableRunLog = async (p: string, r: string) =>
    (await call<{ text: string }>('GET', `/projects/${p}/deliverables/runs/${r}/log`)).text
  transcript = async (p: string, u: string) =>
    (await call<{ lines: TranscriptLine[] }>('GET', `/projects/${p}/units/${u}/transcript`)).lines
  report = async (p: string) => (await call<{ markdown: string }>('GET', `/projects/${p}/report`)).markdown

  getSettings = () => call<Settings>('GET', '/settings')
  putSettings = (s: Settings) => call<Settings>('PUT', '/settings', s)
  connectors = () => call<string[]>('GET', '/connectors')
  health: SutraSource['health'] = () => call('GET', '/health')
}
