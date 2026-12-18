import { useEffect, useRef, useState } from 'react'
import { ArrowUp, FileText, Footprints, Loader2, MessageSquareQuote, ScrollText, X } from 'lucide-react'
import { getStore, useStore } from '@/store/store'
import { setObserverUi } from '@/model/observer-ui'
import { Markdown } from '@/lib/mini-md'
import { cn } from '@/lib/utils'
import { money } from '@/lib/format'
import type { Evidence, FlowStep, ObserverMessage, ObserverPlace } from '@/source/types'

const reason = (e: unknown) => (e as { detail?: string; message?: string })?.detail || (e as Error)?.message || 'Something went wrong.'
const status = (e: unknown) => (e as { status?: number })?.status

/** One saved thread (docs/observer.md 9): `run` or `call:<id>`. Reloads from the API; asks append. */
export function useThread(projectId: string, place: ObserverPlace) {
  const source = useStore((s) => s.source)
  const [messages, setMessages] = useState<ObserverMessage[]>([])
  const [thinking, setThinking] = useState(false)
  const [capped, setCapped] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    setMessages([])
    source.observerThread(projectId, place).then(
      (m) => live && setMessages(m),
      () => live && setMessages([]),
    )
    return () => {
      live = false
    }
  }, [projectId, place, source])

  const ask = async (question: string, selected?: string | null): Promise<ObserverMessage | null> => {
    setError(null)
    setCapped(null)
    setMessages((m) => [...m, { role: 'user', text_md: question, evidence: [] }])
    setThinking(true)
    try {
      const a = await source.observerAsk(projectId, place, question, selected)
      setMessages((m) => [...m, a])
      getStore().bumpObserver(projectId)
      return a
    } catch (e) {
      if (status(e) === 409) setCapped(reason(e))
      else setError(reason(e))
      setMessages((m) => m.slice(0, -1))
      return null
    } finally {
      setThinking(false)
    }
  }
  const raiseCap = async () => {
    await source.observerRaiseCap(projectId, 1)
    setCapped(null)
    getStore().bumpObserver(projectId)
  }
  return { messages, thinking, capped, error, ask, raiseCap }
}

/** Find the step a piece of evidence points at. */
export function stepOf(steps: FlowStep[], ev: Evidence): FlowStep | null {
  if (ev.kind === 'step') return steps.find((s) => s.step_id === ev.ref) ?? null
  if (ev.kind === 'call') return steps.find((s) => s.call_id === ev.ref || s.step_id === `call:${ev.ref}`) ?? null
  if (ev.kind === 'event') {
    const n = Number(String(ev.ref).replace(/^ev:/, ''))
    return steps.find((s) => s.event_seqs.includes(n)) ?? null
  }
  return null
}

/** Select (and scroll to) the step behind a piece of evidence; files open in their app. */
export function followEvidence(projectId: string, steps: FlowStep[], ev: Evidence) {
  if (ev.kind === 'file') {
    void getStore().source.openFile(projectId, ev.ref, null).catch(() => {})
    return
  }
  const st = stepOf(steps, ev)
  const id = st?.step_id ?? (ev.kind === 'step' ? ev.ref : ev.kind === 'call' ? `call:${ev.ref}` : null)
  if (!id) return
  setObserverUi(projectId, { mode: 'flow', selected: id, focusCall: st?.kind === 'call' ? (st.call_id ?? null) : null })
  requestAnimationFrame(() => document.querySelector(`[data-step="${CSS.escape(id)}"]`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }))
}

const EV_ICON = { step: Footprints, event: ScrollText, call: MessageSquareQuote, file: FileText }

export function EvidenceChips({ evidence, onPick }: { evidence: Evidence[]; onPick: (e: Evidence) => void }) {
  if (!evidence.length) return null
  return (
    <div className="flex flex-wrap gap-1" data-testid="evidence">
      {evidence.map((ev, i) => {
        const Icon = EV_ICON[ev.kind] ?? Footprints
        return (
          <button
            key={`${ev.kind}:${ev.ref}:${i}`}
            type="button"
            onClick={() => onPick(ev)}
            className="inline-flex max-w-[240px] items-center gap-1 rounded-md border bg-card px-1.5 py-0.5 text-[11px] text-muted-foreground transition-colors hover:border-foreground/30 hover:text-foreground"
            title={`${ev.kind} ${ev.ref}`}
            data-testid="evidence-chip"
          >
            <Icon className="size-3 shrink-0" />
            <span className="truncate">{ev.label || ev.ref}</span>
          </button>
        )
      })}
    </div>
  )
}

export function Messages({ messages, thinking, onEvidence, className }: { messages: ObserverMessage[]; thinking: boolean; onEvidence: (e: Evidence, all: Evidence[]) => void; className?: string }) {
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
  }, [messages.length, thinking])
  return (
    <div className={cn('space-y-3', className)} data-testid="ask-messages">
      {messages.map((m, i) =>
        m.role === 'user' ? (
          <div key={i} className="flex justify-end">
            <div className="max-w-[85%] rounded-2xl rounded-br-md bg-foreground px-3 py-1.5 text-[12.5px] whitespace-pre-wrap text-background">{m.text_md}</div>
          </div>
        ) : (
          <div key={i} className="space-y-1.5" data-testid="ask-answer">
            <Markdown text={m.text_md} />
            <EvidenceChips evidence={m.evidence} onPick={(e) => onEvidence(e, m.evidence)} />
            {(m.as_of_seq != null || m.cost_usd != null) && (
              <div className="text-[10.5px] text-faint">
                {m.as_of_seq != null && <>As of event {m.as_of_seq}</>}
                {m.as_of_seq != null && m.cost_usd != null && ' · '}
                {m.cost_usd != null && money(m.cost_usd)}
              </div>
            )}
          </div>
        ),
      )}
      {thinking && (
        <div className="flex items-center gap-2 text-[12px] text-muted-foreground" data-testid="ask-thinking">
          <Loader2 className="size-3.5 animate-spin" /> Reading the log…
        </div>
      )}
      <div ref={end} />
    </div>
  )
}

export function AskInput({ onAsk, disabled, placeholder, autoFocus }: { onAsk: (q: string) => void; disabled?: boolean; placeholder: string; autoFocus?: boolean }) {
  const [q, setQ] = useState('')
  const send = () => {
    const t = q.trim()
    if (!t || disabled) return
    onAsk(t)
    setQ('')
  }
  return (
    <div className="flex items-end gap-1.5 rounded-xl border bg-card px-2.5 py-1.5 shadow-xs focus-within:border-foreground/30">
      <textarea
        value={q}
        onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            send()
          }
        }}
        rows={1}
        autoFocus={autoFocus}
        placeholder={placeholder}
        aria-label={placeholder}
        className="max-h-32 min-h-[22px] flex-1 resize-none bg-transparent py-0.5 text-[12.5px] leading-relaxed outline-none placeholder:text-faint"
      />
      <button
        type="button"
        onClick={send}
        disabled={disabled || !q.trim()}
        className="flex size-6 shrink-0 items-center justify-center rounded-lg bg-foreground text-background transition-opacity disabled:opacity-30"
        aria-label="Ask"
      >
        <ArrowUp className="size-3.5" />
      </button>
    </div>
  )
}

export function CappedNote({ text, onRaise }: { text: string; onRaise: () => void }) {
  return (
    <div className="flex items-center gap-2 rounded-lg border border-blocked/40 bg-blocked/8 px-2.5 py-1.5 text-[12px]" data-testid="ask-capped">
      <span className="min-w-0 flex-1">{text || 'The observer reached its cap.'}</span>
      <button type="button" onClick={onRaise} className="shrink-0 rounded-md border bg-card px-2 py-0.5 text-[11.5px] font-medium hover:border-foreground/30">
        Raise cap +$1
      </button>
    </div>
  )
}

/** The run-wide ask bar docked at the bottom of the Flow canvas, answers above it. */
export function AskDock({ projectId, steps, selected }: { projectId: string; steps: FlowStep[]; selected: string | null }) {
  const t = useThread(projectId, 'run')
  const [open, setOpen] = useState(true)
  const glowFrom = (evidence: Evidence[]) => {
    const ids = evidence.map((e) => stepOf(steps, e)?.step_id ?? (e.kind === 'step' ? e.ref : null)).filter((x): x is string => !!x)
    setObserverUi(projectId, { glow: ids })
  }
  const ask = async (q: string) => {
    setOpen(true)
    const a = await t.ask(q, selected)
    if (a) glowFrom(a.evidence)
  }
  const shown = open && (t.messages.length > 0 || t.thinking)
  return (
    <div className="pointer-events-auto w-full max-w-[760px] space-y-1.5" data-testid="ask-dock">
      {shown && (
        <div className="relative rounded-xl border bg-panel/97 shadow-[0_8px_30px_-12px_rgb(0_0_0/0.3)] backdrop-blur">
          <button type="button" onClick={() => setOpen(false)} className="absolute top-2 right-2 rounded p-0.5 text-faint hover:bg-accent hover:text-foreground" aria-label="Hide answers">
            <X className="size-3.5" />
          </button>
          <Messages
            messages={t.messages}
            thinking={t.thinking}
            className="scrollbar-thin max-h-[34vh] overflow-y-auto px-3.5 py-3 pr-8"
            onEvidence={(e, all) => {
              glowFrom(all)
              followEvidence(projectId, steps, e)
            }}
          />
        </div>
      )}
      {t.capped && <CappedNote text={t.capped} onRaise={() => void t.raiseCap()} />}
      {t.error && <p className="px-1 text-[11.5px] text-failed">{t.error}</p>}
      <div className="flex items-center gap-1.5">
        <div className="min-w-0 flex-1">
          <AskInput onAsk={(q) => void ask(q)} disabled={t.thinking} placeholder={selected ? 'Ask about this run (the selected step is included)…' : 'Ask about this run, e.g. "what caused the signal?"'} />
        </div>
        {!open && t.messages.length > 0 && (
          <button type="button" onClick={() => setOpen(true)} className="shrink-0 rounded-lg border bg-card px-2 py-1 text-[11.5px] text-muted-foreground hover:text-foreground">
            {Math.ceil(t.messages.length / 2)} answer{t.messages.length > 2 ? 's' : ''}
          </button>
        )}
      </div>
    </div>
  )
}
