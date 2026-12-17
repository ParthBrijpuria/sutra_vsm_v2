import { useState } from 'react'
import { motion } from 'motion/react'
import { Check, ChevronDown, Info } from 'lucide-react'
import type { IntakeQuestion } from '@/contracts/types'
import { getStore } from '@/store/store'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { questionView, type QuestionView } from './shapes'
import type { SentFile } from '@/model/state'
import { AttachButton, AttachChips, AttachDropZone, useAttachments } from '@/components/attachments/attachments'
import { SentFiles } from '@/components/attachments/sent-files'

const appear = { initial: { opacity: 0, y: 10 }, animate: { opacity: 1, y: 0 }, transition: { duration: 0.3, ease: [0.2, 0.8, 0.2, 1] as const } }

const OTHER = '\u0000other'

/** One answer per card: an option, "Other…" with text, or free text when the question has no options. */
type Answer = { pick: string; other: string }

function initial(q: QuestionView): Answer {
  // Sutra's default is pre-selected when it is one of the options.
  return { pick: q.options.includes(q.default) ? q.default : q.options.length ? '' : OTHER, other: '' }
}

/** What gets sent: the option, the typed text, or "" for "use the default". */
function value(a: Answer): string {
  return a.pick === OTHER ? a.other.trim() : a.pick
}

/** Intake questions as cards (docs/intake-redesign.md 2, 3). */
export function QuestionCards({ questions, projectId, disabled }: { questions: IntakeQuestion[]; projectId: string; disabled?: boolean }) {
  const views = questions.map(questionView)
  const [answers, setAnswers] = useState<Answer[]>(() => views.map(initial))
  const [notesOpen, setNotesOpen] = useState(false)
  const [notes, setNotes] = useState('')
  const [sending, setSending] = useState(false)
  const att = useAttachments()

  // A question is answered by an option, by "Other…" text, or (with a default) left to the default.
  const missing = views.some((q, i) => !value(answers[i]) && !q.default)
  const send = async (list: string[]) => {
    setSending(true)
    try {
      await getStore().source.answerIntake(projectId, list, notes.trim() || undefined, att.ids.length ? att.ids : undefined)
      att.clear()
    } finally {
      setSending(false)
    }
  }
  const set = (i: number, a: Partial<Answer>) => setAnswers((xs) => xs.map((x, j) => (j === i ? { ...x, ...a } : x)))

  return (
    <motion.section {...appear} className="space-y-3" data-testid="intake-answers">
      <div className="flex items-baseline justify-between px-1">
        <span className="text-[11.5px] font-medium text-muted-foreground">
          {views.length === 1 ? 'One question before we start' : `${views.length} questions before we start`}
        </span>
        <span className="text-[11px] text-faint">Defaults are marked</span>
      </div>
      {views.map((q, i) => (
        <QuestionCard key={i} n={i + 1} q={q} a={answers[i]} onChange={(a) => set(i, a)} disabled={disabled} />
      ))}

      <AttachDropZone att={att} disabled={disabled} className="rounded-2xl border bg-card shadow-xs">
        <button
          type="button"
          className="flex w-full items-center gap-2 px-4 py-2.5 text-left text-[12.5px] text-muted-foreground hover:text-foreground"
          aria-expanded={notesOpen}
          onClick={() => setNotesOpen((o) => !o)}
        >
          <ChevronDown className={cn('size-3.5 transition-transform', !notesOpen && '-rotate-90')} aria-hidden />
          Anything else? <span className="text-faint">Optional · notes and files</span>
          {!notesOpen && att.files.length > 0 && <span className="ml-auto text-[11.5px]">{att.files.length} attached</span>}
        </button>
        {notesOpen && (
          <div className="px-3 pb-3">
            <Textarea
              value={notes}
              autoFocus
              disabled={disabled}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Anything Sutra should know: constraints, taste, how to split the work…"
              className="min-h-16 text-[13px]"
              aria-label="Anything else?"
            />
            <AttachChips att={att} className="pt-2" />
            <div className="flex items-center gap-1 pt-1.5">
              <AttachButton att={att} disabled={disabled} className="-ml-1" />
              <span className="text-[11px] text-faint">Attach files, or drop or paste them here</span>
            </div>
          </div>
        )}
      </AttachDropZone>

      <div className="flex items-center justify-end gap-2">
        <Button variant="ghost" size="sm" disabled={disabled || sending || att.uploading} onClick={() => void send(views.map(() => ''))} data-testid="intake-skip">
          Skip, use defaults
        </Button>
        <Button size="sm" disabled={disabled || sending || missing || att.uploading} onClick={() => void send(answers.map(value))} data-testid="intake-send">
          <Check /> Send answers
        </Button>
      </div>
    </motion.section>
  )
}

function QuestionCard({ n, q, a, onChange, disabled }: { n: number; q: QuestionView; a: Answer; onChange: (a: Partial<Answer>) => void; disabled?: boolean }) {
  const [why, setWhy] = useState(false)
  const chip = (on: boolean) =>
    cn(
      'inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[12.5px] transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring/50 disabled:opacity-50',
      on ? 'border-foreground bg-foreground text-background' : 'bg-card hover:border-foreground/30 hover:bg-accent',
    )
  return (
    <div className="space-y-3 rounded-2xl border bg-card p-4 shadow-xs" data-testid="intake-question">
      <div className="flex items-start gap-2.5">
        <span className="tabular mt-px flex size-5 shrink-0 items-center justify-center rounded-full bg-subtle text-[11px] font-medium text-muted-foreground">{n}</span>
        <p className="min-w-0 flex-1 text-[14px] leading-snug font-medium tracking-[-0.01em]">{q.question}</p>
        {q.why && (
          <button
            type="button"
            className={cn('mt-px shrink-0 rounded-full text-faint outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50', why && 'text-foreground')}
            aria-label="Why we ask"
            aria-expanded={why}
            onClick={() => setWhy((w) => !w)}
          >
            <Info className="size-4" />
          </button>
        )}
      </div>
      {why && <p className="-mt-1 pl-7.5 text-[12px] leading-relaxed text-muted-foreground">{q.why}</p>}

      {q.options.length > 0 ? (
        <div className="flex flex-wrap gap-1.5 pl-7.5" role="radiogroup" aria-label={q.question}>
          {q.options.map((o) => (
            <button key={o} type="button" role="radio" aria-checked={a.pick === o} disabled={disabled} className={chip(a.pick === o)} onClick={() => onChange({ pick: o })}>
              {o}
              {o === q.default && <span className={cn('text-[10.5px]', a.pick === o ? 'text-background/70' : 'text-faint')}>default</span>}
            </button>
          ))}
          <button type="button" role="radio" aria-checked={a.pick === OTHER} disabled={disabled} className={chip(a.pick === OTHER)} onClick={() => onChange({ pick: OTHER })}>
            Other…
          </button>
        </div>
      ) : null}
      {a.pick === OTHER && (
        <div className="pl-7.5">
          <Input
            value={a.other}
            autoFocus={q.options.length > 0}
            disabled={disabled}
            onChange={(e) => onChange({ other: e.target.value })}
            placeholder={q.default ? `Leave empty to use: ${q.default}` : 'Your answer'}
            className="h-8 text-[13px]"
            aria-label={`${q.question} (your answer)`}
          />
        </div>
      )}
      {q.options.length === 0 && q.default && <p className="pl-7.5 text-[11.5px] text-faint">Sutra assumes: {q.default}</p>}
    </div>
  )
}

/** The answered state: a tidy question → answer list (2). */
export function AnsweredList({ questions, answers, notes, files, projectId }: { questions: IntakeQuestion[]; answers: string[]; notes: string; files?: SentFile[]; projectId?: string }) {
  const views = questions.map(questionView)
  return (
    <motion.section {...appear} className="rounded-2xl border bg-card shadow-xs" data-testid="intake-answered">
      <div className="px-4 pt-3 pb-1 text-[11px] font-medium text-muted-foreground">Your answers</div>
      <dl className="divide-y">
        {views.map((q, i) => {
          const a = (answers[i] ?? '').trim()
          return (
            <div key={i} className="grid gap-0.5 px-4 py-2.5 sm:grid-cols-[1fr_minmax(0,1fr)] sm:gap-4">
              <dt className="text-[12.5px] text-muted-foreground">{q.question}</dt>
              <dd className="text-[13px] font-medium">
                {a || (q.default ? q.default : 'No preference')}
                {!a && <span className="ml-1.5 text-[11px] font-normal text-faint">default</span>}
              </dd>
            </div>
          )
        })}
        {notes && (
          <div className="grid gap-0.5 px-4 py-2.5 sm:grid-cols-[1fr_minmax(0,1fr)] sm:gap-4">
            <dt className="text-[12.5px] text-muted-foreground">Anything else</dt>
            <dd className="text-[13px] whitespace-pre-wrap">{notes}</dd>
          </div>
        )}
        {files && files.length > 0 && projectId && (
          <div className="grid gap-1 px-4 py-2.5 sm:grid-cols-[1fr_minmax(0,1fr)] sm:gap-4">
            <dt className="text-[12.5px] text-muted-foreground">Files</dt>
            <dd>
              <SentFiles projectId={projectId} files={files} />
            </dd>
          </div>
        )}
      </dl>
    </motion.section>
  )
}
