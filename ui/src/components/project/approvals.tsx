import { useState } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { AlertTriangle, Check, GitPullRequestArrow, KeyRound, Layers, Minus, ShieldAlert, X } from 'lucide-react'
import type { AcceptanceCriterion, ApprovalDecisionRequest, ApprovalScope, BudgetBundle } from '@/contracts/types'
import type { ApprovalModel, SutraState } from '@/model/state'
import { APPROVAL_KIND_LABEL, TRIGGER_LABEL } from '@/model/labels'
import { getStore, useProjectEntry } from '@/store/store'
import { clock, money, plural } from '@/lib/format'
import { onePrefix } from '@/lib/short'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { BudgetRequest, requestBehind } from '@/components/common/budget-request'
import { Empty, Section } from '@/components/common/bits'
import { HeldCard } from './held'
import { AttachButton, AttachChips, AttachDropZone, useAttachments } from '@/components/attachments/attachments'
import { SentFiles, filesFor } from '@/components/attachments/sent-files'

/** Units on hold, waiting for the user's note or Stop (oldest hold first). */
export function heldUnits(s: SutraState) {
  return Object.values(s.units)
    .filter((u) => u.held)
    .sort((a, b) => a.held!.seq - b.held!.seq)
}

export function pendingApprovals(s: SutraState): ApprovalModel[] {
  return s.approvalOrder.map((id) => s.approvals[id]).filter((a) => a.status === 'pending')
}

const DENY_WORDS = /^(deny|stop|reject|no|cancel)\b/i

/** Taking work whose requirements nobody could check (sutra/vsm/drivers/hold.py): offered first, but never the main button. */
const ACCEPT_UNCHECKED = 'accept without a check'

/** For a signal or escalation option: does choosing it mean "yes"? */
export function optionApproves(option: string) {
  return !DENY_WORDS.test(option.trim())
}

export function ApprovalsPanel({ state, projectId }: { state: SutraState; projectId: string }) {
  const pending = pendingApprovals(state)
  const held = heldUnits(state)
  const resolved = state.approvalOrder
    .map((id) => state.approvals[id])
    .filter((a) => a.status !== 'pending')
    .reverse()
  const entry = useProjectEntry(projectId)
  const replaying = !!entry && entry.cursor !== null

  return (
    <div className="space-y-6 p-4">
      {replaying && (
        <p className="rounded-lg bg-working/8 px-3 py-2 text-[12px] text-working">
          You're viewing an earlier moment. Go back to live to act on approvals.
        </p>
      )}
      <Section title="Waiting for you">
        <AnimatePresence initial={false}>
          {held.map((u) => (
            <motion.div
              key={`held-${u.id}`}
              layout
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, height: 0, marginTop: 0 }}
              transition={{ duration: 0.2 }}
            >
              <HeldCard unit={u} projectId={projectId} showUnit />
            </motion.div>
          ))}
          {pending.map((a) => (
            <motion.div
              key={a.id}
              layout
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, height: 0, marginTop: 0 }}
              transition={{ duration: 0.2 }}
            >
              <ApprovalCard approval={a} state={state} projectId={projectId} disabled={replaying} />
            </motion.div>
          ))}
        </AnimatePresence>
        {pending.length === 0 && held.length === 0 && <Empty className="py-6">Nothing needs you right now.</Empty>}
      </Section>
      {resolved.length > 0 && (
        <Section title="Decided">
          <ul className="divide-y rounded-xl border">
            {resolved.map((a) => (
              <li key={a.id} className="space-y-1.5 px-3 py-2.5 text-[12.5px]">
                <div className="flex items-center gap-2.5">
                  {a.resolution?.choice === 'closed' ? <Minus className="size-3.5 shrink-0 text-muted-foreground" /> : a.status === 'approved' ? <Check className="size-3.5 shrink-0 text-final" /> : <X className="size-3.5 shrink-0 text-failed" />}
                  <span className="min-w-0 flex-1 truncate">{a.title}</span>
                  <span className="shrink-0 text-[11px] text-muted-foreground">{resolutionLabel(a)}</span>
                </div>
                {a.resolution?.note && <p className="pl-6 text-[12px] text-muted-foreground">“{a.resolution.note}”</p>}
                <SentFiles projectId={projectId} files={filesFor(state, `approval:${a.id}`)} className="pl-6" />
              </li>
            ))}
          </ul>
        </Section>
      )}
    </div>
  )
}

function resolutionLabel(a: ApprovalModel) {
  const r = a.resolution
  if (!r) return ''
  if (r.scope) return r.scope === 'once' ? 'Allowed once' : r.scope === 'unit' ? 'For this unit' : 'For this run'
  if (r.choice) return r.choice.charAt(0).toUpperCase() + r.choice.slice(1)
  return a.status === 'approved' ? 'Approved' : 'Denied'
}

const KIND_ICON = {
  permission: KeyRound,
  escalation: Layers,
  signal: ShieldAlert,
  change_request: GitPullRequestArrow,
  design: Layers,
}

// ------------------------------------------------------------------ criteria amendments (VSM: ap-amend-<unit>-<seq>)

type Criterion = Pick<AcceptanceCriterion, 'id' | 'description' | 'check'>

export interface CriteriaAmendment {
  criterionId: string
  /** The criterion as the contract had it when the amendment was proposed. */
  before: Criterion | null
  /** The proposed criterion; null means it would be waived. */
  after: Criterion | null
  /** A joint check the amendment adds to the unit's own criteria, if any. */
  joint: Criterion | null
  reason: string
  /** The card's lead text: the detail without the Now/Proposed/Why lines, which the diff shows. */
  lead: string
}

const isCriterion = (v: unknown): v is Criterion => !!v && typeof v === 'object' && typeof (v as Criterion).description === 'string'

/** A root S3's proposed criterion amendment, read from the escalation's tool_input ({amendment: CriterionReview}). */
export function criteriaAmendment(a: ApprovalModel, state: SutraState): CriteriaAmendment | null {
  const am = a.toolInput?.amendment as Record<string, unknown> | undefined
  if (a.kind !== 'escalation' || !am || am.decision !== 'revise' || typeof am.criterion_id !== 'string') return null
  const id = am.criterion_id
  const unit = a.unitId ? state.units[a.unitId] : null
  const contract = [...(unit?.contractVersions ?? [])].reverse().find((v) => v.seq < a.requestedSeq)?.contract ?? unit?.contract
  let before: Criterion | null = contract?.acceptance.find((c) => c.id === id) ?? null
  if (!before) {
    // Not in the folded contract (shouldn't happen): fall back to the detail's "Now: [id] text" line.
    const m = a.detail.match(/^Now: \[([^\]]+)\] (.*)$/m)
    if (m) before = { id: m[1], description: m[2] }
  }
  const after = isCriterion(am.revised_criterion) ? { ...am.revised_criterion, id: am.revised_criterion.id || id } : null
  const joint = isCriterion(am.parent_criterion) ? am.parent_criterion : null
  const lead = a.detail.split(/\n\s*\n/)[0]?.trim() ?? ''
  return { criterionId: id, before, after, joint, reason: typeof am.reason === 'string' ? am.reason : '', lead }
}

function CriterionText({ c }: { c: Criterion }) {
  return (
    <>
      {c.description}
      {c.check ? <code className="ml-1.5 rounded bg-subtle px-1 py-px font-mono text-[11px] no-underline">{c.check}</code> : null}
    </>
  )
}

function AmendmentDiff({ amendment: m }: { amendment: CriteriaAmendment }) {
  return (
    <div className="overflow-hidden rounded-lg border text-[12.5px]" data-testid="amendment-diff">
      <div className="grid grid-cols-[3.25rem_1fr] gap-x-2 gap-y-1.5 px-3 py-2.5">
        <span className="pt-px text-[11px] text-muted-foreground">Now</span>
        <span className="text-failed/80 line-through decoration-failed/40" data-testid="amendment-before">
          <span className="mr-1 font-mono text-[11px]">{m.criterionId}</span>
          {m.before ? <CriterionText c={m.before} /> : <span className="italic">(not found in the contract)</span>}
        </span>
        <span className="pt-px text-[11px] text-muted-foreground">Proposed</span>
        {m.after ? (
          <span className="text-final" data-testid="amendment-after">
            <span className="mr-1 font-mono text-[11px]">{m.after.id}</span>
            <CriterionText c={m.after} />
          </span>
        ) : (
          <span className="font-medium text-blocked" data-testid="amendment-after">Waive this criterion</span>
        )}
        {m.joint && (
          <>
            <span className="pt-px text-[11px] text-muted-foreground">Adds</span>
            <span className="text-final">
              <span className="mr-1 font-mono text-[11px]">{m.joint.id}</span>
              <CriterionText c={m.joint} />
            </span>
          </>
        )}
      </div>
      {m.reason && (
        <p className="border-t bg-subtle/50 px-3 py-2 text-[12px]">
          <span className="text-muted-foreground">Why: </span>
          {m.reason}
        </p>
      )}
    </div>
  )
}

/** The card's grey detail, minus what the card already shows: the signal's own detail, or the change request's text (quoted below). Anything extra is kept. */
function cardDetail(detail: string | null | undefined, signalDetail?: string, requestText?: string): string {
  const d = (detail ?? '').trim()
  if (!d || d === signalDetail?.trim()) return ''
  const t = requestText?.trim()
  if (!t) return d
  if (d === t) return ''
  if (d.includes(t)) return d.replace(t, '').replace(/\s*["“”'‘’]\s*["“”'‘’]\s*/g, ' ').replace(/^[\s:·—–-]+|[\s:·—–-]+$/g, '').trim()
  return d
}

/** The "- " lines of a text stand out from the explanation around them. */
function Listed({ text }: { text: string }) {
  return text.split('\n').map((l, i) => (
    <span key={i} className={cn(l.startsWith('- ') && 'text-foreground')}>
      {`${l}\n`}
    </span>
  ))
}

export function ApprovalCard({ approval: a, state, projectId, disabled }: { approval: ApprovalModel; state: SutraState; projectId: string; disabled?: boolean }) {
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const att = useAttachments()
  const unit = a.unitId ? state.units[a.unitId] : null
  const signal = a.signalId ? state.signals.find((s) => s.id === a.signalId) : null
  const cr = a.changeRequestId ? state.changeRequests[a.changeRequestId] : null
  const Icon = KIND_ICON[a.kind]
  const isSignal = a.kind === 'signal'
  const amendment = criteriaAmendment(a, state)
  const request = requestBehind(a, state)
  const topUp = a.toolInput?.top_up as BudgetBundle | undefined
  const partly = request && topUp && (topUp.cost_usd < request.event.amount.cost_usd - 0.005 || topUp.turns < request.event.amount.turns)
  const detail = cardDetail(a.detail, signal?.detail, cr?.text)

  const decide = async (req: ApprovalDecisionRequest) => {
    if (att.uploading) return
    setBusy(true)
    try {
      await getStore().source.decideApproval(projectId, a.id, { ...req, note: note || req.note, ...(att.ids.length ? { attachments: att.ids } : {}) })
      att.clear()
    } finally {
      setBusy(false)
    }
  }
  const allow = (scope: ApprovalScope) => decide({ approved: true, scope })

  return (
    <article
      className={cn(
        'overflow-hidden rounded-xl border bg-card shadow-xs',
        isSignal && 'border-failed/40',
      )}
      data-testid={`approval-${a.id}`}
    >
      <header className="flex items-start gap-2.5 px-3.5 pt-3">
        <span className={cn('mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-md', isSignal ? 'bg-failed/12 text-failed' : 'bg-blocked/12 text-blocked')}>
          <Icon className="size-3.5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="text-[11px] text-muted-foreground">
            {isSignal && signal ? `Algedonic signal · ${TRIGGER_LABEL[signal.trigger]}` : APPROVAL_KIND_LABEL[a.kind]}
            {unit && <> · {unit.title}</>} · {clock(a.requestedTs)}
          </div>
          <h4 className="mt-0.5 text-[13.5px] leading-snug font-medium">{request && unit ? `${unit.title} needs more budget than Sutra has left to give` : a.title}</h4>
        </div>
      </header>

      <div className="space-y-2.5 px-3.5 pt-2 pb-3.5">
        {signal && !request && <p className="text-[12.5px] leading-relaxed break-words whitespace-pre-line text-failed">{onePrefix(signal.detail)}</p>}
        {amendment ? (
          <>
            {amendment.lead && <p className="text-[12.5px] leading-relaxed text-muted-foreground">{amendment.lead}</p>}
            <AmendmentDiff amendment={amendment} />
            <p className="text-[11.5px] text-muted-foreground">Accepting re-signs the contract and audits the same work once more. Rejecting keeps the criterion, and the unit reworks with your note.</p>
          </>
        ) : (
          detail && !request && <p className="text-[12.5px] leading-relaxed break-words whitespace-pre-line text-muted-foreground">{a.options.includes(ACCEPT_UNCHECKED) ? <Listed text={detail} /> : onePrefix(detail)}</p>
        )}
        {request && <BudgetRequest request={request} status={partly ? 'The units above it can give the rest.' : undefined} />}
        {a.kind === 'permission' && (a.toolName || a.toolInput) && (
          <pre className="scrollbar-thin overflow-x-auto rounded-lg bg-subtle px-2.5 py-2 font-mono text-[11.5px] leading-relaxed">
            <span className="text-muted-foreground">{a.toolName}</span>
            {a.toolInput ? ` ${formatToolInput(a.toolInput)}` : ''}
          </pre>
        )}
        {cr && (
          <blockquote className="space-y-2 rounded-lg border-l-2 border-delivered bg-subtle/60 px-3 py-2 text-[12.5px]">
            <p className="break-words whitespace-pre-line">{cr.text}</p>
            <SentFiles projectId={projectId} files={filesFor(state, `follow-up:${cr.followUpId}`)} />
          </blockquote>
        )}
        {(a.kind === 'escalation' || a.kind === 'change_request' || a.kind === 'signal') && (
          <AttachDropZone att={att} disabled={disabled} className="rounded-md border bg-transparent focus-within:border-foreground/30" >
            <Textarea
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Add a note (optional)"
              className="min-h-0 resize-none border-0 bg-transparent text-[12.5px] shadow-none focus-visible:ring-0 dark:bg-transparent"
              rows={1}
              aria-label="Note"
            />
            <AttachChips att={att} className="px-2 pb-1.5" />
            <div className="flex items-center px-1 pb-1">
              <AttachButton att={att} disabled={disabled} className="size-6" />
              {att.files.length === 0 && <span className="text-[11px] text-faint">Attach a screenshot or file</span>}
            </div>
          </AttachDropZone>
        )}

        <div className="flex flex-wrap gap-1.5 pt-0.5">
          {a.kind === 'permission' ? (
            <>
              <Button size="sm" disabled={busy || disabled} onClick={() => allow('once')}>
                Allow once
              </Button>
              <Button size="sm" variant="outline" disabled={busy || disabled} onClick={() => allow('unit')}>
                For this unit
              </Button>
              <Button size="sm" variant="outline" disabled={busy || disabled} onClick={() => allow('run')}>
                For this run
              </Button>
              <Button size="sm" variant="ghost" className="text-failed" disabled={busy || disabled} onClick={() => decide({ approved: false })}>
                Deny
              </Button>
            </>
          ) : a.kind === 'design' ? (
            <p className="text-[12px] text-muted-foreground">Review the identity and first structure in the main view.</p>
          ) : a.options.length > 0 ? (
            a.options.map((o, i) => (
              <Button
                key={o}
                size="sm"
                variant={i === 0 && o !== ACCEPT_UNCHECKED ? 'default' : optionApproves(o) ? 'outline' : 'ghost'}
                className={cn(!optionApproves(o) && 'text-failed')}
                disabled={busy || disabled}
                onClick={() => decide({ approved: optionApproves(o), choice: o })}
              >
                {o === 'add budget' && topUp ? `Add ${[topUp.cost_usd > 0 && money(topUp.cost_usd), topUp.turns > 0 && plural(topUp.turns, 'turn')].filter(Boolean).join(' · ')}` : o.charAt(0).toUpperCase() + o.slice(1)}
              </Button>
            ))
          ) : (
            <>
              <Button size="sm" disabled={busy || disabled} onClick={() => decide({ approved: true })}>
                Approve
              </Button>
              <Button size="sm" variant="ghost" className="text-failed" disabled={busy || disabled} onClick={() => decide({ approved: false })}>
                Deny
              </Button>
            </>
          )}
        </div>
      </div>
    </article>
  )
}

function formatToolInput(input: Record<string, unknown>) {
  if (typeof input.command === 'string' && Object.keys(input).length === 1) return input.command
  return JSON.stringify(input, null, 2)
}

/** A slim alert shown above the graph when an algedonic signal is open. */
export function SignalIcon() {
  return <AlertTriangle className="size-3.5" />
}
