import type { BudgetBundle } from '@/contracts/types'

export function money(v: number, digits?: number): string {
  const d = digits ?? (v !== 0 && Math.abs(v) < 0.1 ? 3 : 2)
  return `$${v.toFixed(d)}`
}

/** "$0.30 over" once spending passed the budget, else ''. */
export function over(spent: number, allowed: number, f: (n: number) => string = money): string {
  return spent - allowed > 0.0005 ? `${f(spent - allowed)} over` : ''
}

export function duration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)}s`
  const m = Math.floor(seconds / 60)
  if (m < 60) {
    const s = Math.round(seconds % 60)
    return s ? `${m}m ${s}s` : `${m}m`
  }
  const h = Math.floor(m / 60)
  const mm = m % 60
  return mm ? `${h}h ${mm}m` : `${h}h`
}

export function bundle(b: BudgetBundle): string {
  return `${money(b.cost_usd)} · ${b.turns} turns${b.seconds ? ` · ${duration(b.seconds)}` : ''}`
}

export function clock(ts: string | null | undefined): string {
  if (!ts) return ''
  const d = new Date(ts)
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

/** Elapsed between two timestamps, e.g. "+1m 12s". */
export function since(start: string | null | undefined, ts: string | null | undefined): string {
  if (!start || !ts) return ''
  const s = Math.max(0, (Date.parse(ts) - Date.parse(start)) / 1000)
  return duration(s)
}

export function relative(ts: string | null | undefined, now = Date.now()): string {
  if (!ts) return ''
  const s = Math.round((now - Date.parse(ts)) / 1000)
  if (s < 45) return 'just now'
  if (s < 3600) return `${Math.round(s / 60)}m ago`
  if (s < 86400) return `${Math.round(s / 3600)}h ago`
  return new Date(ts).toLocaleDateString([], { month: 'short', day: 'numeric' })
}

export function pct(v: number): string {
  return `${Math.round(v * 100)}%`
}

export function plural(n: number, word: string, many = `${word}s`) {
  return `${n} ${n === 1 ? word : many}`
}

/**
 * A project title for display: a goal pasted with markdown markers ("> Build…", "# Plan…", "- …") or wrapped
 * in quotes reads cleanly. Display only; the stored name and goal stay as typed.
 */
export function projectTitle(text: string | null | undefined): string {
  let t = (text ?? '').trim()
  for (let prev = ''; prev !== t; ) {
    prev = t
    t = t.replace(/^(?:>+\s*|#+\s+|[-*]\s+)+/, '').trim()
    t = t.replace(/^["'“‘`]+|["'”’`]+$/g, '').trim()
  }
  return t || (text ?? '').trim()
}
