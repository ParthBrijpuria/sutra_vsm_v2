import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Pause, Play, Radio, RotateCcw } from 'lucide-react'
import { motion } from 'motion/react'
import type { SutraEvent } from '@/model/events'
import { describe, milestoneOf, type EventTone } from '@/model/labels'
import { since } from '@/lib/format'
import { cn } from '@/lib/utils'
import { MarkLayer } from '@/components/vsm/scrubber-marks'
import { clusterLabel, type Cluster, type Mark } from '@/model/marks'

const TONE_BG: Record<EventTone, string> = {
  neutral: 'var(--foreground)',
  info: 'var(--state-working)',
  good: 'var(--state-final)',
  warn: 'var(--state-blocked)',
  bad: 'var(--state-failed)',
  muted: 'var(--faint)',
}

interface Props {
  events: readonly SutraEvent[]
  /** Events shown, or null when following live. */
  cursor: number | null
  onCursor: (n: number | null) => void
  /** The live stream is down: the live end may be behind. */
  offline?: boolean
  className?: string
  /** Marks by kind (work, audit, rework, split, approval, alarm); without them, milestone ticks. */
  marks?: readonly Mark[]
  /** Units in focus (the drilled-in unit and its descendants): their marks are bright. Null: all. */
  focus?: ReadonlySet<string> | null
  /** A mark was clicked: the cursor has jumped to it; select its node. */
  onMark?: (m: Mark) => void
}

/**
 * The replay scrubber: drag through the event log to watch the organisation grow.
 * Positions are by event index, so bursts of activity get room to breathe.
 */
export function Scrubber({ events, cursor, onCursor, offline = false, className, marks, focus = null, onMark }: Props) {
  const total = events.length
  const shown = cursor ?? total
  const live = cursor === null
  const track = useRef<HTMLDivElement>(null)
  const [hover, setHover] = useState<number | null>(null)
  const [dragging, setDragging] = useState(false)
  const [playing, setPlaying] = useState(false)
  const [markHover, setMarkHover] = useState<Cluster | null>(null)
  const [width, setWidth] = useState(600)
  useEffect(() => {
    const el = track.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width || 600))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const markers = useMemo(
    () =>
      events
        .map((e, i) => ({ i: i + 1, m: milestoneOf(e) }))
        .filter((x): x is { i: number; m: NonNullable<ReturnType<typeof milestoneOf>> } => x.m !== null),
    // The event list grows in place, so its length is part of the key.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [events, events.length],
  )

  const fromX = useCallback(
    (clientX: number) => {
      const r = track.current?.getBoundingClientRect()
      if (!r || total === 0) return 0
      const f = Math.max(0, Math.min(1, (clientX - r.left) / r.width))
      return Math.round(f * total)
    },
    [total],
  )

  // The position as of the last change, not the last render: renders are coalesced per frame,
  // so two quick key presses must build on each other (Right, Shift+Right = 11, not 10).
  const shownRef = useRef(shown)
  shownRef.current = shown
  const set = useCallback(
    (n: number) => {
      const next = Math.min(total, Math.max(0, n))
      shownRef.current = next
      onCursor(next >= total ? null : next)
    },
    [onCursor, total],
  )

  // Replay: step through events with their recorded rhythm (compressed).
  useEffect(() => {
    if (!playing) return
    if (live) {
      setPlaying(false)
      return
    }
    const n = shownRef.current
    const cur = events[n - 1]
    const next = events[n]
    if (!next) {
      setPlaying(false)
      set(total)
      return
    }
    const gap = cur ? Math.min(900, Math.max(60, (Date.parse(next.ts) - Date.parse(cur.ts)) / 4)) : 200
    const t = setTimeout(() => set(n + 1), gap)
    return () => clearTimeout(t)
  }, [playing, shown, live, events, set, total])

  const onKey = (e: React.KeyboardEvent) => {
    const step = e.shiftKey ? 10 : 1
    if (e.key === 'ArrowLeft') {
      e.preventDefault()
      setPlaying(false)
      set(shownRef.current - step)
    } else if (e.key === 'ArrowRight') {
      e.preventDefault()
      set(shownRef.current + step)
    } else if (e.key === 'Home') {
      e.preventDefault()
      set(0)
    } else if (e.key === 'End') {
      e.preventDefault()
      set(total)
    } else if (e.key === ' ') {
      e.preventDefault()
      togglePlay()
    }
  }

  const togglePlay = () => {
    if (playing) return setPlaying(false)
    if (live || shown >= total) set(0)
    setPlaying(true)
  }

  const start = events[0]?.ts
  const atEvent = events[shown - 1]
  const hoverEvent = hover !== null && hover > 0 ? events[hover - 1] : null
  const frac = total ? shown / total : 1

  return (
    <div
      className={cn('flex h-11 items-center gap-2 rounded-xl border bg-panel/90 pr-2 pl-1 shadow-[0_8px_30px_-12px_rgb(0_0_0/0.25)] backdrop-blur-md', className)}
      data-testid="scrubber"
    >
      <button
        type="button"
        onClick={togglePlay}
        className="flex size-8 shrink-0 items-center justify-center rounded-lg text-foreground transition-colors hover:bg-accent disabled:opacity-40"
        aria-label={playing ? 'Pause replay' : live ? 'Replay from the start' : 'Play replay'}
        title={playing ? 'Pause replay' : live ? 'Replay from the start' : 'Play replay'}
        disabled={total === 0}
      >
        {playing ? <Pause className="size-4" /> : live ? <RotateCcw className="size-3.5" /> : <Play className="size-4" />}
      </button>

      <div
        ref={track}
        role="slider"
        tabIndex={0}
        aria-label="Replay"
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={shown}
        aria-valuetext={atEvent ? describe(atEvent).text : 'Start'}
        onKeyDown={onKey}
        onPointerDown={(e) => {
          ;(e.target as HTMLElement).setPointerCapture?.(e.pointerId)
          setDragging(true)
          setPlaying(false)
          set(fromX(e.clientX))
        }}
        onPointerMove={(e) => {
          setHover(fromX(e.clientX))
          if (dragging) set(fromX(e.clientX))
        }}
        onPointerUp={() => setDragging(false)}
        onPointerLeave={() => !dragging && setHover(null)}
        className="group relative flex h-full flex-1 cursor-pointer touch-none items-center outline-none select-none"
      >
        {/* track */}
        <div className="relative h-[5px] w-full overflow-visible rounded-full bg-subtle">
          <div
            className={cn('absolute inset-y-0 left-0 rounded-full', dragging ? '' : 'transition-[width] duration-150')}
            style={{ width: `${frac * 100}%`, background: live ? 'var(--foreground)' : 'var(--state-working)', opacity: live ? 0.22 : 0.55 }}
          />
          {marks ? (
            <MarkLayer
              marks={marks}
              total={total}
              width={width}
              focus={focus}
              shown={shown}
              onHover={setMarkHover}
              onMark={(m) => {
                setPlaying(false)
                set(m.i)
                onMark?.(m)
              }}
            />
          ) : markers.map(({ i, m }) => (
            <span
              key={i}
              className="absolute top-1/2 h-[9px] w-[2px] -translate-x-1/2 -translate-y-1/2 rounded-full transition-opacity"
              style={{ left: `${(i / total) * 100}%`, background: TONE_BG[m.tone], opacity: i <= shown ? 0.95 : 0.35 }}
              title={m.label}
            />
          ))}
          {/* head */}
          <motion.span
            className="absolute top-1/2 size-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 bg-panel shadow-sm group-focus-visible:ring-3 group-focus-visible:ring-ring/50"
            style={{ left: `${frac * 100}%`, borderColor: live ? 'var(--foreground)' : 'var(--state-working)' }}
            animate={{ scale: dragging ? 1.25 : 1 }}
          />
        </div>

        {markHover ? (
          <div
            className="pointer-events-none absolute bottom-full mb-2.5 w-max max-w-[340px] -translate-x-1/2 rounded-lg border bg-popover px-2.5 py-1.5 text-[11.5px] text-popover-foreground shadow-md"
            style={{ left: `${markHover.from * 100}%` }}
            data-testid="scrubber-mark-tip"
          >
            <div className="line-clamp-2">{clusterLabel(markHover)}</div>
            <div className="tabular text-[10.5px] text-muted-foreground">
              #{events[markHover.lead.i - 1]?.seq} · +{since(start, events[markHover.lead.i - 1]?.ts ?? start) || '0s'} · click to jump
            </div>
          </div>
        ) : hoverEvent && hover !== null && (
          <div
            className="pointer-events-none absolute bottom-full mb-2.5 w-max max-w-[320px] -translate-x-1/2 rounded-lg border bg-popover px-2.5 py-1.5 text-[11.5px] text-popover-foreground shadow-md"
            style={{ left: `${(hover / total) * 100}%` }}
          >
            <div className="truncate">{describe(hoverEvent).text}</div>
            <div className="tabular text-[10.5px] text-muted-foreground">
              #{hoverEvent.seq} · +{since(start, hoverEvent.ts)}
            </div>
          </div>
        )}
      </div>

      <div className="tabular w-[92px] shrink-0 text-right text-[11px] leading-tight text-muted-foreground">
        <div className="text-foreground/80">+{since(start, atEvent?.ts ?? start) || '0s'}</div>
        <div>
          {shown} / {total}
        </div>
      </div>

      <button
        type="button"
        onClick={() => {
          setPlaying(false)
          onCursor(null)
        }}
        className={cn(
          'flex h-7 shrink-0 items-center gap-1.5 rounded-md px-2 text-[11.5px] font-medium transition-colors',
          live ? (offline ? 'text-blocked' : 'text-final') : 'text-muted-foreground hover:bg-accent hover:text-foreground',
        )}
        aria-pressed={live}
        title={offline ? 'Not connected: reconnecting' : live ? 'Following live' : 'Back to live'}
      >
        {live && offline ? (
          <span className="relative inline-flex size-1.5 rounded-full bg-blocked" />
        ) : live ? (
          <span className="relative flex size-1.5">
            <span className="absolute inline-flex size-full animate-ping rounded-full bg-final opacity-60" />
            <span className="relative inline-flex size-1.5 rounded-full bg-final" />
          </span>
        ) : (
          <Radio className="size-3.5" />
        )}
        {offline ? 'Offline' : 'Live'}
      </button>
    </div>
  )
}
