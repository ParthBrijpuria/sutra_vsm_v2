import { useMemo } from 'react'
import { cn } from '@/lib/utils'
import { clusterLabel, clusterMarks, markColor, type Cluster, type Mark } from '@/model/marks'

/** The scrubber's marks (docs/vsm-view.md, decision 21), drawn over its track; the logic is in `@/model/marks`. */
interface LayerProps {
  marks: readonly Mark[]
  total: number
  width: number
  focus: ReadonlySet<string> | null
  shown: number
  onMark: (m: Mark) => void
  onHover: (c: Cluster | null) => void
}

/** The marks, drawn over the scrubber's track (which is the positioned parent). */
export function MarkLayer({ marks, total, width, focus, shown, onMark, onHover }: LayerProps) {
  const clusters = useMemo(() => clusterMarks(marks, total, width, focus), [marks, total, width, focus])
  return (
    <>
      {clusters.map((c) => {
        const color = markColor(c.lead)
        const past = c.from * total <= shown
        const opacity = c.bright ? (past ? 1 : 0.55) : 0.18
        const common = {
          type: 'button' as const,
          tabIndex: -1,
          'aria-label': clusterLabel(c),
          'data-testid': 'scrubber-mark',
          'data-kind': c.lead.kind,
          'data-kinds': [...new Set(c.marks.map((m) => m.kind))].join(' '),
          'data-count': c.marks.length,
          'data-bright': c.bright ? '1' : '0',
          'data-index': c.lead.i,
          onPointerDown: (e: React.PointerEvent) => e.stopPropagation(), // a click on a mark is not a drag
          onClick: (e: React.MouseEvent) => {
            e.stopPropagation()
            onMark(c.marks[0])
          },
          onPointerEnter: () => onHover(c),
          onPointerLeave: () => onHover(null),
        }
        if (c.lane !== 'point') {
          const left = c.from * 100
          const w = Math.max((c.to - c.from) * 100, (3 / Math.max(1, width)) * 100)
          return (
            <button
              key={`${c.lane}-${c.lead.i}`}
              {...common}
              className={cn('absolute h-[4px] cursor-pointer rounded-full transition-opacity hover:h-[6px]', c.lane === 'work' ? 'top-[calc(50%+6px)]' : 'top-[calc(50%-10px)]')}
              style={{ left: `${left}%`, width: `${w}%`, background: color, opacity: c.lane === 'work' ? opacity * 0.8 : opacity }}
            />
          )
        }
        const many = c.marks.length > 1
        return (
          <button
            key={`p-${c.lead.i}`}
            {...common}
            className={cn(
              'absolute top-1/2 z-[1] flex -translate-x-1/2 -translate-y-1/2 cursor-pointer items-center justify-center border border-panel text-[8.5px] leading-none font-semibold text-white transition-[opacity,transform] hover:scale-125',
              many ? 'h-[13px] min-w-[13px] rounded-full px-[3px]' : c.lead.kind === 'rework' ? 'size-[9px] rotate-45 rounded-[2px]' : c.lead.kind === 'alarm' ? 'size-[11px] rounded-full ring-2 ring-[color-mix(in_oklch,var(--state-failed)_35%,transparent)]' : 'size-[9px] rounded-full',
            )}
            style={{ left: `${c.from * 100}%`, background: color, opacity }}
          >
            {many ? <span className="tabular">{c.marks.length > 99 ? '99+' : c.marks.length}</span> : null}
          </button>
        )
      })}
    </>
  )
}
