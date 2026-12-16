import { memo, useContext, useEffect, useState } from 'react'
import { Handle, Position, type Node, type NodeProps } from '@xyflow/react'
import { motion } from 'motion/react'
import { STATE_COLOR } from './colors'
import { Check, CircleAlert, Hand, Pause, X, Lock } from 'lucide-react'
import type { CheckLevel, Role, UnitState } from '@/contracts/types'
import { cn } from '@/lib/utils'
import { STATE_LABEL, ROLE_LABEL } from '@/model/labels'
import { money, pct, duration } from '@/lib/format'
import { HUB_DY, NODE_H, NODE_W } from './layout'
import { EffectsContext, ZoomTierContext } from './context'
import { type NodeFlash, TONE_VAR } from './pulses'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'

export const META_ROLES: Role[] = ['s2', 's3', 's3*', 's4', 's5']

export interface UnitNodeData extends Record<string, unknown> {
  id: string
  title: string
  goal: string
  state: UnitState
  kind: 'leaf' | 'viable'
  isRoot: boolean
  childCount: number
  checks: Partial<Record<CheckLevel, boolean>>
  pending: number
  active: Role[]
  recent: Role[]
  purpose: string | null
  /** The last call failed and nothing is running: shown as a quiet warning on the card. */
  callFailed: string | null
  /** Held: waiting on the user's note or Stop (the reason, for the tooltip). */
  held: string | null
  activeRole: Role | null
  budgetUsed: number
  budgetLabel: string
  low: boolean
  failed: boolean
  blocked: boolean
  paused: boolean
  cancelled: boolean
  signal: boolean
  selected: boolean
  s2Active: boolean
  s2Recent: boolean
  isNew: boolean
  reworking: boolean
}

export type UnitNodeType = Node<UnitNodeData, 'unit'>

export { STATE_COLOR }

function useFlash(unit: string) {
  const bus = useContext(EffectsContext)
  const [flash, setFlash] = useState<NodeFlash | null>(null)
  useEffect(() => {
    if (!bus) return
    const timers: ReturnType<typeof setTimeout>[] = []
    const off = bus.on((fx) => {
      if (fx.kind !== 'flash' || fx.unit !== unit) return
      timers.push(setTimeout(() => setFlash(fx), fx.delay))
      timers.push(setTimeout(() => setFlash((f) => (f?.key === fx.key ? null : f)), fx.delay + 1100))
    })
    return () => {
      off()
      timers.forEach(clearTimeout)
    }
  }, [bus, unit])
  return flash
}

export const UnitNode = memo(function UnitNode({ data }: NodeProps<UnitNodeType>) {
  const tier = useContext(ZoomTierContext)
  const flash = useFlash(data.id)
  const live = data.active.length > 0
  const stateColor = data.failed ? 'var(--state-failed)' : data.blocked || data.paused ? 'var(--state-blocked)' : STATE_COLOR[data.state]
  const stateText = data.failed
    ? 'Failed'
    : data.cancelled
      ? 'Cancelled'
      : data.paused
        ? 'Paused'
        : data.blocked
          ? 'Waiting for an interface'
          : data.reworking
            ? 'Reworking'
            : STATE_LABEL[data.state]

  return (
    <motion.div
      initial={data.isNew ? { opacity: 0, scale: 0.82 } : false}
      animate={{ opacity: data.cancelled ? 0.55 : 1, scale: 1 }}
      transition={{ type: 'spring', stiffness: 260, damping: 24 }}
      style={{ width: NODE_W, height: NODE_H }}
      className="relative"
      data-testid={`unit-${data.id}`}
      data-state={data.state}
    >
      <Handle type="target" position={Position.Top} className="sutra-handle" isConnectable={false} />
      <Handle type="source" position={Position.Bottom} className="sutra-handle" isConnectable={false} />

      {/* Glow for the active unit; a red halo while a signal is open. */}
      <div
        aria-hidden
        className={cn('pointer-events-none absolute -inset-[5px] rounded-[18px] opacity-0 transition-opacity duration-500', live && 'sutra-glow opacity-100')}
        style={{ ['--glow' as string]: data.signal ? 'var(--state-failed)' : 'var(--state-working)' }}
      />
      {flash && (
        <motion.div
          key={flash.key}
          aria-hidden
          className="pointer-events-none absolute -inset-[3px] rounded-[16px] border-2"
          style={{ borderColor: TONE_VAR[flash.tone] }}
          initial={{ opacity: 0.9, scale: 1 }}
          animate={{ opacity: 0, scale: flash.tone === 'signal' ? 1.12 : 1.05 }}
          transition={{ duration: 1, ease: 'easeOut' }}
        />
      )}

      <div
        className={cn(
          'relative flex h-full flex-col overflow-hidden rounded-[13px] border bg-panel px-3.5 py-3 text-left shadow-[0_1px_2px_rgb(0_0_0/0.04),0_2px_8px_-2px_rgb(0_0_0/0.05)] transition-[border-color,box-shadow,background-color] duration-300 dark:shadow-[0_1px_0_rgb(255_255_255/0.03)_inset,0_8px_24px_-12px_rgb(0_0_0/0.6)]',
          data.selected ? 'border-foreground/70 ring-[3px] ring-foreground/10' : 'border-border hover:border-foreground/25',
          data.failed && 'border-failed/70 bg-[color-mix(in_oklch,var(--panel),var(--state-failed)_6%)]',
          data.signal && !data.failed && 'border-failed/60',
          data.blocked && !data.failed && 'border-dashed border-blocked/70',
          data.held && !data.failed && 'border-blocked/70 bg-[color-mix(in_oklch,var(--panel),var(--state-blocked)_5%)]',
        )}
      >
        {tier === 'far' ? (
          <FarContent data={data} stateColor={stateColor} />
        ) : (
          <>
            <div className="flex items-start gap-2">
              <StateDot color={stateColor} live={live} />
              <div className="min-w-0 flex-1">
                <div className="truncate text-[13.5px] leading-5 font-semibold tracking-[-0.01em]">{data.title}</div>
              </div>
              <span className={cn('tabular mt-[3px] text-[10.5px]', data.low ? 'text-failed' : 'text-faint')}>{pct(Math.min(1, data.budgetUsed))}</span>
              <BudgetRing used={data.budgetUsed} low={data.low} label={data.budgetLabel} />
            </div>

            {tier === 'near' && <div className="mt-0.5 line-clamp-1 pl-4 text-[11px] text-muted-foreground">{data.goal || '—'}</div>}

            <div className="mt-1 flex min-w-0 items-center gap-1.5 pl-4 text-[11.5px]">
              {live && data.purpose ? (
                <span className="flex min-w-0 items-center gap-1.5">
                  <span className="shrink-0 font-mono text-[10.5px] font-medium" style={{ color: 'var(--state-working)' }}>
                    {data.activeRole === 'leaf' ? 'Leaf' : data.activeRole?.toUpperCase()}
                  </span>
                  <span className="sutra-shimmer truncate">{capitalise(data.purpose)}</span>
                </span>
              ) : (
                <span className="truncate font-medium" style={{ color: stateColor }}>
                  {stateText}
                </span>
              )}
              {!live && data.kind === 'viable' && (
                <span className="truncate text-muted-foreground">· {data.childCount} units</span>
              )}
              {!live && data.callFailed && (
                <span className="flex shrink-0 items-center gap-1 text-failed" title={data.callFailed}>
                  <CircleAlert className="size-3" />
                  <span className="text-[10.5px]">call failed</span>
                </span>
              )}
              {data.held && (
                <span className="flex shrink-0 items-center gap-1 font-medium text-blocked" title={data.held} data-testid="held-badge">
                  <Hand className="size-3" />
                  <span className="text-[10.5px]">needs your note</span>
                </span>
              )}
              {data.paused && <Pause className="size-3 shrink-0 text-blocked" />}
              {data.blocked && <Lock className="size-3 shrink-0 text-blocked" />}
            </div>

            <div className="mt-auto flex items-center justify-between pl-4">
              <Ticks checks={data.checks} isRoot={data.isRoot} />
              <ActivityDots active={data.active} recent={data.recent} />
            </div>
          </>
        )}
      </div>

      {data.pending > 0 && (
        <motion.div
          initial={{ scale: 0 }}
          animate={{ scale: 1 }}
          transition={{ type: 'spring', stiffness: 500, damping: 22 }}
          className="absolute -top-2 -right-2 flex h-5 min-w-5 items-center justify-center rounded-full bg-blocked px-1.5 text-[10.5px] font-semibold text-white shadow-sm ring-2 ring-canvas dark:text-black"
          title={`${data.pending} waiting for your approval`}
        >
          <span className="absolute inset-0 animate-ping rounded-full bg-blocked opacity-40" />
          <span className="relative tabular">{data.pending}</span>
        </motion.div>
      )}

      {data.childCount > 0 && <Hub active={data.s2Active} recent={data.s2Recent} />}
    </motion.div>
  )
})

function capitalise(s: string) {
  return s.charAt(0).toUpperCase() + s.slice(1)
}

function FarContent({ data, stateColor }: { data: UnitNodeData; stateColor: string }) {
  return (
    <div className="flex h-full flex-col justify-center gap-2">
      <div className="flex items-center gap-2.5">
        <StateDot color={stateColor} live={data.active.length > 0} big />
        <div className="truncate text-[22px] leading-7 font-semibold tracking-[-0.02em]">{data.title}</div>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-subtle">
        <div className="h-full rounded-full transition-[width] duration-500" style={{ width: pct(Math.min(1, data.budgetUsed)), background: data.low ? 'var(--state-failed)' : 'var(--faint)' }} />
      </div>
    </div>
  )
}

function StateDot({ color, live, big }: { color: string; live: boolean; big?: boolean }) {
  return (
    <span className={cn('relative mt-[6px] flex shrink-0 items-center justify-center', big ? 'size-3 mt-0' : 'size-2')}>
      {live && <span className="absolute inline-flex size-full animate-ping rounded-full opacity-60" style={{ background: color }} />}
      <span className="relative inline-flex size-full rounded-full transition-colors duration-500" style={{ background: color }} />
    </span>
  )
}

function BudgetRing({ used, low, label }: { used: number; low: boolean; label: string }) {
  const r = 9
  const c = 2 * Math.PI * r
  const u = Math.max(0, Math.min(1, used))
  const color = low || u > 0.9 ? 'var(--state-failed)' : u > 0.75 ? 'var(--state-blocked)' : 'var(--foreground)'
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <svg viewBox="0 0 24 24" className="-mt-0.5 -mr-1 size-6 shrink-0 -rotate-90" aria-label={`Budget used ${pct(u)}`}>
          <circle cx="12" cy="12" r={r} fill="none" stroke="var(--border)" strokeWidth="2.5" />
          <circle
            cx="12"
            cy="12"
            r={r}
            fill="none"
            stroke={color}
            strokeOpacity={low || u > 0.75 ? 1 : 0.55}
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeDasharray={`${c * u} ${c}`}
            style={{ transition: 'stroke-dasharray 600ms cubic-bezier(.2,.8,.2,1), stroke 300ms' }}
          />
        </svg>
      </TooltipTrigger>
      <TooltipContent side="top">{label}</TooltipContent>
    </Tooltip>
  )
}

const TICK_LEVELS: CheckLevel[] = ['unit', 'parent', 'root']

function Ticks({ checks, isRoot }: { checks: Partial<Record<CheckLevel, boolean>>; isRoot: boolean }) {
  const levels = isRoot ? TICK_LEVELS.filter((l) => l !== 'parent') : TICK_LEVELS
  return (
    <div className="flex items-center gap-2" aria-label="Checks">
      {levels.map((l) => {
        const v = checks[l]
        return (
          <span
            key={l}
            className={cn(
              'flex items-center gap-[3px] text-[10.5px] transition-colors duration-300',
              v === true ? 'text-foreground/80' : v === false ? 'text-failed' : 'text-faint',
            )}
            title={`${l} check: ${v === true ? 'passed' : v === false ? 'failed' : 'pending'}`}
          >
            {v === true ? (
              <motion.span initial={{ scale: 0.4 }} animate={{ scale: 1 }} transition={{ type: 'spring', stiffness: 600, damping: 18 }}>
                <Check className="size-3 text-final" strokeWidth={3} />
              </motion.span>
            ) : v === false ? (
              <X className="size-3" strokeWidth={3} />
            ) : (
              <span className="mx-[2px] size-[7px] rounded-full border border-current" />
            )}
            {l}
          </span>
        )
      })}
    </div>
  )
}

function ActivityDots({ active, recent }: { active: Role[]; recent: Role[] }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <div className="flex items-center gap-[5px]" aria-label="Meta-system activity">
          {META_ROLES.map((r) => {
            const on = active.includes(r)
            const warm = !on && recent.includes(r)
            return (
              <span
                key={r}
                className={cn('size-[6px] rounded-full transition-all duration-500', on && 'sutra-dot-on', !on && !warm && 'bg-foreground/12', warm && 'bg-foreground/45')}
                style={on ? { background: 'var(--state-working)' } : undefined}
              />
            )
          })}
        </div>
      </TooltipTrigger>
      <TooltipContent side="bottom" className="flex-col items-start gap-0.5">
        {META_ROLES.map((r) => (
          <div key={r} className="flex items-center gap-2">
            <span className={cn('size-1.5 rounded-full', active.includes(r) ? 'bg-working' : recent.includes(r) ? 'bg-background/70' : 'bg-background/25')} />
            {ROLE_LABEL[r]}
            {active.includes(r) ? ' · active' : ''}
          </div>
        ))}
      </TooltipContent>
    </Tooltip>
  )
}

/** The unit's S2: interface edges between its children route through here. */
function Hub({ active, recent }: { active: boolean; recent: boolean }) {
  return (
    <div
      className="pointer-events-none absolute left-1/2 flex h-[18px] -translate-x-1/2 -translate-y-1/2 items-center rounded-full border bg-panel px-1.5 font-mono text-[9.5px] font-semibold tracking-wide transition-colors duration-300"
      style={{
        top: NODE_H + HUB_DY,
        borderColor: active ? 'var(--state-accepted)' : 'var(--border)',
        color: active ? 'var(--state-accepted)' : recent ? 'var(--foreground)' : 'var(--faint)',
      }}
    >
      {active && <span className="absolute inset-0 animate-ping rounded-full border border-accepted opacity-50" />}
      S2
    </div>
  )
}

export function budgetLabel(used: number, spent: number, total: number, turnsSpent: number, turns: number, secs: number) {
  return `${pct(used)} used · ${money(spent)} of ${money(total)} · ${turnsSpent}/${turns} turns · ${duration(secs)}`
}

export const nodeTypes = { unit: UnitNode }
