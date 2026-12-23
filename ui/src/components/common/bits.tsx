import type { ReactNode } from 'react'
import type { BudgetBundle } from '@/contracts/types'
import { cn } from '@/lib/utils'
import { duration, money, over, pct } from '@/lib/format'
import { CircleAlert, RotateCw } from 'lucide-react'
import { useState } from 'react'
import { stallOf } from '@/model/stall'
import { getStore, useProjectEntry } from '@/store/store'
import { Button } from '@/components/ui/button'
import type { UnitModel } from '@/model/state'
import { ROLE_LABEL } from '@/model/labels'

export function Section({ title, aside, children, className }: { title: ReactNode; aside?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cn('space-y-2.5', className)}>
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-[11.5px] font-medium text-muted-foreground">{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  )
}

export function Empty({ children, className }: { children: ReactNode; className?: string }) {
  return <p className={cn('px-4 py-8 text-center text-[13px] leading-relaxed text-muted-foreground', className)}>{children}</p>
}

export function Meter({ value, tone = 'neutral', className }: { value: number; tone?: 'neutral' | 'warn' | 'bad'; className?: string }) {
  const v = Math.max(0, Math.min(1, value))
  const bg = tone === 'bad' ? 'var(--state-failed)' : tone === 'warn' ? 'var(--state-blocked)' : 'var(--foreground)'
  return (
    <div className={cn('h-1 overflow-hidden rounded-full bg-subtle', className)}>
      <div className="h-full rounded-full transition-[width] duration-500" style={{ width: pct(v), background: bg, opacity: tone === 'neutral' ? 0.55 : 1 }} />
    </div>
  )
}

/** One row per budget dimension: spent of allowed. `settled`: the unit is done, so using all it kept isn't running low. */
export function BudgetTable({ allowed, spent, reserve, reserveLabel = 'Reserve held back for rework', settled }: { allowed: BudgetBundle; spent: BudgetBundle; reserve?: BudgetBundle | null; reserveLabel?: string; settled?: boolean }) {
  const rows: [string, number, number, (n: number) => string][] = [
    ['Cost', spent.cost_usd, allowed.cost_usd, (n) => money(n)],
    ['Turns', spent.turns, allowed.turns, (n) => String(Math.round(n))],
    ['Time', spent.seconds, allowed.seconds, (n) => duration(n)],
  ]
  // An overrun eats the reserve too.
  const held = (d: 'cost_usd' | 'turns') => Math.min(reserve?.[d] ?? 0, Math.max(0, allowed[d] - spent[d]))
  return (
    <div className="space-y-2.5">
      {rows.map(([label, s, a, f]) => {
        const frac = a > 0 ? s / a : 0
        const past = over(s, a, f)
        return (
          <div key={label} className="space-y-1">
            <div className="flex items-baseline justify-between text-[12px]">
              <span className="text-muted-foreground">{label}</span>
              <span className="tabular">
                {f(s)} <span className="text-faint">of {f(a)}</span>
                {past && <span className="ml-1.5 text-failed">{past}</span>}
              </span>
            </div>
            <Meter value={past ? 1 : frac} tone={past ? 'bad' : settled ? 'neutral' : frac > 0.9 ? 'bad' : frac > 0.75 ? 'warn' : 'neutral'} />
          </div>
        )
      })}
      {reserve && (reserve.cost_usd > 0 || reserve.turns > 0) && (
        <p className="text-[11.5px] text-muted-foreground">
          {reserveLabel}: <span className="tabular text-foreground/80">{money(held('cost_usd'))} · {held('turns')} turns</span>
        </p>
      )}
    </div>
  )
}

export function Chip({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={cn('inline-flex h-5 items-center rounded-md bg-subtle px-1.5 text-[11px] text-muted-foreground', className)}>{children}</span>
}

export function Mono({ children, className }: { children: ReactNode; className?: string }) {
  return <code className={cn('rounded bg-subtle px-1 py-px font-mono text-[11.5px]', className)}>{children}</code>
}

/**
 * A unit has stopped: its role gave up (driver_failed, with Retry) or its last call failed and
 * nothing is running. Say so plainly instead of looking busy.
 */
export function CallFailure({ unit, projectId, className }: { unit: UnitModel; projectId: string; className?: string }) {
  const stall = stallOf(unit)
  const entry = useProjectEntry(projectId)
  const replaying = !!entry && entry.cursor !== null
  const [retrying, setRetrying] = useState<number | null>(null)
  if (!stall) return null
  const f = stall.failure
  const canRetry = stall.kind === 'driver' && stall.failure.retryable && !replaying
  const busy = stall.kind === 'driver' && retrying === stall.failure.seq
  const retry = async () => {
    if (stall.kind !== 'driver') return
    setRetrying(stall.failure.seq)
    try {
      await getStore().source.retryUnit(projectId, unit.id, stall.failure.seq)
    } catch {
      setRetrying(null) // the toast says why
    }
  }
  return (
    <div className={cn('flex gap-2.5 rounded-lg border border-failed/30 bg-failed/6 px-3 py-2.5 text-[12.5px]', className)} role="status" data-testid="call-failure">
      <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-failed" />
      <div className="min-w-0 flex-1 space-y-0.5">
        <div className="font-medium">
          {ROLE_LABEL[f.role]} couldn't finish{stall.kind === 'call' && stall.failure.purpose ? ` “${stall.failure.purpose}”` : ''}
        </div>
        <div className="break-words text-muted-foreground">{f.error.length > 240 ? `${f.error.slice(0, 240)}…` : f.error}</div>
        <div className="text-faint">
          Nothing is running for this unit now.
          {stall.kind === 'driver' && !stall.failure.retryable && ' This one can\'t be retried; a change request can route around it.'}
        </div>
      </div>
      {canRetry && (
        <Button size="sm" variant="outline" className="shrink-0 self-center" disabled={busy} onClick={() => void retry()}>
          <RotateCw className={cn(busy && 'animate-spin')} /> {busy ? 'Retrying' : 'Retry'}
        </Button>
      )}
    </div>
  )
}
