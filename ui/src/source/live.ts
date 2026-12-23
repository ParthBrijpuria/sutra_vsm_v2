import type { ProjectSummary, Role, Settings, StreamMessage } from '@/contracts/types'
import { API_BASE } from '@/config'
import { parseEvent, type SutraEvent } from '@/model/events'
import type { ObserverFrame, ObserverMessage, AgentStep, CallPrompt, CallRecord, CallTranscript, OpenResult, StreamHandlers, SutraSource, TranscriptLine, RunStart } from './types'
import { ApiError } from '@/lib/toast'

async function optional<T>(p: Promise<T>): Promise<T | null> {
  try {
    return await p
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null
    throw e
  }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, '', `${method} ${path}`)
  }
  if (!res.ok) throw new ApiError(res.status, detailOf(await res.text().catch(() => '')), `${method} ${path}`)
  const text = await res.text()
  return (text ? JSON.parse(text) : undefined) as T
}

/** FastAPI errors: `{"detail": "..."}` or a list of validation errors. */
function detailOf(text: string): string {
  try {
    const d = (JSON.parse(text) as { detail?: unknown }).detail
    if (typeof d === 'string') return d
    if (Array.isArray(d) && d.length) {
      const first = d[0] as { msg?: string; loc?: unknown[] }
      return [first.loc?.slice(1).join('.'), first.msg].filter(Boolean).join(': ')
    }
  } catch {
    // not JSON
  }
  return text.length > 200 ? `${text.slice(0, 200)}…` : text
}

/** The real engine: REST for actions, `/api/stream` for events (sutra/core/api.py). */
export class LiveSource implements SutraSource {
  readonly kind = 'live' as const

  listProjects = () => call<ProjectSummary[]>('GET', '/projects')
  createProject: SutraSource['createProject'] = (req) => call('POST', '/projects', req)

  /**
   * One WebSocket per project. On any drop (network, backend restart) it reconnects with
   * `after=<last seq seen>`, so the backlog fills the gap and nothing is applied twice.
   */
  subscribe(projectId: string, afterSeq: number, h: StreamHandlers) {
    let closed = false
    let ws: WebSocket | null = null
    let last = afterSeq
    let retry = 0
    let timer: ReturnType<typeof setTimeout> | null = null
    let buffer: SutraEvent[] = []
    let flushQueued = false
    const flush = () => {
      flushQueued = false
      if (buffer.length) h.onEvents(buffer)
      buffer = []
    }
    const open = () => {
      if (closed) return
      if (timer) clearTimeout(timer)
      timer = null
      h.onStatus?.('connecting')
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      const sock = new WebSocket(`${proto}://${location.host}${API_BASE}/stream?project=${encodeURIComponent(projectId)}&after=${last}`)
      ws = sock
      sock.onopen = () => {
        retry = 0
        h.onStatus?.('open')
      }
      sock.onmessage = (m) => {
        const msg = JSON.parse(m.data as string) as StreamMessage
        if (msg.kind === 'event' && msg.event) {
          const e = parseEvent(msg.event)
          if (e.seq <= last) return
          last = e.seq
          buffer.push(e)
          if (!flushQueued) {
            flushQueued = true
            queueMicrotask(flush)
          }
        } else if (msg.kind === 'run_output' && msg.run_output) {
          h.onRunOutput?.(msg.run_output)
        } else if ((msg.kind as string) === 'agent_step') {
          // Not in the contract yet: Runtime adds the frame (docs/vsm-view.md, "Live steps").
          const step = (msg as unknown as { agent_step?: AgentStep }).agent_step
          if (step) h.onAgentStep?.(step)
        } else if ((msg as { type?: string }).type === 'observer' || (msg.kind as string) === 'observer') {
          // docs/observer.md: `{"type": "observer", "kind": "captions"|"cards"|"summary"|"meter", ...}`.
          const f = msg as unknown as ObserverFrame
          h.onObserver?.({ ...f, kind: ((f as { type?: string }).type === 'observer' ? f.kind : (f as { observer_kind?: ObserverFrame['kind'] }).observer_kind ?? 'captions') })
        } else if (msg.kind === 'backlog_done') {
          flush()
          h.onBacklogDone?.()
        }
      }
      sock.onclose = (ev) => {
        if (ws !== sock) return
        ws = null
        flush()
        h.onStatus?.('closed')
        if (closed) return
        // A local server comes back fast; don't make the user wait long after a restart.
        // 4404: the engine doesn't know the project (yet); check back less often.
        retry += 1
        const delay = ev.code === 4404 ? 5000 : Math.min(2000, 250 * 2 ** Math.min(retry, 4))
        timer = setTimeout(open, delay)
      }
    }
    // Coming back to the tab or the network: try straight away instead of waiting out the backoff.
    const wake = () => {
      if (!closed && ws === null && document.visibilityState === 'visible') open()
    }
    window.addEventListener('online', wake)
    document.addEventListener('visibilitychange', wake)
    open()
    return () => {
      closed = true
      if (timer) clearTimeout(timer)
      window.removeEventListener('online', wake)
      document.removeEventListener('visibilitychange', wake)
      ws?.close()
    }
  }

  // ---------------------------------------------------------------- observer (docs/observer.md, "API")
  observerFlow: SutraSource['observerFlow'] = (p, level) => call('GET', `/projects/${p}/observer/flow${level ? `?level=${encodeURIComponent(level)}` : ''}`)
  callSummary: SutraSource['callSummary'] = (p, callId) => call('GET', `/projects/${p}/observer/calls/${encodeURIComponent(callId)}/summary`)
  observerThread: SutraSource['observerThread'] = async (p, place) => {
    const r = await call<ObserverMessage[] | { messages: ObserverMessage[] }>('GET', `/projects/${p}/observer/threads?place=${encodeURIComponent(place)}`)
    return Array.isArray(r) ? r : (r?.messages ?? [])
  }
  observerAsk: SutraSource['observerAsk'] = (p, place, question, selected_step_id) =>
    call('POST', `/projects/${p}/observer/threads`, { place, question, ...(selected_step_id ? { selected_step_id } : {}) })
  observerRaiseCap: SutraSource['observerRaiseCap'] = (p, add_usd) => call('POST', `/projects/${p}/observer/cap`, { add_usd })

  answerIntake: SutraSource['answerIntake'] = (p, answers, notes, attachments) =>
    call('POST', `/projects/${p}/intake/answers`, { answers, ...(notes ? { notes } : {}), ...(attachments?.length ? { attachments } : {}) })
  decideDesign: SutraSource['decideDesign'] = (p, approved, edit_notes = '', opts) =>
    call('POST', `/projects/${p}/design`, {
      approved,
      edit_notes,
      ...(opts?.structure ? { structure: opts.structure } : {}),
      ...(opts?.budget ? { budget: opts.budget } : {}),
      ...(opts?.go_on ? { go_on: true } : {}),
      ...(opts?.sutra_decides ? { sutra_decides: true } : {}),
      ...(opts?.attachments?.length ? { attachments: opts.attachments } : {}),
    })
  sendFollowUp: SutraSource['sendFollowUp'] = (p, text, budget, attachments) =>
    call('POST', `/projects/${p}/follow-ups`, { text, budget: budget ?? null, ...(attachments?.length ? { attachments } : {}) })
  fileUrl: SutraSource['fileUrl'] = (p, path) => `${API_BASE}/projects/${p}/files/raw?path=${encodeURIComponent(path)}`
  uploadFile: SutraSource['uploadFile'] = (file, name, opts) =>
    // XHR, not fetch, for upload progress.
    new Promise((resolve, reject) => {
      const form = new FormData()
      form.append('file', file, name)
      if (opts?.annotates) form.append('annotates', opts.annotates)
      const xhr = new XMLHttpRequest()
      xhr.open('POST', `${API_BASE}/uploads`)
      xhr.upload.onprogress = (e) => e.lengthComputable && opts?.onProgress?.(e.loaded / e.total)
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) resolve(JSON.parse(xhr.responseText))
        else reject(new ApiError(xhr.status, detailOf(xhr.responseText), 'POST /uploads'))
      }
      xhr.onerror = () => reject(new ApiError(0, '', 'POST /uploads'))
      xhr.send(form)
    })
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
  openDeliverable = async (p: string, i: number): Promise<OpenResult> => {
    const r = await call<{ url?: string | null; opened?: boolean } | undefined>('POST', `/projects/${p}/deliverables/${i}/open`)
    return { url: r?.url ?? null, opened: !!r?.opened }
  }
  openFile: SutraSource['openFile'] = (p, path, unitId) => call('POST', `/projects/${p}/files/open`, { path, unit_id: unitId ?? null })
  revealFile: SutraSource['revealFile'] = (p, path, unitId) => call('POST', `/projects/${p}/files/reveal`, { path, unit_id: unitId ?? null })
  revealDeliverable: SutraSource['revealDeliverable'] = (p, i) => call('POST', `/projects/${p}/deliverables/${i}/reveal`)
  runDeliverable = async (p: string, i: number): Promise<RunStart> => {
    const r = await call<{ run_id: string; kind?: 'run' | 'serve'; url?: string | null }>('POST', `/projects/${p}/deliverables/${i}/run`)
    return { runId: r.run_id, kind: r.kind ?? 'run', url: r.url ?? null }
  }
  stopDeliverableRun: SutraSource['stopDeliverableRun'] = (p, r) => call('POST', `/projects/${p}/deliverables/runs/${r}/stop`)
  deliverableRunLog = async (p: string, r: string) =>
    (await call<{ text: string }>('GET', `/projects/${p}/deliverables/runs/${r}/log`)).text
  sendUnitNote: SutraSource['sendUnitNote'] = (p, u, note) => call('POST', `/projects/${p}/units/${u}/note`, { note })
  stopUnit: SutraSource['stopUnit'] = (p, u) => call('POST', `/projects/${p}/units/${u}/stop`)
  retryUnit: SutraSource['retryUnit'] = (p, u, failure_seq) => call('POST', `/projects/${p}/units/${u}/retry`, { failure_seq })
  transcript = async (p: string, u: string) =>
    (await call<{ lines: TranscriptLine[] }>('GET', `/projects/${p}/units/${u}/transcript`)).lines
  unitCalls = async (p: string, u: string, role?: Role) =>
    (await call<{ calls: CallRecord[] }>('GET', `/projects/${p}/units/${u}/calls${role ? `?role=${encodeURIComponent(role)}` : ''}`)).calls
  callSteps = async (p: string, c: string) =>
    (await call<{ steps: AgentStep[] }>('GET', `/projects/${p}/calls/${encodeURIComponent(c)}/steps`)).steps
  callTranscript = async (p: string, c: string) =>
    call<CallTranscript>('GET', `/projects/${p}/calls/${encodeURIComponent(c)}/transcript`)
  callPrompt = async (p: string, c: string) => call<CallPrompt>('GET', `/projects/${p}/calls/${encodeURIComponent(c)}/prompt`)
  report = async (p: string) => (await call<{ markdown: string }>('GET', `/projects/${p}/report`)).markdown

  library: SutraSource['library'] = (q = '') => call('GET', `/library${q ? `?q=${encodeURIComponent(q)}` : ''}`)
  deleteLibraryItem: SutraSource['deleteLibraryItem'] = (id) => call('DELETE', `/library/${encodeURIComponent(id)}`)
  revealLibraryItem: SutraSource['revealLibraryItem'] = (id) => call('POST', `/library/${encodeURIComponent(id)}/reveal`)

  getSettings = () => call<Settings>('GET', '/settings')
  putSettings = (s: Settings) => call<Settings>('PUT', '/settings', s)
  connectors = () => call<string[]>('GET', '/connectors')
  health: SutraSource['health'] = () => call('GET', '/health')
  // A server from before packaging has none of these: a 404 means "nothing to show", never an error.
  appVersion: SutraSource['appVersion'] = () => optional(call('GET', '/version'))
  setupStatus: SutraSource['setupStatus'] = () => optional(call('GET', '/setup'))
  updateStatus: SutraSource['updateStatus'] = () => optional(call('GET', '/update'))
}
