import type { IdentityStatement, Tascoi } from '@/contracts/types'
import type { SutraState, UnitModel } from '@/model/state'
import { firstSentence, hasMore } from '@/lib/short'
import { cn } from '@/lib/utils'
import { Disclosure } from '@/components/ui/disclosure'

const TASCOI_ROWS: [keyof Tascoi, string][] = [
  ['transformation', 'Transformation'],
  ['actors', 'Actors'],
  ['suppliers', 'Suppliers'],
  ['customers', 'Customers'],
  ['owners', 'Owners'],
  ['interveners', 'Interveners'],
]

/**
 * A unit's identity, short first (decision 12): one sentence, with the full statement and TASCOI in a
 * dropdown. The root has the project's identity statement; a child unit has the scope its parent wrote.
 */
export function IdentityCard({ state, unit, className }: { state: SutraState; unit?: UnitModel | null; className?: string }) {
  const isRoot = !unit || unit.id === state.project.rootUnitId
  const identity: IdentityStatement | null = isRoot ? state.intake.identity : null
  const text = identity?.statement ?? unit?.policy.scope ?? ''
  if (!text.trim()) return null
  const short = firstSentence(text, 200)
  const detail =
    identity || hasMore(text, short) ? (
      <div className="space-y-2">
        {hasMore(text, short) && <p className="whitespace-pre-wrap">{text}</p>}
        {identity && <TascoiTable tascoi={identity.tascoi} />}
      </div>
    ) : undefined
  return (
    <div className={cn('rounded-xl border p-3', className)} data-testid="identity-card">
      <div className="text-[11px] text-muted-foreground">Identity</div>
      <Disclosure className="mt-1" label="Identity in full" summaryClassName="text-[12.5px] leading-relaxed" summary={short}>
        {detail}
      </Disclosure>
    </div>
  )
}

export function TascoiTable({ tascoi }: { tascoi: Tascoi }) {
  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-[12px]">
      {TASCOI_ROWS.map(([key, label]) => {
        const v = tascoi[key]
        const value = Array.isArray(v) ? v.join(', ') : v
        return (
          <div key={key} className="contents">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="min-w-0">{value || <span className="text-faint">none</span>}</dd>
          </div>
        )
      })}
    </dl>
  )
}
