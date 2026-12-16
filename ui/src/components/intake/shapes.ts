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

/** The user's edited structure, sent with an approval (8). */
export interface StructureEdit {
  split: boolean
  units: { title: string; goal: string }[]
}

/** A quick fix offered beside a warning (11). Fields beyond `label` are read loosely. */
export interface DesignFix {
  label: string
  kind?: 'budget' | 'units' | 'auto' | string
  /** `units`: the number of units to use. */
  units?: number
  /** `budget`: the budget to raise to. */
  budget?: BudgetBundle
}

export interface DesignWarning {
  message: string
  fixes: DesignFix[]
}

/** Warnings on a design proposal, in whatever shape the engine sends (a string or an object). */
export function readWarnings(raw: unknown): DesignWarning[] {
  if (!Array.isArray(raw)) return []
  return raw
    .map((w): DesignWarning | null => {
      if (typeof w === 'string') return { message: w, fixes: [] }
      if (!w || typeof w !== 'object') return null
      const o = w as Record<string, unknown>
      const message = String(o.message ?? o.text ?? o.detail ?? '')
      const fixes = Array.isArray(o.fixes ?? o.quick_fixes) ? ((o.fixes ?? o.quick_fixes) as unknown[]) : []
      return {
        message,
        fixes: fixes
          .map((f) => (typeof f === 'string' ? { label: f } : f && typeof f === 'object' ? ({ ...(f as object) } as DesignFix) : null))
          .filter((f): f is DesignFix => !!f && !!f.label),
      }
    })
    .filter((w): w is DesignWarning => !!w && !!w.message)
}
