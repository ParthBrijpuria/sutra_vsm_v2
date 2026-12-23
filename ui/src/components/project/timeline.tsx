import { useMemo, useState, type ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'
import type { SutraState } from '@/model/state'
import type { SutraEvent } from '@/model/events'
import { describe, type EventTone } from '@/model/labels'
import { getStore, useProjectEntry } from '@/store/store'
import { since } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Switch } from '@/components/ui/switch'
import { Empty } from '@/components/common/bits'
import { auditLine, firstSentence, hasMore } from '@/lib/short'
import { AuditResultView } from './contract-parts'
import { SentFiles } from '@/components/attachments/sent-files'

export const TONE_DOT: Record<EventTone, string> = {
  neutral: 'bg-foreground/40',
  info: 'bg-working',
  good: 'bg-final',
  warn: 'bg-blocked',
  bad: 'bg-failed',
  muted: 'bg-foreground/15',
}

const LIMIT = 500

/**
 * The project's event log, newest first. Clicking a row moves the replay scrubber there.
 * `filter` limits it to one unit's events (the unit detail panel).
 */
export function Timeline({ state, projectId, unitSeqs }: { state: SutraState; projectId: string; unitSeqs?: number[] }) {
  const entry = useProjectEntry(projectId)
  const [all, setAll] = useState(false)
  const events = entry?.replayer.all ?? []
  const shown = state.count
  const rows = useMemo(() => {
    const only = unitSeqs ? new Set(unitSeqs) : null
    const out: { e: SutraEvent; index: number }[] = []
    for (let i = shown - 1; i >= 0 && out.length < LIMIT; i--) {
      const e = events[i]
      if (only && !only.has(e.seq)) continue
      if (!all && describe(e, state).quiet) continue
      out.push({ e, index: i + 1 })
    }
    return out
    // events grows in place; length is part of the key
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [events, events.length, shown, all, unitSeqs, state])
  const start = events[0]?.ts

  return (
    <div className="pb-4">
      <div className="sticky top-0 z-10 flex items-center justify-between border-b bg-background/90 px-4 py-2 backdrop-blur">
        <span className="text-[11.5px] text-muted-foreground">{rows.length} events</span>
        <label className="flex items-center gap-2 text-[11.5px] text-muted-foreground">
          Agent calls and budget
          <Switch checked={all} onCheckedChange={setAll} size="sm" />
        </label>
      </div>
      {rows.length === 0 && <Empty>{shown > 0 && !all ? 'Only agent calls and budget so far. Turn them on above to see them.' : 'No events yet.'}</Empty>}
      <ol className="relative px-2 pt-2">
        {rows.map(({ e, index }) => {
          const d = describe(e, state)
          const current = index === shown
          const short = shortForm(e, state)
          return (
            <TimelineRow key={e.seq} detail={short?.detail}>
              <button
                type="button"
                onClick={() => getStore().setCursor(projectId, index)}
                className={cn(
                  'group flex w-full items-start gap-2.5 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-accent',
                  current && 'bg-accent/60',
                )}
                title="Replay up to this event"
              >
                <span className={cn('mt-[7px] size-1.5 shrink-0 rounded-full', TONE_DOT[d.tone])} />
                <span className={cn('min-w-0 flex-1 text-[12.5px] leading-snug', d.tone === 'muted' && 'text-muted-foreground')}>{short?.text ?? d.text}</span>
                <span className="tabular mt-px shrink-0 text-[10.5px] text-faint group-hover:text-muted-foreground">+{since(start, e.ts) || '0s'}</span>
              </button>
              {(e as { type: string }).type === 'attachments_added' && (
                <SentFiles projectId={projectId} files={state.attachments.find((x) => x.seq === e.seq)?.files ?? []} className="mb-1 ml-6" />
              )}
            </TimelineRow>
          )
        })}
      </ol>
    </div>
  )
}

/** A row, with a chevron that opens its detail when it has one (decision 12: short first). */
function TimelineRow({ detail, children }: { detail?: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  if (!detail) return <li>{children}</li>
  return (
    <li>
      <div className="flex items-start">
        <div className="min-w-0 flex-1">{children}</div>
        <button
          type="button"
          className="mt-1 rounded p-1 text-faint hover:bg-accent hover:text-foreground"
          aria-expanded={open}
          aria-label={open ? 'Hide details' : 'Show details'}
          onClick={() => setOpen((o) => !o)}
        >
          <ChevronRight className={cn('size-3.5 transition-transform motion-reduce:transition-none', open && 'rotate-90')} />
        </button>
      </div>
      {open && <div className="mb-1.5 ml-6 mr-2 border-l-2 border-border/70 pl-2.5 text-[12px] leading-relaxed">{detail}</div>}
    </li>
  )
}

/** The short line for events people read at length (audits, rework, answers), with the rest as detail. */
function shortForm(e: SutraEvent, state: SutraState): { text: string; detail?: ReactNode } | null {
  const name = (id: string | null | undefined) => (id && state.units[id]?.title) || id || 'project'
  if ((e as { type: string }).type === 'attachments_added') {
    const g = state.attachments.find((x) => x.seq === e.seq)
    const n = g ? g.files.filter((f) => !g.files.some((o) => o.annotated_of === f.path)).length : 0
    const ref = g?.messageRef ?? ''
    if (ref === 'library') return { text: `S4 took ${n === 1 ? 'an item' : `${n} items`} from the library` }
    const where = ref === 'goal' ? 'with the goal' : ref === 'intake' ? 'with your answers' : ref.startsWith('follow-up:') ? 'with a message' : ref.startsWith('approval:') ? 'with a decision' : ''
    return { text: `You attached ${n === 1 ? 'a file' : `${n} files`} ${where}`.trim() }
  }
  if (e.type === 'audit_completed') {
    const contract = state.units[e.result.unit_id]?.contract ?? null
    return {
      text: `${name(e.unit_id)}'s Auditor on ${name(e.result.unit_id)}: ${auditLine(e.result, contract?.acceptance ?? [])}`,
      detail: <AuditResultView units={state.units} result={e.result} repeated={e.repeated} contract={contract} className="mt-0" />,
    }
  }
  if (e.type === 'rework_routed') {
    const short = firstSentence(e.reason)
    return {
      text: `Rework sent to ${name(e.to_unit_id)}: ${short}`,
      detail: hasMore(e.reason, short) ? <p className="whitespace-pre-wrap">{e.reason}</p> : undefined,
    }
  }
  if (e.type === 'change_routed') {
    const full = describe(e, state).text
    const who = full.slice(0, full.indexOf(': ') + 2)
    const short = firstSentence(e.route.reason)
    return { text: who + short, detail: hasMore(e.route.reason, short) ? <p className="whitespace-pre-wrap">{e.route.reason}</p> : undefined }
  }
  if (e.type === 'question_answered') {
    const short = firstSentence(e.answer)
    return { text: `Answered: ${short}`, detail: hasMore(e.answer, short) ? <p className="whitespace-pre-wrap">{e.answer}</p> : undefined }
  }
  return null
}
