import { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { ArrowUp, CornerDownRight, Pencil, Undo2 } from 'lucide-react'
import type { ChangeRequestModel, FollowUpModel, SutraState } from '@/model/state'
import { getStore, useProjectEntry } from '@/store/store'
import { navigate } from '@/hooks/use-route'
import { BUDGET_PRESETS, PRESET_LABEL, type PresetName } from '@/lib/presets'
import { bundle, clock } from '@/lib/format'
import { cn } from '@/lib/utils'
import { MoreText } from '@/components/ui/disclosure'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { AttachButton, AttachChips, AttachDropZone, useAttachments } from '@/components/attachments/attachments'
import { SentFiles, filesFor } from '@/components/attachments/sent-files'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'

/** Follow-ups in order: your messages, answers inline, change requests as cards (Q57, Q62). */
export function ChatThread({ state, projectId }: { state: SutraState; projectId: string }) {
  const end = useRef<HTMLDivElement>(null)
  const followUps = state.followUpOrder.map((id) => state.followUps[id])
  const last = followUps.at(-1)
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' })
  }, [followUps.length, last?.answer, last?.classification, last?.changeRequestId])

  return (
    <div className="space-y-5 px-4 py-4" data-testid="chat-thread">
      {state.intake.questions.length > 0 && <IntakeHistory state={state} projectId={projectId} />}
      {followUps.length === 0 ? (
        <div className="rounded-xl border border-dashed px-4 py-5 text-[12.5px] leading-relaxed text-muted-foreground">
          {state.project.status === 'intake'
            ? 'Answer the questions in the main view. Once you approve the organisation, you can ask questions or request changes here.'
            : 'Ask about the project or ask for a change. Questions are answered straight away; change requests wait as cards until the project is Ready, then run in order once you approve them.'}
        </div>
      ) : (
        <AnimatePresence initial={false}>
          {followUps.map((f) => (
            <motion.div key={f.id} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.2 }}>
              <FollowUpItem f={f} state={state} projectId={projectId} />
            </motion.div>
          ))}
        </AnimatePresence>
      )}
      <div ref={end} />
    </div>
  )
}

function IntakeHistory({ state, projectId }: { state: SutraState; projectId: string }) {
  return (
    <div className="space-y-3">
      <div className="text-center text-[11px] text-faint">Intake</div>
      {/* The goal's files need their message beside them, or they float without context. */}
      {filesFor(state, 'goal').length > 0 && (
        <div className="space-y-1.5">
          <Bubble from="you">{state.project.goal}</Bubble>
          <SentFiles projectId={projectId} files={filesFor(state, 'goal')} align="end" />
        </div>
      )}
      {state.intake.questions.map((q, i) => (
        <div key={i} className="space-y-2">
          <Bubble from="sutra">{q.question}</Bubble>
          {state.intake.answers?.[i] && <Bubble from="you">{state.intake.answers[i]}</Bubble>}
        </div>
      ))}
      {(state.intake.notes || filesFor(state, 'intake').length > 0) && (
        <div className="space-y-1.5">
          {state.intake.notes && <Bubble from="you">{state.intake.notes}</Bubble>}
          <SentFiles projectId={projectId} files={filesFor(state, 'intake')} align="end" />
        </div>
      )}
    </div>
  )
}

function Bubble({ from, children, meta }: { from: 'you' | 'sutra'; children: React.ReactNode; meta?: React.ReactNode }) {
  return (
    <div className={cn('flex flex-col gap-1', from === 'you' ? 'items-end' : 'items-start')}>
      <div
        className={cn(
          'max-w-[88%] rounded-2xl px-3.5 py-2 text-[13px] leading-relaxed whitespace-pre-wrap',
          from === 'you' ? 'rounded-br-md bg-foreground text-background' : 'rounded-bl-md bg-subtle',
        )}
      >
        {children}
      </div>
      {meta && <div className="px-1 text-[10.5px] text-faint">{meta}</div>}
    </div>
  )
}

function FollowUpItem({ f, state, projectId }: { f: FollowUpModel; state: SutraState; projectId: string }) {
  const cr = f.changeRequestId ? state.changeRequests[f.changeRequestId] : null
  const kind = f.classification?.kind
  const reclassify = () =>
    void getStore().source.reclassifyFollowUp(projectId, f.id, kind === 'question' ? 'change_request' : 'question')

  return (
    <div className="space-y-2">
      <Bubble from="you" meta={clock(f.ts)}>
        {f.text}
      </Bubble>
      <SentFiles projectId={projectId} files={filesFor(state, `follow-up:${f.id}`)} align="end" />
      {!f.classification ? (
        <div className="flex items-center gap-2 px-1 text-[12px] text-muted-foreground">
          <span className="sutra-shimmer">S5 is reading your message…</span>
        </div>
      ) : (
        <div className="flex items-center gap-1.5 px-1 text-[11px] text-muted-foreground">
          <CornerDownRight className="size-3" />
          {kind === 'question' ? 'Question' : 'Change request'}
          {f.overriddenByUser && ' (changed by you)'}
          {!f.answer && !(cr && cr.status !== 'queued') && (
            <button type="button" onClick={reclassify} className="ml-1 underline-offset-2 hover:text-foreground hover:underline">
              Treat as {kind === 'question' ? 'a change request' : 'a question'}
            </button>
          )}
        </div>
      )}
      {f.answer && (
        <Bubble from="sutra">
          <MoreText text={f.answer.text} lines={2} />
        </Bubble>
      )}
      {cr && <ChangeRequestCard cr={cr} state={state} projectId={projectId} />}
    </div>
  )
}

const CR_STATUS: Record<ChangeRequestModel['status'], { label: string; cls: string }> = {
  queued: { label: 'Queued', cls: 'bg-subtle text-muted-foreground' },
  approved: { label: 'Approved · waiting to start', cls: 'bg-working/10 text-working' },
  running: { label: 'Running', cls: 'bg-working/10 text-working' },
  completed: { label: 'Done', cls: 'bg-final/10 text-final' },
  denied: { label: 'Denied', cls: 'bg-failed/10 text-failed' },
  withdrawn: { label: 'Withdrawn', cls: 'bg-subtle text-faint' },
}

export function ChangeRequestCard({ cr, state, projectId }: { cr: ChangeRequestModel; state: SutraState; projectId: string }) {
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(cr.text)
  const approval = cr.approvalId ? state.approvals[cr.approvalId] : null
  const waitingApproval = approval?.status === 'pending'
  const st = waitingApproval ? { label: 'Needs your approval', cls: 'bg-blocked/12 text-blocked' } : CR_STATUS[cr.status]
  const editable = cr.status === 'queued' && !waitingApproval
  const position = state.changeRequestOrder.filter((id) => state.changeRequests[id].status === 'queued').indexOf(cr.id) + 1
  const title = (id: string | null | undefined) => (id ? (state.units[id]?.title ?? id) : '')

  const save = async () => {
    if (text.trim() && text !== cr.text) await getStore().source.editChangeRequest(projectId, cr.id, text.trim())
    setEditing(false)
  }

  return (
    <div className={cn('rounded-xl border bg-card p-3 shadow-xs', cr.status === 'withdrawn' && 'opacity-60')} data-testid={`cr-${cr.id}`}>
      <div className="flex items-center gap-2">
        <span className={cn('inline-flex h-5 items-center rounded-full px-2 text-[11px] font-medium', st.cls)}>
          {cr.status === 'queued' && !waitingApproval && position > 0 ? `Queued · #${position}` : st.label}
        </span>
        {cr.edited && <span className="text-[10.5px] text-faint">edited</span>}
        <div className="ml-auto flex items-center gap-0.5">
          {editable && !editing && (
            <>
              <Button variant="ghost" size="icon-xs" onClick={() => setEditing(true)} aria-label="Edit change request">
                <Pencil />
              </Button>
              <Button
                variant="ghost"
                size="icon-xs"
                onClick={() => void getStore().source.removeChangeRequest(projectId, cr.id)}
                aria-label="Withdraw change request"
                title="Withdraw"
              >
                <Undo2 />
              </Button>
            </>
          )}
        </div>
      </div>
      {editing ? (
        <div className="mt-2 space-y-2">
          <Textarea value={text} onChange={(e) => setText(e.target.value)} className="min-h-16 text-[13px]" autoFocus />
          <div className="flex justify-end gap-1.5">
            <Button size="xs" variant="ghost" onClick={() => (setText(cr.text), setEditing(false))}>
              Cancel
            </Button>
            <Button size="xs" onClick={() => void save()}>
              Save
            </Button>
          </div>
        </div>
      ) : (
        <p className={cn('mt-2 text-[13px] leading-relaxed', cr.status === 'withdrawn' && 'line-through')}>{cr.text}</p>
      )}
      {cr.topUp && <p className="mt-1.5 text-[11.5px] text-muted-foreground">Top-up: {bundle(cr.topUp)}</p>}
      {cr.routes.length > 0 && (
        <ul className="mt-2 space-y-1 border-t pt-2">
          {cr.routes.map((r) => (
            <li key={r.seq} className="flex gap-1.5 text-[11.5px] text-muted-foreground">
              <CornerDownRight className="mt-0.5 size-3 shrink-0" />
              <span>
                {title(r.route.at_unit_id)} →{' '}
                <span className="text-foreground/80">
                  {r.route.to_existing_child ? title(r.route.to_existing_child) : `new unit “${r.route.new_child?.title}”`}
                </span>
                {r.route.reason && <> · {r.route.reason}</>}
              </span>
            </li>
          ))}
        </ul>
      )}
      {waitingApproval && (
        <Button size="xs" variant="outline" className="mt-2" onClick={() => navigate({ name: 'project', projectId, unitId: null, view: 'approvals' })}>
          Review in Approvals
        </Button>
      )}
      {cr.startCommit && cr.endCommit && (
        <Button size="xs" variant="ghost" className="mt-1 -ml-2" onClick={() => navigate({ name: 'project', projectId, unitId: null, view: 'output' })}>
          View changes
        </Button>
      )}
    </div>
  )
}

/** The always-open chat box (Q62). */
export function Composer({ state, projectId }: { state: SutraState; projectId: string }) {
  const [text, setText] = useState('')
  const [preset, setPreset] = useState<PresetName>('small')
  const [sending, setSending] = useState(false)
  const att = useAttachments()
  const entry = useProjectEntry(projectId)
  const ref = useRef<HTMLTextAreaElement>(null)
  const intake = state.project.status === 'intake'
  // cancelled now: a reopened project (a change request, running or ready again) takes messages
  const closed = state.project.cancelled && state.project.status !== 'running' && state.project.status !== 'ready'
  const disabled = intake || closed

  useEffect(() => {
    const el = ref.current
    if (!el) return
    el.style.height = '0px'
    el.style.height = `${Math.min(160, el.scrollHeight)}px`
  }, [text])

  const send = async () => {
    const t = text.trim()
    if (!t || disabled || att.uploading) return
    setSending(true)
    try {
      await getStore().source.sendFollowUp(projectId, t, BUDGET_PRESETS[preset], att.ids.length ? att.ids : undefined)
      setText('')
      att.clear()
      if (entry && entry.cursor !== null) getStore().setCursor(projectId, null)
      navigate({ name: 'project', projectId, unitId: null, view: null })
    } finally {
      setSending(false)
    }
  }

  const placeholder = intake
    ? state.intake.questions.length > 0 && !state.intake.answers
      ? 'Answer the intake questions first'
      : 'Available once you approve the organisation'
    : closed
      ? 'This project was cancelled'
      : state.project.status === 'running'
        ? 'Ask a question, or queue a change…'
        : 'Ask a question, or request a change…'

  return (
    <div className="shrink-0 border-t bg-background p-3">
      <AttachDropZone
        att={att}
        disabled={disabled}
        className={cn(
          'rounded-xl border bg-card shadow-xs transition-[border-color,box-shadow] focus-within:border-foreground/30 focus-within:shadow-sm',
          disabled && 'opacity-60',
        )}
      >
        <textarea
          ref={ref}
          value={text}
          disabled={disabled}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              void send()
            }
          }}
          rows={1}
          placeholder={placeholder}
          aria-label="Message the project"
          className="block w-full resize-none bg-transparent px-3 pt-2.5 pb-1 text-[13px] leading-relaxed outline-none placeholder:text-faint"
        />
        <AttachChips att={att} className="px-2 pt-1 pb-1.5" />
        <div className="flex items-center gap-1 px-2 pb-2">
          <AttachButton att={att} disabled={disabled} className="size-6" />
          <DropdownMenu>
            <DropdownMenuTrigger
              disabled={disabled}
              className="flex h-6 items-center rounded-md px-1.5 text-[11px] text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
            >
              Top-up: {PRESET_LABEL[preset]}
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" side="top" className="w-64">
              <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
                Budget added if this turns out to be a change request
              </DropdownMenuLabel>
              <DropdownMenuRadioGroup value={preset} onValueChange={(v) => setPreset(v as PresetName)}>
                {(Object.keys(BUDGET_PRESETS) as PresetName[]).map((p) => (
                  <DropdownMenuRadioItem key={p} value={p}>
                    {PRESET_LABEL[p]} <span className="ml-auto text-[11px] text-muted-foreground">{bundle(BUDGET_PRESETS[p])}</span>
                  </DropdownMenuRadioItem>
                ))}
              </DropdownMenuRadioGroup>
            </DropdownMenuContent>
          </DropdownMenu>
          <Button size="icon-sm" className="ml-auto rounded-lg" disabled={disabled || sending || !text.trim() || att.uploading} onClick={() => void send()} aria-label="Send">
            <ArrowUp />
          </Button>
        </div>
      </AttachDropZone>
    </div>
  )
}
