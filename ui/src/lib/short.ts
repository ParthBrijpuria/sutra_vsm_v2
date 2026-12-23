import type { AcceptanceCriterion, AuditResult, CriterionResult } from '@/contracts/types'

/**
 * "Short first, detail on demand" (docs/intake-redesign.md, decision 12): the one line a person reads
 * first. The detail goes in a <Disclosure>.
 */

/** The first sentence (or line) of `text`, cut to `max` characters. */
export function firstSentence(text: string | null | undefined, max = 140): string {
  const t = (text ?? '').trim()
  if (!t) return ''
  const line = t.split(/\n/)[0].trim()
  const m = /^(.+?[.!?])(?=\s|$)/.exec(line)
  const s = (m ? m[1] : line).trim()
  return s.length <= max ? s : s.slice(0, max - 1).trimEnd() + '…'
}

/** Whether the short form leaves something out. */
export function hasMore(text: string | null | undefined, short: string): boolean {
  return (text ?? '').trim().replace(/\s+/g, ' ') !== short.replace(/…$/, '').trim().replace(/\s+/g, ' ')
}

/** A criterion's short title: its own `title` when the contract has one, else its first sentence. */
export function criterionTitle(c: Pick<AcceptanceCriterion, 'description'> & { title?: string | null }, max = 80): string {
  return c.title?.trim() || firstSentence(c.description, max)
}

/** What came of one criterion: `CriterionResult.status` in sutra/core/documents.py. Old logs have no `how`. */
export function criterionStatus(r: CriterionResult): 'passed' | 'failed' | 'unverified' | 'accepted' {
  if (r.how === 'not_possible') return r.accepted ? 'accepted' : 'unverified'
  return r.passed ? 'passed' : 'failed'
}

/** Nothing failed, but something couldn't be checked: `unverified` in sutra/vsm/drivers/audit.py. */
export function onlyUnchecked(result: Pick<AuditResult, 'passed' | 'results' | 'summary'>): boolean {
  const all = (result.results ?? []).map(criterionStatus)
  return !result.passed && all.includes('unverified') && !all.includes('failed') && !result.summary.includes("Sutra's code checks failed")
}

/** "6/6", or "5/6, 1 accepted unchecked". */
export function auditCount(results: readonly CriterionResult[]): string {
  const accepted = results.filter((r) => criterionStatus(r) === 'accepted').length
  return `${results.filter((r) => r.passed).length}/${results.length}${accepted ? `, ${accepted} accepted unchecked` : ''}`
}

/** "✓ 6/6", "✗ failed: <first failed criterion's title>" (+ how many more), or "Couldn't be checked: <title>". */
export function auditLine(result: Pick<AuditResult, 'passed' | 'results' | 'summary'>, criteria: readonly (AcceptanceCriterion & { title?: string | null })[] = []): string {
  const results = result.results ?? []
  if (result.passed) return results.length ? `✓ ${auditCount(results)}` : '✓ passed'
  const unchecked = onlyUnchecked(result)
  const failed = results.filter((r) => criterionStatus(r) === (unchecked ? 'unverified' : 'failed'))
  if (!failed.length) return `✗ failed: ${firstSentence(result.summary, 90) || 'see the details'}`
  const c = criteria.find((x) => x.id === failed[0].criterion_id)
  const title = c ? criterionTitle(c) : failed[0].criterion_id
  return `${unchecked ? "Couldn't be checked" : '✗ failed'}: ${title}${failed.length > 1 ? ` (+${failed.length - 1} more)` : ''}`
}

/** Older signals repeat the tool name ("Bash: Bash: …"); show it once. */
export function onePrefix(text: string): string {
  return text.replace(/\b([A-Z][\w-]*): \1: /g, '$1: ')
}
