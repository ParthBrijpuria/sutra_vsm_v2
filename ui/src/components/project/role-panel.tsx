import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { unitLabel } from '@/model/unit-code'
import { ChevronRight, Circle, CircleCheck, CircleX, MessageSquareText, Wrench, X } from 'lucide-react'
import type { Role } from '@/contracts/types'
import type { SutraEvent } from '@/model/events'
import type { SutraState } from '@/model/state'
import { describe } from '@/model/labels'
import { ROLE_INFO, callsOf, roleView, type RoleCall } from '@/model/vsm'
import { clock, money } from '@/lib/format'
import { cn } from '@/lib/utils'
import { useStore } from '@/store/store'
import type { AgentStep, CallPrompt, CallRecord, CallTranscript, FeedItem } from '@/source/types'
import { callEvents, cursorOf, mergeSteps, shownAt, stepKey, toolLabel, type Cursor } from '@/model/role-calls'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Empty } from '@/components/common/bits'
import { LimitReports } from '@/components/common/limits'
import { TONE_DOT } from './timeline'
import { useObserverUi, setObserverUi } from '@/model/observer-ui'
import { Markdown } from '@/lib/mini-md'
import { AskInput, CappedNote, Messages, followEvidence, useThread } from '@/components/flow/ask'
import type { CallSummary } from '@/source/types'
import { Loader2, MessagesSquare } from 'lucide-react'

/**
 * A role's panel (docs/vsm-view.md, decision 14): the role's calls in this unit, newest first. Each
 * call opens into Steps (streamed, live while it runs), Transcript (normalised, tool calls folded to
 * one line), Instructions (the system prompt), Message (what the call was sent) and Events.
 *
 * Replay: the calls, their status and their events come from the fold at the scrubber cursor; steps
 * and transcript items after the cursor's time are hidden, so the panel shows the past as it was.
 */
export function RolePanel({
  state,
  events,
  unitId,
  role,
  onClose,
  onUnit,
}: {
  state: SutraState
  events: readonly SutraEvent[]
  unitId: string
  role: Role
  onClose: () => void
  onUnit: () => void
}) {
  const info = ROLE_INFO[role]
  const unit = state.units[unitId]
  const projectId = state.project.id
  const v = roleView(state, unitId, role)
  const calls = useMemo(() => callsOf(events, state.count, unitId, role), [events, state.count, unitId, role])
  const cursor = useMemo(() => cursorOf(events, state.count), [events, state.count])
  const records = useRecords(projectId, unitId, role, calls)
  const status = v.dormant
    ? 'Nothing to coordinate: this unit has no child units.'
    : v.status === 'working'
      ? `Working: ${v.call?.purpose}`
      : v.status === 'waiting'
        ? `Waiting on you: ${v.waitingFor}`
        : v.status === 'finished'
          ? `Just finished: ${v.outcome?.text}`
          : 'Idle'
  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="role-panel" data-role={role}>
      <header className="shrink-0 space-y-2 border-b px-4 py-3.5">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <button type="button" className="text-[11px] text-muted-foreground hover:text-foreground hover:underline" onClick={onUnit}>
              {unitLabel(state, unitId)}
            </button>
            <h2 className="mt-0.5 flex items-baseline gap-2 text-[16px] font-semibold tracking-[-0.01em]">
              {info.name}
              <span className="font-mono text-[11px] font-normal text-faint">{info.code}</span>
            </h2>
          </div>
          <Button variant="ghost" size="icon-sm" onClick={onClose} aria-label="Close role panel">
            <X />
          </Button>
        </div>
        <p className="text-[12.5px] text-muted-foreground">{info.purpose}</p>
        <p className="text-[12.5px]">{status}</p>
        {cursor.replaying && <p className="text-[11px] text-faint" data-testid="role-panel-replay">Replaying: showing the calls as of {clock(cursor.ts)}.</p>}
      </header>
      <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto">
        {role === 'leaf' && !!unit?.limitReports.length && <div className="px-4 pt-4"><LimitReports state={state} unit={unit} /></div>}
        {calls.length === 0 ? (
          <Empty>{info.name} hasn't made any calls in {unit ? unitLabel(state, unitId) : 'this unit'} yet.</Empty>
        ) : (
          <ol className="space-y-2 p-4">
            {calls.map((c) => (
              <CallRow key={c.callId} call={c} record={records[c.callId] ?? null} state={state} events={events} cursor={cursor} projectId={projectId} />
            ))}
          </ol>
        )}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- data
type Load<T> = { data: T | null; error: string | null; loading: boolean }

/** Load `fn()` whenever `key` changes (null: don't). The last result stays shown while a reload runs. */
function useLoad<T>(key: string | null, fn: () => Promise<T>): Load<T> {
  const [got, setGot] = useState<{ key: string | null; data: T | null; error: string | null }>({ key: null, data: null, error: null })
  useEffect(() => {
    if (key === null) return
    let live = true
    fn().then(
      (data) => live && setGot({ key, data, error: null }),
      (err: unknown) => live && setGot({ key, data: null, error: reasonOf(err) }),
    )
    return () => {
      live = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  return { data: got.data, error: got.error, loading: key !== null && got.key !== key }
}

function reasonOf(err: unknown): string {
  const e = err as { detail?: string; message?: string }
  return e?.detail || e?.message || 'Something went wrong.'
}

/** The server's records of this role's calls, by call id: reloaded as calls start and finish. */
function useRecords(projectId: string, unitId: string, role: Role, calls: RoleCall[]): Record<string, CallRecord> {
  const source = useStore((s) => s.source)
  const total = calls.length
  const done = calls.filter((c) => c.finished).length
  const { data } = useLoad(`${projectId}|${unitId}|${role}|${total}|${done}`, () => source.unitCalls(projectId, unitId, role))
  return useMemo(() => Object.fromEntries((data ?? []).map((r) => [r.call_id, r])), [data])
}

// ---------------------------------------------------------------- a call
type Tab = 'summary' | 'steps' | 'transcript' | 'instructions' | 'message' | 'events'
const TABS: [Tab, string][] = [
  ['summary', 'Summary'],
  ['steps', 'Steps'],
  ['transcript', 'Transcript'],
  ['instructions', 'Instructions'],
  ['message', 'Message'],
  ['events', 'Events'],
]

function CallRow({
  call,
  record,
  state,
  events,
  cursor,
  projectId,
}: {
  call: RoleCall
  record: CallRecord | null
  state: SutraState
  events: readonly SutraEvent[]
  cursor: Cursor
  projectId: string
}) {
  const { focusCall } = useObserverUi(projectId)
  const focused = focusCall === call.callId
  const [open, setOpen] = useState(focused)
  const [tab, setTab] = useState<Tab>('summary')
  const row = useRef<HTMLLIElement>(null)
  // A step clicked in Flow opens its call here, at Summary.
  useEffect(() => {
    if (!focused) return
    setOpen(true)
    setTab('summary')
    requestAnimationFrame(() => row.current?.scrollIntoView({ block: 'start', behavior: 'smooth' }))
  }, [focused])
  const f = call.finished
  const running = !f
  return (
    <li ref={row} className={cn('rounded-xl border', focused && 'ring-2 ring-foreground/25')} data-testid="role-call" data-call={call.callId} data-status={!f ? 'running' : f.ok ? 'ok' : 'failed'}>
      <button type="button" className="flex w-full items-start gap-2 px-3 py-2.5 text-left" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        <ChevronRight className={cn('mt-0.5 size-3.5 shrink-0 text-muted-foreground transition-transform motion-reduce:transition-none', open && 'rotate-90')} />
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <span className="truncate text-[13px] font-medium">{call.purpose}</span>
            <span className={cn('ml-auto flex shrink-0 items-center gap-1 text-[11px]', !f ? 'text-working' : f.ok ? 'text-final' : 'text-failed')}>
              {running && !cursor.replaying && <span className="size-1.5 rounded-full bg-working motion-safe:animate-pulse" aria-hidden />}
              {!f ? 'running' : f.ok ? 'ok' : 'failed'}
            </span>
          </div>
          <div className="tabular mt-0.5 text-[11px] text-muted-foreground">
            {clock(call.startedTs)}
            {f && ` · ${seconds(f.durationMs)} · ${f.turns} turns · ${money(f.costUsd)}`} · {call.model}
          </div>
          {f && !f.ok && f.error && <p className="mt-1 text-[12px] text-failed">{f.error}</p>}
        </div>
      </button>
      {open && (
        <Tabs value={tab} onValueChange={(t) => setTab(t as Tab)} className="gap-0 border-t">
          <TabsList variant="line" className="scrollbar-thin h-8 w-full justify-start gap-0 overflow-x-auto px-1.5 pt-1">
            {TABS.map(([value, label]) => (
              <TabsTrigger key={value} value={value} className="flex-none px-2 text-[12px]">
                {label}
              </TabsTrigger>
            ))}
          </TabsList>
          <div className="px-3 py-2.5">
            <TabsContent value="summary">
              <SummaryTab projectId={projectId} call={call} />
            </TabsContent>
            <TabsContent value="steps">
              <StepsTab projectId={projectId} call={call} cursor={cursor} />
            </TabsContent>
            <TabsContent value="transcript">
              <TranscriptTab projectId={projectId} call={call} cursor={cursor} />
            </TabsContent>
            <TabsContent value="instructions">
              <PromptTab projectId={projectId} callId={call.callId} part="instructions" />
            </TabsContent>
            <TabsContent value="message">
              <PromptTab projectId={projectId} callId={call.callId} part="message" />
            </TabsContent>
            <TabsContent value="events">
              <EventsTab call={call} record={record} state={state} events={events} cursor={cursor} />
            </TabsContent>
          </div>
        </Tabs>
      )}
    </li>
  )
}

function seconds(ms: number) {
  return ms >= 60_000 ? `${Math.floor(ms / 60_000)}m ${Math.round((ms % 60_000) / 1000)}s` : `${Math.round(ms / 1000)}s`
}

/** Offset from the call's start, e.g. "+12s". */
function offset(ts: string, start: string) {
  const d = Math.max(0, Math.round((Date.parse(ts) - Date.parse(start)) / 1000))
  return d >= 60 ? `+${Math.floor(d / 60)}m${String(d % 60).padStart(2, '0')}s` : `+${d}s`
}

function Note({ children, testId }: { children: ReactNode; testId?: string }) {
  return (
    <p className="py-1 text-[12px] text-faint" data-testid={testId}>
      {children}
    </p>
  )
}

// ---------------------------------------------------------------- summary and ask (docs/observer.md 8–9)
const SUMMARY_ROWS: [keyof Omit<CallSummary, 'call_id'>, string][] = [
  ['asked', 'Asked'],
  ['did', 'Did'],
  ['decided', 'Decided'],
  ['produced', 'Produced'],
]

function SummaryTab({ projectId, call }: { projectId: string; call: RoleCall }) {
  const source = useStore((s) => s.source)
  const tick = useStore((s) => s.observerTick[projectId] ?? 0)
  const sum = useLoad(`${projectId}|${call.callId}|${call.finished ? 'done' : 'running'}|${tick}`, () => source.callSummary(projectId, call.callId))
  const data = sum.data && !('pending' in sum.data) ? sum.data : null
  return (
    <div className="space-y-3" data-testid="call-summary">
      {data ? (
        <dl className="space-y-2">
          {SUMMARY_ROWS.map(([k, label]) =>
            data[k] ? (
              <div key={k} className="grid grid-cols-[64px_1fr] gap-2">
                <dt className="pt-px text-[11px] font-medium text-muted-foreground">{label}</dt>
                <dd>
                  <Markdown text={data[k]} className="text-[12.5px]" />
                </dd>
              </div>
            ) : null,
          )}
        </dl>
      ) : sum.error ? (
        <Note>No summary: {sum.error}</Note>
      ) : (
        <p className="flex items-center gap-2 py-1 text-[12px] text-muted-foreground" data-testid="summary-pending">
          <Loader2 className="size-3.5 animate-spin" />
          {call.finished ? 'The observer is writing this summary… the raw tabs have everything meanwhile.' : 'Summarised once the call finishes.'}
        </p>
      )}
      <AskAgent projectId={projectId} callId={call.callId} />
    </div>
  )
}

function AskAgent({ projectId, callId }: { projectId: string; callId: string }) {
  const [open, setOpen] = useState(false)
  const t = useThread(projectId, `call:${callId}`)
  const has = t.messages.length > 0
  if (!open && !has)
    return (
      <button type="button" onClick={() => setOpen(true)} className="flex items-center gap-1.5 rounded-md border px-2 py-1 text-[12px] text-muted-foreground hover:border-foreground/30 hover:text-foreground" data-testid="ask-agent">
        <MessagesSquare className="size-3.5" /> Ask about this agent
      </button>
    )
  return (
    <div className="space-y-2 border-t pt-2.5" data-testid="ask-agent-thread">
      <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
        <MessagesSquare className="size-3.5" /> Ask about this agent
      </div>
      <Messages messages={t.messages} thinking={t.thinking} onEvidence={(e, all) => {
        setObserverUi(projectId, { glow: all.filter((x) => x.kind === 'step' || x.kind === 'call').map((x) => (x.kind === 'call' ? `call:${x.ref}` : x.ref)) })
        followEvidence(projectId, [], e)
      }} />
      {t.capped && <CappedNote text={t.capped} onRaise={() => void t.raiseCap()} />}
      {t.error && <p className="text-[11.5px] text-failed">{t.error}</p>}
      <AskInput onAsk={(q) => void t.ask(q)} disabled={t.thinking} placeholder="Why did it do that? What did it read?" autoFocus={!has} />
    </div>
  )
}

// ---------------------------------------------------------------- steps
function StepsTab({ projectId, call, cursor }: { projectId: string; call: RoleCall; cursor: Cursor }) {
  const source = useStore((s) => s.source)
  // Reload once the call has finished, for the steps that came while the panel was closed.
  const stored = useLoad(`${projectId}|${call.callId}|${call.finished ? 'done' : 'running'}`, () => source.callSteps(projectId, call.callId))
  const live = useStore((s) => (s.steps[call.callId] ?? []).filter((x) => x.project_id === projectId), [call.callId, projectId])
  const steps = useMemo(() => mergeSteps(stored.data ?? [], live).filter((s) => shownAt(s.ts, cursor)), [stored.data, live, cursor])
  if (stored.loading && !steps.length) return <Note>Loading steps…</Note>
  if (stored.error && !steps.length) return <Note>Couldn't load the steps: {stored.error}</Note>
  const live_ = !call.finished && !cursor.replaying
  return (
    <div data-testid="call-steps">
      {steps.length === 0 ? (
        <Note>{live_ ? 'Waiting for the first step…' : 'No steps were recorded for this call.'}</Note>
      ) : (
        <ol className="space-y-1">
          {steps.map((s) => (
            <StepLine key={stepKey(s)} step={s} start={call.startedTs} />
          ))}
        </ol>
      )}
      {live_ && steps.length > 0 && (
        <p className="mt-1.5 flex items-center gap-1.5 text-[11px] text-working" data-testid="steps-live">
          <span className="size-1.5 rounded-full bg-working motion-safe:animate-pulse" aria-hidden />
          Live: new steps appear as the call runs.
        </p>
      )}
    </div>
  )
}

function StepLine({ step, start }: { step: AgentStep; start: string }) {
  const icon =
    step.kind === 'text' ? (
      <MessageSquareText className="size-3.5 text-muted-foreground" />
    ) : step.kind === 'tool' ? (
      <Wrench className="size-3.5 text-muted-foreground" />
    ) : step.ok === false ? (
      <CircleX className="size-3.5 text-failed" />
    ) : (
      <CircleCheck className="size-3.5 text-final" />
    )
  return (
    <li className={cn('flex gap-2 text-[12px] leading-relaxed', step.kind === 'result' && 'pl-4')} data-testid="call-step" data-kind={step.kind} data-ok={step.ok === false ? 'false' : undefined}>
      <span className="tabular w-11 shrink-0 text-right text-[10.5px] leading-[18px] text-faint">{offset(step.ts, start)}</span>
      <span className="mt-[2px] shrink-0">{icon}</span>
      <span className={cn('min-w-0 break-words', step.kind === 'text' && 'italic text-muted-foreground', step.kind === 'result' && 'text-muted-foreground', step.ok === false && 'text-failed')}>
        {step.kind === 'tool' && toolLabel(step.tool, step.summary) && (
          <span className="mr-1.5 font-mono text-[11px] font-medium text-foreground">{toolLabel(step.tool, step.summary)}</span>
        )}
        {step.kind === 'tool' ? <span className="font-mono text-[11px]">{step.summary}</span> : step.summary}
      </span>
    </li>
  )
}

// ---------------------------------------------------------------- transcript
function TranscriptTab({ projectId, call, cursor }: { projectId: string; call: RoleCall; cursor: Cursor }) {
  const source = useStore((s) => s.source)
  const t = useLoad<CallTranscript>(`${projectId}|${call.callId}|${call.finished ? 'done' : 'running'}`, () => source.callTranscript(projectId, call.callId))
  if (t.loading && !t.data) return <Note>Loading the transcript…</Note>
  if (t.error) return <Note>Couldn't load the transcript: {t.error}</Note>
  if (!t.data?.found) return <Note testId="transcript-missing">The CLI's transcript of this call isn't on this machine (a fake run, or a run from another machine).</Note>
  const items = t.data.items.filter((i) => !i.ts || shownAt(i.ts, cursor))
  if (!items.length) return <Note>Nothing in the transcript yet.</Note>
  return (
    <ol className="space-y-1.5" data-testid="call-transcript">
      {items.map((item, i) => (
        <FeedLine key={i} item={item} />
      ))}
    </ol>
  )
}

const SPEAKER: Record<FeedItem['role'], string> = { user: 'Sutra', assistant: 'Agent', system: 'CLI' }

function FeedLine({ item }: { item: FeedItem }) {
  const [open, setOpen] = useState(false)
  if (item.kind === 'tool') {
    const Icon = item.ok === undefined ? Circle : item.ok ? CircleCheck : CircleX
    return (
      <li data-testid="transcript-item" data-kind="tool">
        <button
          type="button"
          className="flex w-full items-start gap-1.5 rounded-md px-1 py-0.5 text-left text-[12px] hover:bg-muted/60 disabled:hover:bg-transparent"
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          disabled={!item.detail}
        >
          <Icon className={cn('mt-[3px] size-3.5 shrink-0', item.ok === false ? 'text-failed' : item.ok ? 'text-final' : 'text-muted-foreground')} />
          <span className="min-w-0 flex-1 break-words font-mono text-[11px]">
            {toolLabel(item.tool, item.text) && <span className="mr-1.5 font-medium">{toolLabel(item.tool, item.text)}</span>}
            {item.text}
          </span>
          {item.detail && <ChevronRight className={cn('mt-[3px] size-3 shrink-0 text-faint transition-transform motion-reduce:transition-none', open && 'rotate-90')} />}
        </button>
        {open && item.detail && <Pre className="ml-5 mt-1 max-h-60">{item.detail}</Pre>}
      </li>
    )
  }
  return (
    <li className="text-[12px] leading-relaxed" data-testid="transcript-item" data-kind="text" data-role={item.role}>
      <div className="text-[10.5px] font-medium text-faint">{SPEAKER[item.role] ?? item.role}</div>
      <div className={cn('whitespace-pre-wrap break-words', item.role === 'system' && 'text-failed', item.role === 'user' && 'text-muted-foreground')}>
        <Clamp text={item.text} />
      </div>
    </li>
  )
}

/** Long text shows its first lines, with "Show all". */
function Clamp({ text, lines = 12 }: { text: string; lines?: number }) {
  const [all, setAll] = useState(false)
  const split = text.split('\n')
  if (all || split.length <= lines) return <>{text}</>
  return (
    <>
      {split.slice(0, lines).join('\n')}
      {'\n'}
      <button type="button" className="text-[11px] text-muted-foreground underline hover:text-foreground" onClick={() => setAll(true)}>
        Show all {split.length} lines
      </button>
    </>
  )
}

function Pre({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <pre className={cn('scrollbar-thin overflow-auto rounded-md border bg-muted/40 px-2.5 py-2 font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-words', className)}>
      {children}
    </pre>
  )
}

// ---------------------------------------------------------------- instructions and message
function PromptTab({ projectId, callId, part }: { projectId: string; callId: string; part: 'instructions' | 'message' }) {
  const source = useStore((s) => s.source)
  const p = useLoad<CallPrompt>(`${projectId}|${callId}`, () => source.callPrompt(projectId, callId))
  if (p.loading && !p.data) return <Note>Loading…</Note>
  if (p.error || !p.data) return <Note testId="prompt-missing">Not recorded for this call: {p.error ?? 'no prompt'}.</Note>
  if (part === 'instructions') {
    return (
      <div className="space-y-1.5" data-testid="call-instructions">
        <p className="text-[11px] text-faint">The role's system prompt, the same for every call of its session.</p>
        <Pre className="max-h-[50vh]">{p.data.system_prompt || '(empty)'}</Pre>
      </div>
    )
  }
  return (
    <div className="space-y-1.5" data-testid="call-message">
      <p className="text-[11px] text-faint">{p.data.resume ? 'Sent to the running session.' : 'Sent to a new session.'}</p>
      <Pre className="max-h-[50vh]">{p.data.message || '(empty)'}</Pre>
      {p.data.json_schema != null && (
        <details className="text-[11px]">
          <summary className="cursor-pointer text-muted-foreground">Asked to reply in this JSON shape</summary>
          <Pre className="mt-1 max-h-60">{JSON.stringify(p.data.json_schema, null, 2)}</Pre>
        </details>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- events
function EventsTab({ call, record, state, events, cursor }: { call: RoleCall; record: CallRecord | null; state: SutraState; events: readonly SutraEvent[]; cursor: Cursor }) {
  const list = callEvents(call, record, events, cursor.seq)
  const shown = list.map((e) => ({ e, d: describe(e, state) })).filter((x) => !x.d.quiet)
  if (shown.length === 0) return <Note>No events from this call.</Note>
  return (
    <ul className="space-y-1" data-testid="call-events">
      {shown.map(({ e, d }) => (
        <li key={e.seq} className="flex gap-2 text-[12px] leading-relaxed">
          <span className={cn('mt-[7px] size-1.5 shrink-0 rounded-full', TONE_DOT[d.tone])} />
          <span className="min-w-0">{d.text}</span>
          <span className="tabular ml-auto shrink-0 text-[10.5px] text-faint">#{e.seq}</span>
        </li>
      ))}
    </ul>
  )
}
