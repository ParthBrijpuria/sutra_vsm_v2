import type { BudgetBundle, IdentityStatement, IntakeQuestion } from '@/contracts/types'
import { firstSentence } from '@/lib/short'

// The intake redesign (docs/intake-redesign.md) adds fields that older runs don't have. Everything
// here reads them loosely and falls back, so old data still reads well.

export { criterionTitle, firstSentence } from '@/lib/short'

/** The identity in one sentence: `summary`, or the statement's first sentence. */
export function identitySummary(id: IdentityStatement): string {
  const s = (id as IdentityStatement & { summary?: string }).summary?.trim()
  return s || firstSentence(id.statement, 220)
}

export interface QuestionView {
  question: string
  why: string
  /** 0–4 short choices; none means a free-text answer. */
  options: string[]
  /** Sutra's default: one of the options, or a short assumption. */
  default: string
}

export function questionView(q: IntakeQuestion): QuestionView {
  const x = q as IntakeQuestion & { options?: string[]; default?: string }
  return { question: q.question, why: q.why, options: (x.options ?? []).filter(Boolean).slice(0, 4), default: x.default?.trim() ?? '' }
}

/** A library item S4 decided to use or adapt: `ReuseChoice` in sutra/core. */
export interface Reuse {
  item_id: string
  use: 'use' | 'adapt' | 'ignore'
  why: string
  title: string
  from_project: string
}

/** What this design takes from earlier projects; designs from before the library have none. */
export function readReuse(analysis: unknown): Reuse[] {
  const raw = (analysis as { reuse?: unknown } | null)?.reuse
  return Array.isArray(raw) ? (raw as Reuse[]).filter((r) => r && (r.use === 'use' || r.use === 'adapt')) : []
}

/** The user's edited structure, sent with an approval (8). */
export interface StructureEdit {
  split: boolean
  units: { title: string; goal: string }[]
}

/** A quick fix offered beside a warning (11): `QuickFix` in sutra/core. */
export interface DesignFix {
  kind: 'raise_budget' | 'use_units' | 'sutra_decides' | string
  label: string
  /** raise_budget: the budget to approve with. */
  budget?: BudgetBundle | null
  /** use_units: the number of units to set the editor to. */
  units?: number | null
}

/** `DesignWarning` in sutra/core. */
export interface DesignWarning {
  code?: 'too_few_units' | 'too_deep' | 'budget_per_unit' | 'not_feasible' | 'underfunded' | 'scaled' | string
  text: string
  fixes: DesignFix[]
}

/** The plan's least doesn't fit the budget: approving it means going on anyway. */
export const notFeasible = (raw: unknown) => readWarnings(raw).some((w) => w.code === 'not_feasible')

/** The proposal's warnings; older or odd data (a plain string) still shows. */
export function readWarnings(raw: unknown): DesignWarning[] {
  if (!Array.isArray(raw)) return []
  return raw
    .map((w): DesignWarning | null => {
      if (typeof w === 'string') return { text: w, fixes: [] }
      if (!w || typeof w !== 'object') return null
      const o = w as { code?: string; text?: string; fixes?: unknown }
      const fixes = Array.isArray(o.fixes) ? (o.fixes as DesignFix[]).filter((f) => f && typeof f === 'object' && f.label) : []
      return { code: o.code, text: String(o.text ?? ''), fixes }
    })
    .filter((w): w is DesignWarning => !!w && !!w.text)
}
