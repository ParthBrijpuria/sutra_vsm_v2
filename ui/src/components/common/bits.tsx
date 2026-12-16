import type { ReactNode } from 'react'
import type { BudgetBundle } from '@/contracts/types'
import { cn } from '@/lib/utils'
import { duration, money, pct } from '@/lib/format'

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

/** One row per budget dimension: spent of allowed. */
export function BudgetTable({ allowed, spent, reserve }: { allowed: BudgetBundle; spent: BudgetBundle; reserve?: BudgetBundle }) {
  const rows: [string, number, number, (n: number) => string][] = [
    ['Cost', spent.cost_usd, allowed.cost_usd, (n) => money(n)],
    ['Turns', spent.turns, allowed.turns, (n) => String(Math.round(n))],
    ['Time', spent.seconds, allowed.seconds, (n) => duration(n)],
  ]
  return (
    <div className="space-y-2.5">
      {rows.map(([label, s, a, f]) => {
        const frac = a > 0 ? s / a : 0
        return (
          <div key={label} className="space-y-1">
            <div className="flex items-baseline justify-between text-[12px]">
              <span className="text-muted-foreground">{label}</span>
              <span className="tabular">
                {f(s)} <span className="text-faint">of {f(a)}</span>
              </span>
            </div>
            <Meter value={frac} tone={frac > 0.9 ? 'bad' : frac > 0.75 ? 'warn' : 'neutral'} />
          </div>
        )
      })}
      {reserve && (
        <p className="text-[11.5px] text-muted-foreground">
          Reserve held back for rework: <span className="tabular text-foreground/80">{money(reserve.cost_usd)} · {reserve.turns} turns</span>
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
