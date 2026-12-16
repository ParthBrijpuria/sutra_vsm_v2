import { useState } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { AlertTriangle, Check, GitPullRequestArrow, KeyRound, Layers, ShieldAlert, X } from 'lucide-react'
import type { ApprovalDecisionRequest, ApprovalScope } from '@/contracts/types'
import type { ApprovalModel, SutraState } from '@/model/state'
import { APPROVAL_KIND_LABEL, TRIGGER_LABEL } from '@/model/labels'
import { getStore, useProjectEntry } from '@/store/store'
import { clock } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { Empty, Section } from '@/components/common/bits'

export function pendingApprovals(s: SutraState): ApprovalModel[] {
  return s.approvalOrder.map((id) => s.approvals[id]).filter((a) => a.status === 'pending')
}

const DENY_WORDS = /^(deny|stop|reject|no|cancel)\b/i

/** For a signal or escalation option: does choosing it mean "yes"? */
export function optionApproves(option: string) {
  return !DENY_WORDS.test(option.trim())
}

export function ApprovalsPanel({ state, projectId }: { state: SutraState; projectId: string }) {
  const pending = pendingApprovals(state)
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
        {pending.length === 0 && <Empty className="py-6">Nothing needs your approval.</Empty>}
      </Section>
      {resolved.length > 0 && (
        <Section title="Decided">
          <ul className="divide-y rounded-xl border">
            {resolved.map((a) => (
              <li key={a.id} className="flex items-center gap-2.5 px-3 py-2.5 text-[12.5px]">
                {a.status === 'approved' ? <Check className="size-3.5 shrink-0 text-final" /> : <X className="size-3.5 shrink-0 text-failed" />}
                <span className="min-w-0 flex-1 truncate">{a.title}</span>
                <span className="shrink-0 text-[11px] text-muted-foreground">{resolutionLabel(a)}</span>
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

export function ApprovalCard({ approval: a, state, projectId, disabled }: { approval: ApprovalModel; state: SutraState; projectId: string; disabled?: boolean }) {
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const unit = a.unitId ? state.units[a.unitId] : null
  const signal = a.signalId ? state.signals.find((s) => s.id === a.signalId) : null
  const cr = a.changeRequestId ? state.changeRequests[a.changeRequestId] : null
  const Icon = KIND_ICON[a.kind]
  const isSignal = a.kind === 'signal'

  const decide = async (req: ApprovalDecisionRequest) => {
    setBusy(true)
    try {
      await getStore().source.decideApproval(projectId, a.id, { ...req, note: note || req.note })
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
          <h4 className="mt-0.5 text-[13.5px] leading-snug font-medium">{a.title}</h4>
        </div>
      </header>

      <div className="space-y-2.5 px-3.5 pt-2 pb-3.5">
        {signal && <p className="text-[12.5px] text-failed">{signal.detail}</p>}
        {a.detail && <p className="text-[12.5px] leading-relaxed text-muted-foreground">{a.detail}</p>}
        {a.kind === 'permission' && (a.toolName || a.toolInput) && (
          <pre className="scrollbar-thin overflow-x-auto rounded-lg bg-subtle px-2.5 py-2 font-mono text-[11.5px] leading-relaxed">
            <span className="text-muted-foreground">{a.toolName}</span>
            {a.toolInput ? ` ${formatToolInput(a.toolInput)}` : ''}
          </pre>
        )}
        {cr && (
          <blockquote className="rounded-lg border-l-2 border-delivered bg-subtle/60 px-3 py-2 text-[12.5px]">{cr.text}</blockquote>
        )}
        {(a.kind === 'escalation' || a.kind === 'change_request') && (
          <Textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="Add a note (optional)" className="min-h-0 resize-none text-[12.5px]" rows={1} />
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
                variant={i === 0 ? (isSignal ? 'default' : 'default') : optionApproves(o) ? 'outline' : 'ghost'}
                className={cn(!optionApproves(o) && 'text-failed')}
                disabled={busy || disabled}
                onClick={() => decide({ approved: optionApproves(o), choice: o })}
              >
                {o.charAt(0).toUpperCase() + o.slice(1)}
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
