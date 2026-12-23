import { useEffect, useState } from 'react'
import { motion, AnimatePresence } from 'motion/react'
import { Check } from 'lucide-react'
import type { SplitProposal } from '@/contracts/types'
import type { SutraEvent } from '@/model/events'
import { foldEvents } from '@/model/fold'
import { stallOf } from '@/model/stall'
import type { SutraState } from '@/model/state'
import { ROLE_LABEL } from '@/model/labels'
import { designReady, getStore, useProjectEntry } from '@/store/store'
import { cn } from '@/lib/utils'
import { CallFailure } from '@/components/common/bits'
import { Disclosure } from '@/components/ui/disclosure'
import { DecisionFooter, DesignSummary, useApprovalDraft } from './approval'
import { identitySummary } from './shapes'
import { AnsweredList, QuestionCards } from './question-cards'
import { SentFiles, filesFor } from '@/components/attachments/sent-files'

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
  const draft = useApprovalDraft(state)

  return (
    <div className="flex h-full flex-col" data-testid="intake">
    <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-[760px] space-y-6 px-6 pt-10 pb-10">
        <motion.div {...appear} className="space-y-1.5 text-center">
          <div className="text-[11.5px] font-medium text-muted-foreground">Intake</div>
          <h2 className="text-[22px] font-semibold tracking-[-0.02em]">Designing the organisation</h2>
          <p className="text-[13px] text-muted-foreground">Sutra makes the goal clear, then proposes how to organise the work. Nothing runs until you approve.</p>
        </motion.div>

        <IntakeSteps state={state} />

        <Bubble from="you">{project.goal}</Bubble>
        {filesFor(state, 'goal').length > 0 && <SentFiles projectId={projectId} files={filesFor(state, 'goal')} align="end" className="-mt-4" />}

        {unanswered ? (
          <QuestionCards questions={intake.questions} projectId={projectId} disabled={replaying} />
        ) : intake.answers && intake.questions.length > 0 ? (
          <AnsweredList questions={intake.questions} answers={intake.answers} notes={intake.notes} files={filesFor(state, 'intake')} projectId={projectId} />
        ) : null}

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

        {intake.identity && !ready && <IdentityBrief state={state} />}
        {ready && <DesignSummary state={state} draft={draft} disabled={replaying} />}
      </div>
    </div>
    {ready && <DecisionFooter state={state} projectId={projectId} draft={draft} disabled={replaying} />}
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
    step === 'goal' ? 'The Policy function is about to read your goal' : step === 'identity' ? 'The Policy function is writing down what this is for' : step === 'design' ? 'The Strategist and the Manager are working out how to organise it' : 'Working'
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

function Bubble({ from, children }: { from: 'you' | 'sutra'; children: React.ReactNode }) {
  return (
    <motion.div {...appear} className={cn('flex', from === 'you' ? 'justify-end' : 'justify-start')}>
      <div className={cn('max-w-[85%] rounded-2xl px-4 py-2.5 text-[13.5px] leading-relaxed whitespace-pre-wrap', from === 'you' ? 'rounded-br-md bg-foreground text-background' : 'rounded-bl-md bg-subtle')}>
        {children}
      </div>
    </motion.div>
  )
}

/** While S3 is still designing: the identity in one sentence, the rest on demand. */
function IdentityBrief({ state }: { state: SutraState }) {
  const id = state.intake.identity!
  return (
    <motion.section {...appear} className="space-y-1.5 rounded-2xl border bg-card p-5 shadow-xs" data-testid="identity-card">
      <div className="text-[11px] font-medium text-muted-foreground">What we'll build</div>
      <p className="text-[15px] leading-relaxed font-medium tracking-[-0.01em]">{identitySummary(id)}</p>
      <Disclosure summary={<span className="text-muted-foreground">The full identity</span>}>
        <p>{id.statement}</p>
      </Disclosure>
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
