import { useState } from 'react'
import { Check, ChevronRight, CircleHelp, ShieldAlert, UserCheck, X } from 'lucide-react'
import type { AuditResult, Contract, CriterionResult } from '@/contracts/types'
import type { ContractReviewModel, SutraState, UnitModel } from '@/model/state'
import { REVIEW_DECISION_LABEL, REVIEW_TRIGGER_LABEL, parseAuditSummary } from '@/model/labels'
import { bundle, clock } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Chip, Mono } from '@/components/common/bits'
import { Disclosure } from '@/components/ui/disclosure'
import { auditLine, criterionStatus, criterionTitle, firstSentence, hasMore, onlyUnchecked } from '@/lib/short'

// ------------------------------------------------------------------ revised contracts

/** "Revised" next to the contract title, with how many times it changed. */
export function RevisedBadge({ unit }: { unit: UnitModel }) {
  const revisions = unit.contractVersions.length - 1
  if (revisions < 1) return null
  return (
    <span className="inline-flex h-5 items-center rounded-md bg-working/10 px-1.5 text-[11px] font-medium text-working" data-testid="contract-revised">
      Revised{revisions > 1 ? ` ×${revisions}` : ''}
    </span>
  )
}

/** A toggle that shows what the latest revision changed against the version before it. */
export function ContractChanges({ unit, ifaceName }: { unit: UnitModel; ifaceName: (id: string) => string }) {
  const [open, setOpen] = useState(false)
  const versions = unit.contractVersions
  if (versions.length < 2) return null
  const prev = versions[versions.length - 2]
  const cur = versions[versions.length - 1]
  return (
    <div className="rounded-lg border" data-testid="contract-diff">
      <button
        type="button"
        className="flex w-full items-center gap-1.5 px-3 py-2 text-left text-[12px] text-muted-foreground hover:text-foreground"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <ChevronRight className={cn('size-3.5 transition-transform', open && 'rotate-90')} />
        What changed in this revision
        <span className="ml-auto text-[11px] text-faint">{clock(cur.ts)}</span>
      </button>
      {open && <ContractDiff before={prev.contract} after={cur.contract} ifaceName={ifaceName} />}
    </div>
  )
}

type Row = { label: string; before?: string; after?: string }

export function contractDiff(before: Contract, after: Contract, ifaceName: (id: string) => string = (id) => id): Row[] {
  const rows: Row[] = []
  if (before.goal !== after.goal) rows.push({ label: 'Goal', before: before.goal, after: after.goal })
  const old = new Map(before.acceptance.map((a) => [a.id, a]))
  const now = new Map(after.acceptance.map((a) => [a.id, a]))
  const text = (a: { description: string; check?: string }) => (a.check ? `${a.description} (check: ${a.check})` : a.description)
  for (const a of after.acceptance) {
    const b = old.get(a.id)
    if (!b) rows.push({ label: `Criterion ${a.id}`, after: text(a) })
    else if (text(a) !== text(b)) rows.push({ label: `Criterion ${a.id}`, before: text(b), after: text(a) })
  }
  for (const b of before.acceptance) if (!now.has(b.id)) rows.push({ label: `Criterion ${b.id}`, before: text(b) })
  if (bundle(before.budget) !== bundle(after.budget)) rows.push({ label: 'Budget', before: bundle(before.budget), after: bundle(after.budget) })
  for (const [key, label] of [['provides', 'Provides'], ['consumes', 'Receives']] as const) {
    const b = new Set(before[key] ?? [])
    const a = new Set(after[key] ?? [])
    for (const id of a) if (!b.has(id)) rows.push({ label, after: ifaceName(id) })
    for (const id of b) if (!a.has(id)) rows.push({ label, before: ifaceName(id) })
  }
  if ((before.notes ?? '') !== (after.notes ?? '')) rows.push({ label: 'Notes', before: before.notes || undefined, after: after.notes || undefined })
  return rows
}

function ContractDiff({ before, after, ifaceName }: { before: Contract; after: Contract; ifaceName: (id: string) => string }) {
  const rows = contractDiff(before, after, ifaceName)
  if (rows.length === 0) return <p className="border-t px-3 py-2 text-[12px] text-muted-foreground">Signed again with no changes.</p>
  return (
    <ul className="divide-y border-t">
      {rows.map((r, i) => (
        <li key={i} className="space-y-0.5 px-3 py-2 text-[12px]">
          <div className="text-[11px] text-muted-foreground">
            {r.label}
            {r.before === undefined ? ' · added' : r.after === undefined ? ' · removed' : ''}
          </div>
          {r.before !== undefined && <div className="text-failed/80 line-through decoration-failed/40">{r.before}</div>}
          {r.after !== undefined && <div className="text-final">{r.after}</div>}
        </li>
      ))}
    </ul>
  )
}

// ------------------------------------------------------------------ reviews by the parent's S3

/** The open review of a criterion, if any (to mark that criterion in the contract). */
export function openReviewOf(unit: UnitModel, criterionId: string): ContractReviewModel | undefined {
  return unit.contractReviews.find((r) => !r.outcome && r.criterionId === criterionId)
}

export function ContractReviews({ unit, state }: { unit: UnitModel; state: SutraState }) {
  if (unit.contractReviews.length === 0) return null
  // Quote the criterion as it read when the review was asked for (a revision may have changed it since).
  const criterion = (r: ContractReviewModel) => {
    if (!r.criterionId) return undefined
    const then = [...unit.contractVersions].reverse().find((v) => v.seq < r.seq)?.contract ?? unit.contract
    return then?.acceptance.find((a) => a.id === r.criterionId)?.description
  }
  return (
    <ol className="space-y-2" data-testid="contract-reviews">
      {[...unit.contractReviews].reverse().map((r) => {
        const parent = state.units[r.parentId]?.title ?? r.parentId
        const tone = !r.outcome ? 'pending' : r.outcome.decision
        return (
          <li
            key={r.seq}
            data-testid="contract-review"
            className={cn(
              'space-y-1.5 rounded-lg border-l-2 bg-subtle/50 px-3 py-2 text-[12px]',
              tone === 'pending' ? 'border-l-blocked' : tone === 'escalate' ? 'border-l-failed' : 'border-l-working',
            )}
          >
            <div className="flex items-center gap-1.5">
              <span className="font-medium">
                {parent} reviewing {r.criterionId ? <>criterion <Mono>{r.criterionId}</Mono></> : 'the contract'}
              </span>
              <span className="ml-auto shrink-0 text-[11px] text-faint">{clock(r.ts)}</span>
            </div>
            {criterion(r) && <div className="text-[11.5px] text-muted-foreground">“{criterion(r)}”</div>}
            <p>
              <Chip className="mr-1.5 h-[18px] align-[1px] text-[10.5px]">{REVIEW_TRIGGER_LABEL[r.trigger]}</Chip>
              {r.reason}
            </p>
            {r.outcome ? (
              <p className={cn(r.outcome.decision === 'escalate' ? 'text-failed' : 'text-foreground')}>
                <span className="font-medium">{REVIEW_DECISION_LABEL[r.outcome.decision]}</span>
                {r.outcome.notes ? `: ${r.outcome.notes}` : ''}
              </p>
            ) : (
              <p className="sutra-shimmer text-[11.5px] text-blocked">Waiting for {parent}'s S3 to decide</p>
            )}
          </li>
        )
      })}
    </ol>
  )
}

// ------------------------------------------------------------------ audit summaries

/** An audit summary with Sutra's own code checks called out, apart from what S3* said. */
export function AuditBody({ summary, repeated }: { summary: string; repeated?: boolean }) {
  const a = parseAuditSummary(summary, repeated)
  return (
    <div className="mt-1 space-y-1.5">
      {a.unchanged && <Chip>Resubmitted unchanged: the last audit stands</Chip>}
      {a.codeChecks && (
        <div className="rounded-lg border border-failed/25 bg-failed/6 px-2.5 py-2 text-[12px]" data-testid="code-checks-failed">
          <div className="flex items-center gap-1.5 font-medium text-failed">
            <ShieldAlert className="size-3.5" /> Sutra's code checks failed
          </div>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-foreground/85">
            {a.codeChecks.map((c, i) => (
              <li key={i}>{c}</li>
            ))}
          </ul>
        </div>
      )}
      {a.text && (
        <p className="text-[12.5px] leading-relaxed">
          {a.codeChecks && <span className="text-muted-foreground">The Auditor: </span>}
          {a.text}
        </p>
      )}
    </div>
  )
}

const RESULT_ICON = {
  passed: { Icon: Check, tone: 'text-final' },
  failed: { Icon: X, tone: 'text-failed' },
  unverified: { Icon: CircleHelp, tone: 'text-blocked' },
  accepted: { Icon: UserCheck, tone: 'text-muted-foreground' },
}

export function ResultIcon({ result }: { result: CriterionResult }) {
  const { Icon, tone } = RESULT_ICON[criterionStatus(result)]
  return <Icon className={cn('mt-0.5 size-3.5 shrink-0', tone)} strokeWidth={2.5} aria-hidden />
}

/** How a criterion was checked, or that it wasn't. Nothing for old logs and for a plain failure. */
export function HowChecked({ result: r, units }: { result: CriterionResult; units?: SutraState['units'] }) {
  const status = criterionStatus(r)
  if (status === 'unverified') return <div className="text-[11.5px] font-medium text-blocked">Couldn't be checked</div>
  if (status === 'accepted') return <div className="text-[11.5px] font-medium">Accepted by you, not checked</div>
  if (r.rests_on?.length) return <div className="text-[11.5px] text-final">Rests on the check of {r.rests_on.map((id) => units?.[id]?.title ?? 'the unit that made it').join(', ')}</div>
  if (status === 'failed' || !r.how) return null
  return <div className="text-[11.5px] text-final">{r.how === 'ran' ? 'Checked by running it' : 'Checked by reading only, not run'}</div>
}

/**
 * An audit result, short first (decision 12): "✓ 6/6" or "✗ failed: <criterion title>", opening to
 * each criterion's verdict and evidence, then the auditor's summary.
 */
export function AuditResultView({ result, repeated, contract, units, className }: { units?: SutraState['units']; result: AuditResult; repeated?: boolean; contract: Contract | null; className?: string }) {
  const criteria = contract?.acceptance ?? []
  const line = auditLine(result, criteria)
  const title = (id: string) => {
    const c = criteria.find((x) => x.id === id)
    return c ? criterionTitle(c) : id
  }
  return (
    <Disclosure
      className={cn('mt-1', className)}
      testId="audit-result"
      label="Audit details"
      summaryClassName={cn('font-medium', result.passed ? 'text-final' : onlyUnchecked(result) ? 'text-blocked' : 'text-failed')}
      summary={line}
    >
      <ul className="space-y-1.5">
        {result.results.map((r) => (
          <li key={r.criterion_id} className="flex gap-1.5">
            <ResultIcon result={r} />
            <span className="min-w-0">
              <span className="font-medium">{title(r.criterion_id)}</span>
              <HowChecked result={r} units={units} />
              {r.evidence && <span className="block text-muted-foreground">{r.evidence}</span>}
            </span>
          </li>
        ))}
      </ul>
      {result.plan_fault && <p className="mt-1.5"><span className="font-medium">The fault is in the plan:</span> {result.plan_fault}</p>}
      {(result.summary || repeated) && <AuditBody summary={result.summary} repeated={repeated} />}
      {!!result.could_be_better?.length && (
        <div data-testid="could-be-better">
          <p className="mt-1.5 text-muted-foreground">Could be better</p>
          <ul className="ml-4 list-disc">
            {result.could_be_better.map((i) => (
              <li key={i}>{i}</li>
            ))}
          </ul>
        </div>
      )}
    </Disclosure>
  )
}

/** A rework instruction, short first: its first sentence, the full instruction inside. */
export function ReworkText({ reason, prefix, className }: { reason: string; prefix?: React.ReactNode; className?: string }) {
  const short = firstSentence(reason)
  const line = (
    <>
      {prefix}
      {short}
    </>
  )
  return (
    <Disclosure className={className} testId="rework" label="Full rework instruction" summary={line}>
      {hasMore(reason, short) ? <p className="whitespace-pre-wrap">{reason}</p> : undefined}
    </Disclosure>
  )
}
