import type { AcceptanceCriterion, AuditResult } from '@/contracts/types'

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

/** "✓ 6/6", or "✗ failed: <first failed criterion's title>" (+ how many more). */
export function auditLine(result: Pick<AuditResult, 'passed' | 'results' | 'summary'>, criteria: readonly (AcceptanceCriterion & { title?: string | null })[] = []): string {
  const results = result.results ?? []
  const passed = results.filter((r) => r.passed).length
  if (result.passed) return results.length ? `✓ ${passed}/${results.length}` : '✓ passed'
  const failed = results.filter((r) => !r.passed)
  if (!failed.length) return `✗ failed: ${firstSentence(result.summary, 90) || 'see the details'}`
  const c = criteria.find((x) => x.id === failed[0].criterion_id)
  const title = c ? criterionTitle(c) : failed[0].criterion_id
  return `✗ failed: ${title}${failed.length > 1 ? ` (+${failed.length - 1} more)` : ''}`
}

/** Older signals repeat the tool name ("Bash: Bash: …"); show it once. */
export function onePrefix(text: string): string {
  return text.replace(/\b([A-Z][\w-]*): \1: /g, '$1: ')
}
