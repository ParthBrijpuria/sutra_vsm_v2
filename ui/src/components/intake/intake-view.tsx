import { useEffect, useMemo, useState } from 'react'
import { motion, AnimatePresence } from 'motion/react'
import { ArrowUp, Check, Pencil, X } from 'lucide-react'
import type { SplitProposal } from '@/contracts/types'
import type { SutraEvent } from '@/model/events'
import { foldEvents } from '@/model/fold'
import { stallOf } from '@/model/stall'
import type { SutraState } from '@/model/state'
import { ROLE_LABEL } from '@/model/labels'
import { designReady, getStore, useProjectEntry } from '@/store/store'
import { bundle } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { CallFailure, Chip, Mono } from '@/components/common/bits'
import { ConfirmDialog } from '@/components/common/confirm-dialog'
import { OrgGraph } from '@/components/graph/org-graph'

export function showIntake(s: SutraState) {
  return s.project.status === 'intake' && !s.intake.decision?.approved && !s.project.cancelled
}

const appear = { initial: { opacity: 0, y: 10 }, animate: { opacity: 1, y: 0 }, transition: { duration: 0.3, ease: [0.2, 0.8, 0.2, 1] as const } }

/** Intake (Q55): clarifying questions, the identity card, a preview of the first structure, then Approve / Edit / Cancel. */
export function IntakeView({ state, projectId }: { state: SutraState; projectId: string }) {
  const { intake, project } = state
  const root = project.rootUnitId ? state.units[project.rootUnitId] : null
  const call = root ? Object.values(root.activeCalls)[0] : undefined
  const entry = useProjectEntry(projectId)
  const replaying = !!entry && entry.cursor !== null
  const ready = designReady(state)
  const unanswered = intake.questions.length > 0 && !intake.answers
  const redesigning = intake.decision && !intake.decision.approved && !!intake.decision.editNotes && !ready

  return (
    <div className="scrollbar-thin h-full overflow-y-auto" data-testid="intake">
      <div className="mx-auto max-w-[680px] space-y-6 px-6 pt-10 pb-32">
        <motion.div {...appear} className="space-y-1.5 text-center">
          <div className="text-[11.5px] font-medium text-muted-foreground">Intake</div>
          <h2 className="text-[22px] font-semibold tracking-[-0.02em]">Designing the organisation</h2>
          <p className="text-[13px] text-muted-foreground">Root S5 clarifies the goal, forms an identity, and S3 proposes the first units. Nothing runs until you approve.</p>
        </motion.div>

        <IntakeSteps state={state} />

        <Bubble from="you">{project.goal}</Bubble>

        {intake.questions.length > 0 && (
          <motion.div {...appear} className="space-y-2">
            <Speaker role="S5 Identity" />
            <div className="space-y-3 rounded-2xl rounded-tl-md bg-subtle px-4 py-3">
              {intake.questions.map((q, i) => (
                <div key={i}>
                  <p className="text-[13.5px] leading-relaxed">{q.question}</p>
                  <p className="text-[11.5px] text-muted-foreground">{q.why}</p>
                </div>
              ))}
            </div>
          </motion.div>
        )}

        {unanswered ? (
          <AnswerForm questions={intake.questions.map((q) => q.question)} projectId={projectId} disabled={replaying} />
        ) : (
          intake.answers?.length ? <Bubble from="you">{intake.answers.join('\n\n')}</Bubble> : null
        )}

        <AnimatePresence>
          {call && !ready && (
            <motion.div key={call.callId} {...appear} exit={{ opacity: 0 }} className="flex items-center gap-2 text-[12.5px]">
              <span className="relative flex size-1.5">
                <span className="absolute inline-flex size-full animate-ping rounded-full bg-working opacity-60" />
                <span className="relative inline-flex size-1.5 rounded-full bg-working" />
              </span>
              <span className="font-medium">{ROLE_LABEL[call.role]}</span>
              <span className="sutra-shimmer">{call.purpose}…</span>
            </motion.div>
          )}
        </AnimatePresence>

        {!call && !ready && !unanswered && root && stallOf(root) && <CallFailure unit={root} projectId={projectId} />}
        {!call && !ready && !unanswered && !replaying && !(root && stallOf(root)) && <IdleNote state={state} projectId={projectId} />}

        {redesigning && (
          <p className="rounded-lg bg-subtle px-3 py-2 text-[12.5px] text-muted-foreground">
            Redesigning with your notes: <span className="text-foreground">{intake.decision!.editNotes}</span>
          </p>
        )}

        {intake.identity && <IdentityCard state={state} />}
        {ready && intake.analysis && <AnalysisCard state={state} />}
        {ready && <PreviewCard state={state} />}
        {ready && <DecisionBar projectId={projectId} disabled={replaying} />}
      </div>
    </div>
  )
}

type Step = 'goal' | 'questions' | 'identity' | 'design' | 'approve'
const STEPS: { key: Step; label: string }[] = [
  { key: 'goal', label: 'Reading the goal' },
  { key: 'questions', label: 'Questions' },
  { key: 'identity', label: 'Identity' },
  { key: 'design', label: 'First structure' },
  { key: 'approve', label: 'Your approval' },
]

/** Where intake is right now. Questions are optional (S5 may have none), so they can be skipped. */
export function intakeStep(s: SutraState): Step {
  const i = s.intake
  if (designReady(s)) return 'approve'
  if (i.identity) return 'design'
  if (i.questions.length > 0 && !i.answers) return 'questions'
  if (i.answers || i.questions.length > 0) return 'identity'
  return 'goal' // S5 is reading the goal and deciding what to ask
}

function IntakeSteps({ state }: { state: SutraState }) {
  const current = STEPS.findIndex((x) => x.key === intakeStep(state))
  return (
    <ol className="flex items-center justify-center gap-1.5 text-[11.5px]" aria-label="Intake progress" data-testid="intake-steps">
      {STEPS.map((x, i) => (
        <li key={x.key} className="flex items-center gap-1.5" aria-current={i === current ? 'step' : undefined}>
          {i > 0 && <span className={cn('h-px w-5 transition-colors', i <= current ? 'bg-foreground/40' : 'bg-border')} />}
          <span
            className={cn(
              'flex items-center gap-1.5 rounded-full px-2 py-0.5 transition-colors',
              i === current ? 'bg-foreground text-background' : i < current ? 'text-foreground' : 'text-faint',
            )}
          >
            {i < current && <Check className="size-3" />}
            {x.label}
          </span>
        </li>
      ))}
    </ol>
  )
}

/** Between calls: what happened last and how long ago, so intake never looks frozen. */
function IdleNote({ state, projectId }: { state: SutraState; projectId: string }) {
  const entry = useProjectEntry(projectId)
  const now = useNow(1000)
  const lastEvent = entry?.replayer.all.at(-1)
  if (!lastEvent || !entry?.receivedAt) return null
  const ago = Math.max(0, Math.round((now - entry.receivedAt) / 1000))
  const step = intakeStep(state)
  const next =
    step === 'goal' ? 'S5 is about to read your goal' : step === 'identity' ? 'S5 is forming an identity' : step === 'design' ? 'S4 and S3 are proposing the first structure' : 'Working'
  const offline = entry.connection !== 'open' && getStore().source.kind === 'live'
  return (
    <motion.div {...appear} className="flex items-center gap-2 text-[12.5px] text-muted-foreground" data-testid="intake-idle">
      <span className="relative flex size-1.5">
        <span className={cn('relative inline-flex size-1.5 rounded-full', offline ? 'bg-blocked' : 'bg-working/70')} />
      </span>
      <span className={cn(!offline && 'sutra-shimmer')}>{offline ? 'Reconnecting to Sutra…' : `${next}…`}</span>
      <span className="text-faint">
        · last update {ago < 2 ? 'just now' : `${ago}s ago`}
        {ago > 60 && !offline && ' · the CLI may be slow or rate limited; it keeps going on its own'}
      </span>
    </motion.div>
  )
}

function useNow(ms: number) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms)
    return () => clearInterval(t)
  }, [ms])
  return now
}

function Speaker({ role }: { role: string }) {
  return <div className="px-1 text-[11px] font-medium text-muted-foreground">{role}</div>
}

function Bubble({ from, children }: { from: 'you' | 'sutra'; children: React.ReactNode }) {
  return (
    <motion.div {...appear} className={cn('flex', from === 'you' ? 'justify-end' : 'justify-start')}>
      <div className={cn('max-w-[85%] rounded-2xl px-4 py-2.5 text-[13.5px] leading-relaxed whitespace-pre-wrap', from === 'you' ? 'rounded-br-md bg-foreground text-background' : 'rounded-bl-md bg-subtle')}>
        {children}
      </div>
    </motion.div>
  )
}

function AnswerForm({ questions, projectId, disabled }: { questions: string[]; projectId: string; disabled?: boolean }) {
  const [answers, setAnswers] = useState(questions.map(() => ''))
  const [sending, setSending] = useState(false)
  const ok = answers.every((a) => a.trim())
  const submit = async () => {
    if (!ok) return
    setSending(true)
    try {
      await getStore().source.answerIntake(projectId, answers.map((a) => a.trim()))
    } finally {
      setSending(false)
    }
  }
  return (
    <motion.div {...appear} className="space-y-2 rounded-2xl border bg-card p-3 shadow-xs" data-testid="intake-answers">
      {questions.map((q, i) => (
        <label key={i} className="block space-y-1">
          {questions.length > 1 && <span className="px-1 text-[11.5px] text-muted-foreground">{q}</span>}
          <Textarea
            value={answers[i]}
            autoFocus={i === 0}
            disabled={disabled}
            onChange={(e) => setAnswers(answers.map((a, j) => (j === i ? e.target.value : a)))}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) void submit()
            }}
            placeholder="Your answer"
            className="min-h-12 resize-none border-0 bg-transparent px-1 text-[13.5px] shadow-none focus-visible:ring-0 dark:bg-transparent"
            aria-label={q}
          />
        </label>
      ))}
      <div className="flex items-center justify-end gap-2">
        <span className="text-[11px] text-faint">Ctrl + Enter</span>
        <Button size="icon-sm" disabled={!ok || sending || disabled} onClick={() => void submit()} aria-label="Send answers">
          <ArrowUp />
        </Button>
      </div>
    </motion.div>
  )
}

const TASCOI_ROWS = [
  ['T', 'Transformation', 'transformation'],
  ['A', 'Actors', 'actors'],
  ['S', 'Suppliers', 'suppliers'],
  ['C', 'Customers', 'customers'],
  ['O', 'Owners', 'owners'],
  ['I', 'Interveners', 'interveners'],
] as const

function IdentityCard({ state }: { state: SutraState }) {
  const id = state.intake.identity!
  const contract = state.intake.contract
  return (
    <motion.section {...appear} className="overflow-hidden rounded-2xl border bg-card shadow-xs" data-testid="identity-card">
      <div className="space-y-2 p-5">
        <div className="text-[11px] font-medium text-muted-foreground">Identity statement</div>
        <p className="text-[15px] leading-relaxed font-medium tracking-[-0.01em]">{id.statement}</p>
      </div>
      <dl className="grid grid-cols-2 border-t sm:grid-cols-3">
        {TASCOI_ROWS.map(([letter, label, key]) => {
          const v = id.tascoi[key]
          return (
            <div key={key} className="space-y-1 border-r border-b p-3.5 last:border-r-0 [&:nth-child(3n)]:sm:border-r-0">
              <dt className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                <span className="flex size-4 items-center justify-center rounded bg-subtle font-mono text-[10px] font-semibold text-foreground">{letter}</span>
                {label}
              </dt>
              <dd className="text-[12.5px] leading-snug">{Array.isArray(v) ? v.join(', ') : v}</dd>
            </div>
          )
        })}
      </dl>
      {contract && (
        <div className="space-y-2 p-5">
          <div className="flex items-center justify-between">
            <div className="text-[11px] font-medium text-muted-foreground">Root contract</div>
            <span className="tabular text-[11px] text-muted-foreground">{bundle(contract.budget)}</span>
          </div>
          <p className="text-[13.5px]">{contract.goal}</p>
          <ul className="space-y-1">
            {contract.acceptance.map((a) => (
              <li key={a.id} className="flex gap-2 text-[12.5px]">
                <Check className="mt-0.5 size-3.5 shrink-0 text-faint" />
                <span>
                  {a.description} {a.check && <Mono className="ml-1">{a.check}</Mono>}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </motion.section>
  )
}

function AnalysisCard({ state }: { state: SutraState }) {
  const a = state.intake.analysis!
  return (
    <motion.section {...appear} className="space-y-3 rounded-2xl border bg-card p-5 shadow-xs">
      <div className="flex items-center justify-between">
        <div className="text-[11px] font-medium text-muted-foreground">S4 · activities and complexity</div>
        <div className="flex gap-1">
          {a.drivers.map((d) => (
            <Chip key={d}>{d}</Chip>
          ))}
        </div>
      </div>
      <ul className="grid gap-2 sm:grid-cols-2">
        {a.activities.map((x) => (
          <li key={x.name} className="rounded-lg bg-subtle/60 px-3 py-2">
            <div className="text-[12.5px] font-medium">{x.name}</div>
            <div className="text-[11.5px] text-muted-foreground">{x.description}</div>
          </li>
        ))}
      </ul>
      {a.notes && <p className="text-[12px] text-muted-foreground">{a.notes}</p>}
    </motion.section>
  )
}

/** Builds a throwaway state for the proposed structure, so the preview uses the real graph. */
export function previewState(projectId: string, structure: SplitProposal | null, rootTitle = 'Root'): SutraState {
  const ts = new Date(0).toISOString()
  let seq = 0
  const ev = (e: Record<string, unknown>) => ({ seq: ++seq, ts, project_id: projectId, ...e }) as unknown as SutraEvent
  const policy = { kind: 'child_identity' }
  const events: SutraEvent[] = [ev({ type: 'unit_created', unit_id: 'root', parent_id: null, depth: 0, title: rootTitle, path: '', policy })]
  const children = structure?.children ?? []
  const ids = children.map((c, i) => `p-${c.key || i}`)
  if (children.length) events.push(ev({ type: 'unit_kind_changed', unit_id: 'root', kind: 'viable' }))
  children.forEach((c, i) => {
    events.push(ev({ type: 'unit_created', unit_id: ids[i], parent_id: 'root', depth: 1, title: c.title, path: '', policy }))
    events.push(ev({ type: 'budget_allocated', unit_id: ids[i], from_unit_id: 'root', amount: c.budget, reserve: { cost_usd: 0, turns: 0, seconds: 0 } }))
    events.push(
      ev({
        type: 'contract_signed',
        unit_id: ids[i],
        contract: { id: `k-${ids[i]}`, unit_id: ids[i], goal: c.goal, acceptance: c.acceptance, budget: c.budget, provides: c.provides, consumes: c.consumes },
      }),
    )
  })
  // Interfaces: provider and consumers from what each proposed child provides and consumes.
  for (const spec of structure?.interfaces ?? []) {
    const provider = ids[children.findIndex((c) => c.provides?.includes(spec.id))]
    const consumers = ids.filter((_, i) => children[i].consumes?.includes(spec.id))
    if (provider && consumers.length) events.push(ev({ type: 'interface_registered', unit_id: 'root', interface: { ...spec, provider, consumers } }))
  }
  return foldEvents(events, projectId)
}

function PreviewCard({ state }: { state: SutraState }) {
  const structure = state.intake.structure
  const preview = useMemo(() => previewState(state.project.id, structure), [state.project.id, structure])
  return (
    <motion.section {...appear} className="overflow-hidden rounded-2xl border bg-card shadow-xs" data-testid="design-preview">
      <div className="flex items-baseline justify-between gap-3 px-5 pt-4">
        <div className="text-[11px] font-medium text-muted-foreground">First structure</div>
        <div className="text-[11.5px] text-muted-foreground">
          {structure ? `${structure.children.length} units · ${structure.driver}` : 'The root unit does the work itself'}
        </div>
      </div>
      {structure?.reason && <p className="px-5 pt-1 text-[12.5px]">{structure.reason}</p>}
      <div className="mt-3 h-[300px] border-t">
        <OrgGraph state={preview} events={[]} selectedId={null} onSelect={() => {}} />
      </div>
    </motion.section>
  )
}

function DecisionBar({ projectId, disabled }: { projectId: string; disabled?: boolean }) {
  const [mode, setMode] = useState<'idle' | 'edit'>('idle')
  const [notes, setNotes] = useState('')
  const [confirm, setConfirm] = useState(false)
  const src = getStore().source
  return (
    <motion.div {...appear} className="sticky bottom-[108px] z-10 space-y-3 rounded-2xl border bg-panel/95 p-3 shadow-[0_12px_40px_-16px_rgb(0_0_0/0.35)] backdrop-blur" data-testid="design-decision">
      {mode === 'edit' && (
        <Textarea
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          autoFocus
          placeholder="What should change? For example: keep it to one unit, or split research from writing."
          className="min-h-20 text-[13px]"
        />
      )}
      <div className="flex items-center gap-2">
        <span className="pl-1 text-[12.5px] text-muted-foreground">{mode === 'edit' ? 'S5 and S3 will redesign with your notes.' : 'Approve to start the organisation.'}</span>
        <div className="ml-auto flex gap-1.5">
          {mode === 'edit' ? (
            <>
              <Button variant="ghost" size="sm" onClick={() => setMode('idle')}>
                Back
              </Button>
              <Button size="sm" disabled={!notes.trim() || disabled} onClick={() => void src.decideDesign(projectId, false, notes.trim())}>
                Redesign
              </Button>
            </>
          ) : (
            <>
              <Button variant="ghost" size="sm" className="text-failed" disabled={disabled} onClick={() => setConfirm(true)}>
                <X /> Cancel
              </Button>
              <Button variant="outline" size="sm" disabled={disabled} onClick={() => setMode('edit')}>
                <Pencil /> Edit
              </Button>
              <Button size="sm" disabled={disabled} onClick={() => void src.decideDesign(projectId, true)}>
                <Check /> Approve
              </Button>
            </>
          )}
        </div>
      </div>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title="Cancel this project?"
        description="Nothing has run yet. The project is cancelled before any work starts."
        confirmLabel="Cancel project"
        destructive
        onConfirm={() => void src.decideDesign(projectId, false, '')}
      />
    </motion.div>
  )
}
