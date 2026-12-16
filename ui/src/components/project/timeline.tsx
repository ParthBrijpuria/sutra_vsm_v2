import { useMemo, useState } from 'react'
import type { SutraState } from '@/model/state'
import type { SutraEvent } from '@/model/events'
import { describe, type EventTone } from '@/model/labels'
import { getStore, useProjectEntry } from '@/store/store'
import { since } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Switch } from '@/components/ui/switch'
import { Empty } from '@/components/common/bits'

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
          return (
            <li key={e.seq}>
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
                <span className={cn('min-w-0 flex-1 text-[12.5px] leading-snug', d.tone === 'muted' && 'text-muted-foreground')}>{d.text}</span>
                <span className="tabular mt-px shrink-0 text-[10.5px] text-faint group-hover:text-muted-foreground">+{since(start, e.ts) || '0s'}</span>
              </button>
            </li>
          )
        })}
      </ol>
    </div>
  )
}
