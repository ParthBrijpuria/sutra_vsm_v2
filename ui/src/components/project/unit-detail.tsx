import { useEffect, useState } from 'react'
import { Check, CircleDashed, Pause, Play, Square, X } from 'lucide-react'
import type { AuditResult, Role } from '@/contracts/types'
import type { SutraState, UnitModel } from '@/model/state'
import { ROLE_LABEL, STATE_LABEL } from '@/model/labels'
import { getStore, useProjectEntry } from '@/store/store'
import type { TranscriptLine } from '@/source/types'
import { clock, since } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { BudgetTable, CallFailure, Chip, Empty, Mono, Section } from '@/components/common/bits'
import { ConfirmDialog } from '@/components/common/confirm-dialog'
import { STATE_COLOR } from '@/components/graph/colors'
import { Timeline } from './timeline'
import { HeldCard } from './held'
import { IdentityCard } from './identity-card'
import { FileChip } from '@/components/common/file-chip'
import { AuditResultView, ContractChanges, ContractReviews, RevisedBadge, openReviewOf } from './contract-parts'

const TABS = ['Overview', 'Events', 'Outputs', 'Transcript'] as const
type Tab = (typeof TABS)[number]

export function UnitDetail({ state, projectId, unit, onClose }: { state: SutraState; projectId: string; unit: UnitModel; onClose: () => void }) {
  const [tab, setTab] = useState<Tab>('Overview')
  const [confirm, setConfirm] = useState(false)
  const entry = useProjectEntry(projectId)
  const replaying = !!entry && entry.cursor !== null
  const parent = unit.parentId ? state.units[unit.parentId] : null
  const control = (action: 'pause' | 'resume' | 'cancel') => void getStore().source.control(projectId, { action, unit_id: unit.id })
  const canControl = !replaying && !unit.cancelled && unit.state !== 'final' && !state.project.cancelled && state.project.status !== 'failed'
  const color = unit.failed ? 'var(--state-failed)' : STATE_COLOR[unit.state]

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="unit-detail">
      <header className="shrink-0 space-y-3 border-b px-4 pt-3.5 pb-0">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <div className="text-[11px] text-muted-foreground">
              {parent ? `${parent.title} → ` : 'Root unit · '}
              {unit.kind === 'viable' ? `viable system · ${unit.children.length} units` : 'leaf unit'}
            </div>
            <h2 className="mt-0.5 truncate text-[16px] font-semibold tracking-[-0.01em]">{unit.title}</h2>
          </div>
          <Button variant="ghost" size="icon-sm" onClick={onClose} aria-label="Close unit detail">
            <X />
          </Button>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex h-5 items-center gap-1.5 rounded-full px-2 text-[11.5px] font-medium" style={{ color, background: `color-mix(in oklch, ${color} 12%, transparent)` }}>
            <span className="size-1.5 rounded-full bg-current" />
            {unit.failed ? 'Failed' : unit.cancelled ? 'Cancelled' : unit.paused ? 'Paused' : STATE_LABEL[unit.state]}
          </span>
          <CheckRow unit={unit} />
          {canControl && (
            <div className="ml-auto flex gap-1">
              <Button size="xs" variant="outline" onClick={() => control(unit.paused ? 'resume' : 'pause')}>
                {unit.paused ? <Play /> : <Pause />}
                {unit.paused ? 'Resume' : 'Pause'}
              </Button>
              <Button size="xs" variant="ghost" className="text-failed" onClick={() => setConfirm(true)}>
                <Square /> Cancel
              </Button>
            </div>
          )}
        </div>
        <nav className="flex gap-4" role="tablist">
          {TABS.map((t) => (
            <button
              key={t}
              role="tab"
              aria-selected={tab === t}
              onClick={() => setTab(t)}
              className={cn('relative pb-2 text-[12.5px] transition-colors', tab === t ? 'font-medium text-foreground' : 'text-muted-foreground hover:text-foreground')}
            >
              {t}
              {tab === t && <span className="absolute inset-x-0 -bottom-px h-[1.5px] rounded-full bg-foreground" />}
            </button>
          ))}
        </nav>
      </header>
      <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto">
        {tab === 'Overview' && <Overview state={state} unit={unit} projectId={projectId} />}
        {tab === 'Events' && <Timeline state={state} projectId={projectId} unitSeqs={unit.eventSeqs} />}
        {tab === 'Outputs' && <Outputs unit={unit} state={state} projectId={projectId} />}
        {tab === 'Transcript' && <Transcript projectId={projectId} unit={unit} version={unit.callCount} />}
      </div>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title={`Cancel ${unit.title}?`}
        description="This unit and every unit below it stop. Its parent's S3 decides what happens to the work."
        confirmLabel="Cancel unit"
        destructive
        onConfirm={() => control('cancel')}
      />
    </div>
  )
}

function CheckRow({ unit }: { unit: UnitModel }) {
  const levels = (unit.parentId ? ['unit', 'parent', 'root'] : ['unit', 'root']) as ('unit' | 'parent' | 'root')[]
  return (
    <span className="flex items-center gap-2 text-[11px]">
      {levels.map((l) => {
        const v = unit.checks[l]
        return (
          <span key={l} className={cn('flex items-center gap-0.5', v === true ? 'text-foreground/80' : v === false ? 'text-failed' : 'text-faint')}>
            {v === true ? <Check className="size-3 text-final" strokeWidth={3} /> : v === false ? <X className="size-3" strokeWidth={3} /> : <CircleDashed className="size-3" />}
            {l}
          </span>
        )
      })}
    </span>
  )
}

const META: Role[] = ['s5', 's4', 's3', 's3*', 's2', 'leaf']

function Overview({ state, unit, projectId }: { state: SutraState; unit: UnitModel; projectId: string }) {
  const c = unit.contract
  const latestAudit = [...unit.audits].reverse().find((a) => a.result.unit_id === unit.id)
  const criterion = (id: string) => latestAudit?.result.results.find((r) => r.criterion_id === id)
  const iface = (id: string) => state.interfaces[id]?.spec.name ?? id
  const calls = Object.values(unit.activeCalls)
  const allowed = {
    cost_usd: unit.budget.allocated.cost_usd + unit.budget.drawnIn.cost_usd,
    turns: unit.budget.allocated.turns + unit.budget.drawnIn.turns,
    seconds: unit.budget.allocated.seconds + unit.budget.drawnIn.seconds,
  }
  const board = state.boards[unit.id] ?? []
  const conflicts = Object.values(state.conflicts).filter((x) => x.at === unit.id)
  const p = unit.policy

  return (
    <div className="space-y-6 p-4">
      <CallFailure unit={unit} projectId={projectId} />
      <HeldCard unit={unit} projectId={projectId} />
      <IdentityCard state={state} unit={unit} />
      {calls.length > 0 && (
        <Section title="Working now">
          {calls.map((call) => (
            <div key={call.callId} className="flex items-center gap-2 rounded-lg bg-working/8 px-3 py-2 text-[12.5px]">
              <span className="relative flex size-1.5">
                <span className="absolute inline-flex size-full animate-ping rounded-full bg-working opacity-60" />
                <span className="relative inline-flex size-1.5 rounded-full bg-working" />
              </span>
              <span className="font-medium">{ROLE_LABEL[call.role]}</span>
              <span className="sutra-shimmer truncate">{call.purpose}</span>
              <span className="ml-auto shrink-0 text-[11px] text-muted-foreground">{call.model}</span>
            </div>
          ))}
        </Section>
      )}

      <Section title={<span className="flex items-center gap-1.5">Contract <RevisedBadge unit={unit} /></span>}>
        {c ? (
          <div className="space-y-3">
            <p className="text-[13.5px] leading-relaxed">{c.goal}</p>
            <ul className="space-y-1.5">
              {c.acceptance.map((a) => {
                const r = criterion(a.id)
                return (
                  <li key={a.id} className="flex gap-2 text-[12.5px]">
                    {r ? (
                      r.passed ? <Check className="mt-0.5 size-3.5 shrink-0 text-final" strokeWidth={2.5} /> : <X className="mt-0.5 size-3.5 shrink-0 text-failed" strokeWidth={2.5} />
                    ) : (
                      <CircleDashed className="mt-0.5 size-3.5 shrink-0 text-faint" />
                    )}
                    <div className="min-w-0 space-y-0.5">
                      <div>
                        {a.description}
                        {openReviewOf(unit, a.id) && <span className="ml-1.5 rounded bg-blocked/12 px-1 py-px text-[10.5px] font-medium text-blocked">Under review</span>}
                      </div>
                      {a.check ? <Mono>{a.check}</Mono> : <span className="text-[11px] text-faint">Judged by S3*</span>}
                      {r?.evidence && <div className="text-[11.5px] text-muted-foreground">{r.evidence}</div>}
                    </div>
                  </li>
                )
              })}
            </ul>
            {(c.provides?.length || c.consumes?.length) ? (
              <div className="flex flex-wrap gap-1.5 text-[11.5px]">
                {c.provides?.map((id) => <Chip key={id}>Provides {iface(id)}</Chip>)}
                {c.consumes?.map((id) => <Chip key={id}>Receives {iface(id)}</Chip>)}
              </div>
            ) : null}
            <ContractChanges unit={unit} ifaceName={iface} />
            <ContractReviews unit={unit} state={state} />
          </div>
        ) : (
          <p className="text-[12.5px] text-muted-foreground">No contract signed yet.</p>
        )}
      </Section>

      <Section title="Budget bundle">
        <BudgetTable allowed={allowed} spent={unit.budget.treeSpent} reserve={unit.budget.reserve} />
        {unit.kind === 'viable' && (
          <p className="text-[11.5px] text-muted-foreground">Includes what its units spent. Carved out to units: {unit.budget.delegated.turns} turns.</p>
        )}
      </Section>

      <Section title="Meta-system">
        <ul className="divide-y rounded-xl border">
          {META.filter((r) => r !== 'leaf' || unit.kind === 'leaf').map((r) => {
            const active = calls.some((x) => x.role === r)
            const seq = unit.lastActive[r]
            return (
              <li key={r} className="flex items-center gap-2.5 px-3 py-2 text-[12.5px]">
                <span className={cn('size-1.5 rounded-full', active ? 'bg-working' : seq ? 'bg-foreground/40' : 'bg-foreground/12')} />
                <span className="flex-1">{ROLE_LABEL[r]}</span>
                <span className="text-[11px] text-muted-foreground">{active ? 'active' : seq ? `${state.lastSeq - seq} events ago` : 'idle'}</span>
              </li>
            )
          })}
        </ul>
      </Section>

      {(board.length > 0 || conflicts.length > 0) && (
        <Section title="S2 · decision board">
          <ul className="space-y-1.5">
            {board.map((b) => (
              <li key={b.decision.id} className={cn('text-[12.5px]', b.supersededSeq !== null && 'text-faint line-through')} title={b.supersededSeq !== null ? 'Superseded' : 'In force'}>
                {b.decision.text}
              </li>
            ))}
          </ul>
          {conflicts.map((x) => (
            <div key={x.conflict.id} className="rounded-lg border border-blocked/30 bg-blocked/6 px-3 py-2 text-[12px]">
              <div className="font-medium">Conflict: {x.conflict.description}</div>
              {x.resolution ? (
                <div className="mt-0.5 text-muted-foreground">
                  Resolved{x.resolution.escalatedToS3 ? ' by S3' : ' by S2'}: {x.resolution.text}
                </div>
              ) : (
                <div className="mt-0.5 text-blocked">Open{x.conflict.proposed_fix ? ` · proposed: ${x.conflict.proposed_fix}` : ''}</div>
              )}
            </div>
          ))}
        </Section>
      )}

      {unit.splits.length > 0 && (
        <Section title="Splits">
          {unit.splits.map((sp) => (
            <div key={sp.seq} className="space-y-2 rounded-xl border p-3">
              <div className="text-[12.5px]">
                <span className="font-medium">{sp.proposal.children.map((ch) => ch.title).join(', ')}</span>
                <span className="text-muted-foreground"> · {sp.proposal.driver}{sp.midWork ? ' · mid-work' : ''}</span>
              </div>
              <p className="text-[12px] text-muted-foreground">{sp.proposal.reason}</p>
              {sp.verdict && (
                <>
                  <div className="text-[12px]">
                    S3 verdict: <span className={cn('font-medium', sp.verdict.verdict === 'approve' ? 'text-final' : 'text-blocked')}>{sp.verdict.verdict}</span> · {sp.verdict.reason}
                  </div>
                  <div className="grid grid-cols-2 gap-x-4 gap-y-1">
                    {sp.verdict.scores.map((sc) => (
                      <div key={sc.factor} className="flex items-center gap-2 text-[11px]" title={sc.note}>
                        <span className="flex-1 truncate text-muted-foreground">{sc.factor.replace(/_/g, ' ')}</span>
                        <span className="flex gap-[2px]">
                          {[1, 2, 3, 4, 5].map((n) => (
                            <span key={n} className={cn('h-1.5 w-2 rounded-sm', n <= sc.score ? 'bg-foreground/60' : 'bg-subtle')} />
                          ))}
                        </span>
                      </div>
                    ))}
                  </div>
                </>
              )}
            </div>
          ))}
        </Section>
      )}

      <Section title="Policy">
        <div className="space-y-2 text-[12.5px]">
          {(p.rules?.length ?? 0) === 0 && (p.forbidden?.length ?? 0) === 0 && <p className="text-muted-foreground">Inherits its parent's policy with no extra rules.</p>}
          {p.rules?.map((r) => <p key={r}>{r}</p>)}
          {p.forbidden && p.forbidden.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {p.forbidden.map((f) => (
                <Chip key={f} className="bg-failed/8 text-failed">Never: {f}</Chip>
              ))}
            </div>
          )}
          <p className="text-[11.5px] text-muted-foreground">
            Connectors: {p.allowed_connectors?.length ? p.allowed_connectors.join(', ') : 'none'} · Outbound actions{' '}
            {p.outbound_requires_approval === false ? 'allowed' : 'need approval'}
          </p>
        </div>
      </Section>
    </div>
  )
}

function Outputs({ unit, state, projectId }: { unit: UnitModel; state: SutraState; projectId: string }) {
  const items = [
    ...unit.progress.map((x) => ({ seq: x.seq, ts: x.ts, kind: 'Progress', body: x.text, paths: [] as string[], tone: 'neutral' })),
    ...unit.submissions.map((x) => ({ seq: x.seq, ts: x.ts, kind: 'Submitted', body: x.summary, paths: x.paths, tone: 'info' })),
    ...unit.integrations.map((x) => ({ seq: x.seq, ts: '', kind: 'Integrated', body: x.summary, paths: [], tone: 'info' })),
    ...unit.audits.map((a) => ({
      seq: a.seq,
      ts: a.ts,
      kind: `${state.units[a.auditor]?.title ?? a.auditor} S3* · ${a.result.level} audit ${a.result.passed ? 'passed' : 'failed'}`,
      body: a.result.summary,
      paths: [],
      tone: a.result.passed ? 'good' : 'bad',
      audit: a.result,
    })),
  ].sort((a, b) => b.seq - a.seq)
  if (items.length === 0) return <Empty>No outputs yet.</Empty>
  return (
    <ol className="space-y-3 p-4">
      {items.map((it) => (
        <li key={`${it.kind}-${it.seq}`} className="rounded-xl border p-3">
          <div className={cn('text-[11px]', it.tone === 'bad' ? 'text-failed' : it.tone === 'good' ? 'text-final' : 'text-muted-foreground')}>
            {it.kind}
            {it.ts && <span className="text-faint"> · {clock(it.ts)}</span>}
          </div>
          {'audit' in it ? (
            <AuditResultView result={it.audit as AuditResult} contract={state.units[(it.audit as AuditResult).unit_id]?.contract ?? null} />
          ) : (
            <p className="mt-1 text-[12.5px] leading-relaxed">{it.body}</p>
          )}
          {it.paths.length > 0 && (
            <div className="mt-1.5 flex flex-wrap gap-1">
              {it.paths.map((p) => (
                <FileChip key={p} projectId={projectId} unitId={unit.id} path={p} />
              ))}
            </div>
          )}
        </li>
      ))}
    </ol>
  )
}

function Transcript({ projectId, unit, version }: { projectId: string; unit: UnitModel; version: number }) {
  const [lines, setLines] = useState<TranscriptLine[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    getStore()
      .source.transcript(projectId, unit.id)
      .then((l) => alive && setLines(l))
      .catch((e) => alive && setError(String(e)))
    return () => {
      alive = false
    }
  }, [projectId, unit.id, version])
  if (error) return <Empty>Couldn't load the transcript: {error}</Empty>
  if (!lines) return <Empty>Loading…</Empty>
  if (lines.length === 0) return <Empty>No CLI calls yet.</Empty>
  const start = lines[0]?.ts
  return (
    <div className="space-y-0.5 p-3 font-mono text-[11.5px] leading-relaxed">
      {lines.map((l, i) => (
        <div key={i} className={cn('flex gap-2 rounded px-1.5 py-0.5', l.kind === 'error' && 'bg-failed/8 text-failed', l.kind === 'start' && 'mt-2 text-foreground')}>
          <span className="w-9 shrink-0 text-faint">{l.role}</span>
          <span className={cn('min-w-0 flex-1 break-words whitespace-pre-wrap', l.kind === 'result' && 'text-muted-foreground')}>{l.text}</span>
          {l.ts && <span className="shrink-0 text-faint">+{since(start, l.ts) || '0s'}</span>}
        </div>
      ))}
    </div>
  )
}
