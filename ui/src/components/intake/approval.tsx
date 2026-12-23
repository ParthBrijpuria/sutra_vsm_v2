import { useEffect, useMemo, useState } from 'react'
import { motion } from 'motion/react'
import { AlertTriangle, Check, ChevronDown, Paperclip, Pencil, Plus, Recycle, Trash2, X } from 'lucide-react'
import type { AcceptanceCriterion, BudgetBundle, SplitProposal } from '@/contracts/types'
import type { SutraState } from '@/model/state'
import { getStore } from '@/store/store'
import { bundle } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { Disclosure } from '@/components/ui/disclosure'
import { ConfirmDialog } from '@/components/common/confirm-dialog'
import { VsmView } from '@/components/vsm/lazy'
import { AttachButton, AttachChips, AttachDropZone, useAttachments } from '@/components/attachments/attachments'
import { FitLine, whyOf } from '@/components/project/fit-line'
import { previewState } from './intake-view'
import { PlanBudget } from './plan-budget'
import { criterionTitle, identitySummary, notFeasible, readReuse, readWarnings, type DesignFix, type DesignWarning, type Reuse, type StructureEdit } from './shapes'

const appear = { initial: { opacity: 0, y: 10 }, animate: { opacity: 1, y: 0 }, transition: { duration: 0.3, ease: [0.2, 0.8, 0.2, 1] as const } }

// ------------------------------------------------------------------ the editable structure (8)

export interface ApprovalDraft {
  structure: StructureEdit
  /** Changed from what S3 proposed. */
  edited: boolean
  /** A quick fix raised the budget (11). */
  budget: BudgetBundle | null
}

function fromProposal(p: SplitProposal | null): StructureEdit {
  return p ? { split: true, units: p.children.map((c) => ({ title: c.title, goal: c.goal })) } : { split: false, units: [] }
}

/** The approval's draft: S3's proposal until the user edits it. A new proposal starts a new draft. */
export function useApprovalDraft(state: SutraState) {
  const proposal = state.intake.structure
  const key = state.intake.designSeq
  const [draft, setDraft] = useState<ApprovalDraft>(() => ({ structure: fromProposal(proposal), edited: false, budget: null }))
  useEffect(() => {
    setDraft({ structure: fromProposal(proposal), edited: false, budget: null })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  const edit = (f: (s: StructureEdit) => StructureEdit) => setDraft((d) => ({ ...d, structure: f(d.structure), edited: true }))
  const reset = () => setDraft({ structure: fromProposal(proposal), edited: false, budget: null })
  return { draft, setDraft, edit, reset }
}

type Draft = ReturnType<typeof useApprovalDraft>

function approveDesign(projectId: string, { structure, edited, budget }: ApprovalDraft, goOn: boolean) {
  void getStore().source.decideDesign(projectId, true, '', {
    structure: edited ? { split: structure.split, units: structure.units.map((u) => ({ title: u.title.trim(), goal: u.goal.trim() })) } : null,
    budget,
    ...(goOn ? { go_on: true } : {}),
  })
}

/** Problems the editor can see by itself, before the engine's feasibility check. */
function localWarnings(s: StructureEdit): DesignWarning[] {
  const out: DesignWarning[] = []
  if (s.split && s.units.length < 2) out.push({ text: 'A split needs at least 2 units.', fixes: [{ label: 'One worker', kind: 'itself' }, { label: 'Use 2 units', kind: 'use_units', units: 2 }] })
  if (s.split && s.units.some((u) => !u.title.trim())) out.push({ text: 'Every unit needs a name.', fixes: [] })
  return out
}

/**
 * Apply a quick fix (11). raise_budget: approving carries the budget. use_units: the editor gets N
 * units to review before approving. sutra_decides: a redesign not bound by the user's structure.
 */
function applyFix(d: Draft, f: DesignFix, projectId: string) {
  switch (f.kind) {
    case 'itself':
      return d.edit(() => ({ split: false, units: [] }))
    case 'raise_budget':
      if (f.budget) d.setDraft((x) => ({ ...x, budget: f.budget! }))
      return
    case 'use_units': {
      const n = f.units ?? 2
      return d.edit((s) => ({
        split: true,
        units: n <= s.units.length ? s.units.slice(0, n) : [...s.units, ...Array.from({ length: n - s.units.length }, (_, i) => ({ title: `Unit ${s.units.length + i + 1}`, goal: '' }))],
      }))
    }
    case 'sutra_decides':
      return void getStore().source.decideDesign(projectId, false, '', { sutra_decides: true })
  }
}

// ------------------------------------------------------------------ the one-screen summary (4)


export function DesignSummary({ state, draft, disabled }: { state: SutraState; draft: Draft; disabled?: boolean }) {
  const projectId = state.project.id
  const { intake } = state
  const contract = intake.contract
  const id = intake.identity
  const warnings = [...readWarnings(intake.warnings), ...localWarnings(draft.draft.structure)]
  const budget = draft.draft.budget ?? contract?.budget ?? null
  const criteria = contract?.acceptance ?? []
  const why = whyOf(state, state.project.rootUnitId ?? '')
  // With the plan's amounts at hand, the shortage and its fixes show there.
  const isShortage = (w: DesignWarning) => !!intake.plan && (w.code === 'not_feasible' || w.code === 'underfunded')
  const shown = warnings.filter((w) => !isShortage(w))

  return (
    <motion.section {...appear} className="overflow-hidden rounded-2xl border bg-card shadow-xs" data-testid="design-summary">
      <div className="space-y-1.5 p-5" data-testid="identity-card">
        <div className="text-[11px] font-medium text-muted-foreground">What we'll build</div>
        <p className="text-[15.5px] leading-relaxed font-medium tracking-[-0.01em]">{id ? identitySummary(id) : contract?.goal}</p>
      </div>

      <div className="border-t p-5">
        <div className="mb-3 flex items-center justify-between gap-3">
          <div className="text-[11px] font-medium text-muted-foreground">How it's organised</div>
          <ModeSwitch draft={draft} disabled={disabled} />
        </div>
        {why && <FitLine why={why} className="mb-3.5" />}
        <div className={cn('grid gap-4', shown.length > 0 && 'lg:grid-cols-[minmax(0,1fr)_240px]')}>
          <StructureEditor draft={draft} proposal={intake.structure} disabled={disabled} />
          {shown.length > 0 && <Warnings warnings={shown} draft={draft} projectId={projectId} disabled={disabled} />}
        </div>
        {draft.draft.edited && (
          <div className="mt-3 flex items-center gap-2 text-[12px] text-muted-foreground">
            <Pencil className="size-3" /> Your structure. Approving uses it as you've set it.
            <button type="button" className="ml-auto underline-offset-2 hover:text-foreground hover:underline" onClick={draft.reset} disabled={disabled}>
              Undo changes
            </button>
          </div>
        )}
      </div>

      <PlanBudget
        state={state}
        fixes={warnings.filter(isShortage).flatMap((w) => w.fixes)}
        changed={draft.draft.edited || !!draft.draft.budget}
        disabled={disabled}
        onFix={(f) => applyFix(draft, f, projectId)}
      />

      <ReuseSection reuse={readReuse(intake.analysis)} />

      {budget && (
        <div className="flex items-center gap-3 border-t px-5 py-3">
          <div className="text-[11px] font-medium text-muted-foreground">Budget</div>
          <span className="tabular text-[13px]">{bundle(budget)}</span>
          {draft.draft.budget && (
            <>
              <span className="rounded-full bg-subtle px-2 py-px text-[11px] text-muted-foreground">raised</span>
              <button type="button" className="ml-auto text-[12px] text-muted-foreground hover:text-foreground" onClick={() => draft.setDraft((d) => ({ ...d, budget: null }))}>
                Keep the original
              </button>
            </>
          )}
        </div>
      )}

      {criteria.length > 0 && (
        <div className="border-t p-5">
          <div className="mb-2 text-[11px] font-medium text-muted-foreground">Done when</div>
          <Criteria criteria={criteria} />
        </div>
      )}

      <FullContract state={state} />
    </motion.section>
  )
}

/** What the design takes from earlier projects (sutra/library), and why. */
function ReuseSection({ reuse }: { reuse: Reuse[] }) {
  if (!reuse.length) return null
  return (
    <div className="border-t p-5" data-testid="design-reuse">
      <div className="mb-2 flex items-center justify-between gap-3">
        <div className="text-[11px] font-medium text-muted-foreground">Reuses from your library</div>
        <a href="#/library" className="text-[12px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">
          Open library
        </a>
      </div>
      <ul className="space-y-2">
        {reuse.map((r) => (
          <li key={r.item_id} className="flex gap-2 text-[13px]">
            <Recycle className="mt-[3px] size-3.5 shrink-0 text-muted-foreground" aria-hidden />
            <div className="min-w-0">
              <span className="font-medium">{r.title}</span>{' '}
              <span className="text-muted-foreground">
                · {r.use === 'use' ? 'used as it is' : 'adapted'} · from {r.from_project}
              </span>
              <p className="text-[12.5px] text-muted-foreground">{r.why}</p>
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}

function ModeSwitch({ draft, disabled }: { draft: Draft; disabled?: boolean }) {
  const split = draft.draft.structure.split
  const seg = (on: boolean) => cn('rounded-md px-2.5 py-1 text-[12px] transition-colors', on ? 'bg-card font-medium shadow-xs' : 'text-muted-foreground hover:text-foreground')
  return (
    <div className="flex rounded-lg bg-subtle p-0.5" role="radiogroup" aria-label="How the work is organised">
      <button type="button" role="radio" aria-checked={!split} disabled={disabled} className={seg(!split)} onClick={() => draft.edit((s) => ({ ...s, split: false }))}>
        One worker
      </button>
      <button
        type="button"
        role="radio"
        aria-checked={split}
        disabled={disabled}
        className={seg(split)}
        onClick={() =>
          draft.edit((s) => ({
            split: true,
            units: s.units.length >= 2 ? s.units : [...s.units, ...Array.from({ length: 2 - s.units.length }, (_, i) => ({ title: `Unit ${s.units.length + i + 1}`, goal: '' }))],
          }))
        }
      >
        Split
      </button>
    </div>
  )
}

/** The attachments S3 assigned to a proposed unit (`inputs`), matched by title, then by position. */
function usesOf(p: SplitProposal | null, title: string, i: number): string[] {
  const kids = (p?.children ?? []) as (SplitProposal['children'][number] & { inputs?: string[] })[]
  const k = kids.find((c) => c.title === title) ?? kids[i]
  return k?.inputs ?? []
}

/** "Uses: mockup.png, brief.docx" (docs/attachments.md 7). Display only: reassign through Edit. */
function UsesLine({ paths }: { paths: string[] }) {
  if (!paths.length) return null
  // An annotated copy (<stem>.annotated.png) folds into its original, as the chips do.
  const stem = (p: string) => p.replace(/\.[^./]+$/, '')
  const marked = new Set<string>()
  const shown: string[] = []
  for (const p of paths) {
    const m = /^(.*)\.annotated\.png$/i.exec(p)
    const orig = m && paths.find((o) => o !== p && stem(o) === m[1])
    if (orig) marked.add(orig)
    else shown.push(p)
  }
  const names = shown.map((p) => (p.split('/').pop() ?? p) + (marked.has(p) ? ' (marked up)' : ''))
  return (
    <div className="mt-1.5 flex min-w-0 items-center gap-1 text-[11.5px] text-muted-foreground" title={paths.join('\n')} data-testid="unit-uses">
      <Paperclip className="size-3 shrink-0" aria-hidden />
      <span className="shrink-0">Uses:</span>
      <span className="min-w-0 truncate text-foreground/80">{names.join(', ')}</span>
    </div>
  )
}

function StructureEditor({ draft, proposal, disabled }: { draft: Draft; proposal: SplitProposal | null; disabled?: boolean }) {
  const s = draft.draft.structure
  if (!s.split)
    return (
      <div className="rounded-xl border border-dashed px-4 py-3 text-[13px] text-muted-foreground" data-testid="structure-itself">
        One worker does the whole job, and the Auditor checks it.
      </div>
    )
  const set = (i: number, patch: Partial<{ title: string; goal: string }>) => draft.edit((x) => ({ ...x, units: x.units.map((u, j) => (j === i ? { ...u, ...patch } : u)) }))
  return (
    <div className="space-y-2" data-testid="structure-editor">
      <ul className="grid gap-2 sm:grid-cols-2">
        {s.units.map((u, i) => (
          <li key={i} className="group relative rounded-xl border bg-background/40 px-3 py-2.5 focus-within:border-foreground/30" data-testid="structure-unit">
            <input
              value={u.title}
              disabled={disabled}
              onChange={(e) => set(i, { title: e.target.value })}
              placeholder="Unit name"
              aria-label={`Unit ${i + 1} name`}
              className="w-full bg-transparent pr-6 text-[13.5px] font-semibold tracking-[-0.01em] outline-none placeholder:text-faint"
            />
            <UnitGoal
              value={u.goal}
              disabled={disabled}
              label={`Unit ${i + 1} goal`}
              onChange={(goal) => set(i, { goal })}
            />
            <UsesLine paths={usesOf(proposal, u.title, i)} />
            <button
              type="button"
              disabled={disabled}
              onClick={() => draft.edit((x) => ({ ...x, units: x.units.filter((_, j) => j !== i) }))}
              className="absolute top-2 right-2 rounded p-0.5 text-faint opacity-0 transition-opacity group-hover:opacity-100 hover:text-failed focus-visible:opacity-100"
              aria-label={`Remove ${u.title || `unit ${i + 1}`}`}
            >
              <Trash2 className="size-3.5" />
            </button>
          </li>
        ))}
        <li>
          <button
            type="button"
            disabled={disabled}
            onClick={() => draft.edit((x) => ({ ...x, units: [...x.units, { title: `Unit ${x.units.length + 1}`, goal: '' }] }))}
            className="flex h-full min-h-[58px] w-full items-center justify-center gap-1.5 rounded-xl border border-dashed text-[12.5px] text-muted-foreground hover:border-foreground/30 hover:text-foreground"
          >
            <Plus className="size-3.5" /> Add a unit
          </button>
        </li>
      </ul>
    </div>
  )
}

function Warnings({ warnings, draft, projectId, disabled }: { warnings: DesignWarning[]; draft: Draft; projectId: string; disabled?: boolean }) {
  return (
    <div className="space-y-2" data-testid="design-warnings">
      {warnings.map((w, i) => (
        <div key={i} data-code={w.code} className="rounded-xl border border-blocked/40 bg-blocked/8 px-3 py-2.5" role="alert">
          <div className="flex gap-2 text-[12.5px] leading-snug">
            <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-blocked" />
            <span>{w.text}</span>
          </div>
          {w.fixes.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5 pl-5.5">
              {w.fixes.map((f) => (
                <Button key={f.label} variant="outline" size="xs" disabled={disabled} onClick={() => applyFix(draft, f, projectId)}>
                  {f.label}
                </Button>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

// ------------------------------------------------------------------ criteria (5)

/** Short titles; each opens its full description and how it's checked, in normal text. */
export function Criteria({ criteria }: { criteria: readonly AcceptanceCriterion[] }) {
  return (
    <ul className="space-y-1.5" data-testid="criteria">
      {criteria.map((c) => (
        <li key={c.id} className="flex gap-2">
          <Check className="mt-[3px] size-3.5 shrink-0 text-final" aria-hidden />
          <Disclosure className="min-w-0 flex-1" summaryClassName="text-[13px]" summary={criterionTitle(c)} testId="criterion">
            <p>{c.description}</p>
            {c.check && (
              <div className="mt-2">
                <div className="text-[11px] font-medium text-muted-foreground">How it's checked</div>
                <p>{c.check}</p>
              </div>
            )}
          </Disclosure>
        </li>
      ))}
    </ul>
  )
}

// ------------------------------------------------------------------ everything else, on demand

const TASCOI_ROWS = [
  ['Transformation', 'transformation'],
  ['Actors', 'actors'],
  ['Suppliers', 'suppliers'],
  ['Customers', 'customers'],
  ['Owners', 'owners'],
  ['Interveners', 'interveners'],
] as const

function FullContract({ state }: { state: SutraState }) {
  const [open, setOpen] = useState(false)
  const { intake } = state
  const preview = useMemo(() => (open ? previewState(state.project.id, intake.structure) : null), [open, state.project.id, intake.structure])
  return (
    <div className="border-t">
      <button
        type="button"
        className="flex w-full items-center gap-2 px-5 py-3 text-left text-[12.5px] font-medium text-muted-foreground hover:text-foreground"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        data-testid="show-full-contract"
      >
        <ChevronDown className={cn('size-3.5 transition-transform', !open && '-rotate-90')} aria-hidden />
        {open ? 'Hide full contract' : 'Show full contract'}
      </button>
      {open && (
        <div className="space-y-5 px-5 pb-5 text-[13px]" data-testid="full-contract">
          {intake.contract && (
            <section className="space-y-2">
              <h4 className="text-[11px] font-medium text-muted-foreground">Root contract</h4>
              <p>{intake.contract.goal}</p>
            </section>
          )}
          {intake.identity && (
            <section className="space-y-2">
              <h4 className="text-[11px] font-medium text-muted-foreground">Identity</h4>
              <p className="leading-relaxed">{intake.identity.statement}</p>
              <Disclosure summary={<span className="text-muted-foreground">Who and what it involves (TASCOI)</span>}>
                <dl className="grid gap-x-4 gap-y-1.5 sm:grid-cols-[auto_1fr]">
                  {TASCOI_ROWS.map(([label, key]) => {
                    const v = intake.identity!.tascoi[key]
                    return (
                      <div key={key} className="contents">
                        <dt className="text-muted-foreground">{label}</dt>
                        <dd>{Array.isArray(v) ? v.join(', ') : v}</dd>
                      </div>
                    )
                  })}
                </dl>
              </Disclosure>
            </section>
          )}
          {intake.structure?.reason && (
            <section className="space-y-1">
              <h4 className="text-[11px] font-medium text-muted-foreground">Why this structure</h4>
              <p>{intake.structure.reason}</p>
            </section>
          )}
          {intake.analysis?.axes?.some((a) => a.evidence) && (
            <section className="space-y-1.5">
              <h4 className="text-[11px] font-medium text-muted-foreground">What makes the work differ (what matters most first)</h4>
              <ul className="space-y-1">
                {intake.analysis.axes.map((a) => (
                  <li key={a.name}>
                    <span className="font-medium">{a.name}</span> <span className="text-muted-foreground">· {a.evidence}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {intake.analysis && (
            <section className="space-y-1.5">
              <h4 className="text-[11px] font-medium text-muted-foreground">Activities</h4>
              <ul className="space-y-1">
                {intake.analysis.activities.map((a) => (
                  <li key={a.name}>
                    <span className="font-medium">{a.name}</span> <span className="text-muted-foreground">· {a.description}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {preview && (
            <section className="overflow-hidden rounded-xl border" data-testid="design-preview">
              <div className="h-[360px]">
                <VsmView state={preview} events={[]} at="root" preview />
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------ the decision footer (6)

/** Approve / Edit / Cancel, fixed below the scrolling content so it never covers it. */
export function DecisionFooter({ state, projectId, draft, disabled }: { state: SutraState; projectId: string; draft: Draft; disabled?: boolean }) {
  const [mode, setMode] = useState<'idle' | 'edit'>('idle')
  const [notes, setNotes] = useState('')
  const [confirm, setConfirm] = useState(false)
  const att = useAttachments()
  const src = getStore().source
  const { structure, edited, budget } = draft.draft
  const short = !edited && !budget && notFeasible(state.intake.warnings)
  const invalid = structure.split && (structure.units.length < 2 || structure.units.some((u) => !u.title.trim()))
  return (
    <div className="shrink-0 border-t bg-panel/95 backdrop-blur" data-testid="design-decision">
      <div className="mx-auto max-w-[760px] space-y-2.5 px-6 py-3">
        {mode === 'edit' && (
          <AttachDropZone att={att} className="rounded-md border focus-within:border-foreground/30">
            <Textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              autoFocus
              placeholder="What should change? For example: keep it to one unit, or split research from writing."
              className="min-h-16 border-0 bg-transparent text-[13px] shadow-none focus-visible:ring-0 dark:bg-transparent"
            />
            <AttachChips att={att} className="px-2 pb-1.5" />
            <div className="flex items-center px-1 pb-1">
              <AttachButton att={att} className="size-6" />
              {att.files.length === 0 && <span className="text-[11px] text-faint">Attach a sketch or file</span>}
            </div>
          </AttachDropZone>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <span className="min-w-0 flex-1 text-[12.5px] text-muted-foreground">
            {mode === 'edit'
              ? 'Sutra redesigns with your notes.'
              : invalid
                ? 'Fix the structure to approve.'
                : edited
                  ? 'Approve to start with your structure.'
                  : short
                    ? "There isn't enough for the least this plan needs."
                    : 'Approve to start the organisation.'}
          </span>
          <div className="flex gap-1.5">
            {mode === 'edit' ? (
              <>
                <Button variant="ghost" size="sm" onClick={() => setMode('idle')}>
                  Back
                </Button>
                <Button size="sm" disabled={!notes.trim() || disabled || att.uploading} onClick={() => {
                    void src.decideDesign(projectId, false, notes.trim(), att.ids.length ? { attachments: att.ids } : undefined)
                    att.clear()
                  }}>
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
                <Button size="sm" disabled={disabled || invalid} onClick={() => approveDesign(projectId, draft.draft, short)}>
                  <Check /> {short ? 'Go on anyway' : 'Approve'}
                </Button>
              </>
            )}
          </div>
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
    </div>
  )
}

/** A unit's goal: two lines with an ellipsis at rest; a growing text box while being edited. */
function UnitGoal({ value, disabled, label, onChange }: { value: string; disabled?: boolean; label: string; onChange: (v: string) => void }) {
  const [editing, setEditing] = useState(false)
  const cls = 'mt-0.5 block w-full text-left text-[12.5px] leading-snug'
  if (editing && !disabled)
    return (
      <textarea
        value={value}
        autoFocus
        aria-label={label}
        onChange={(e) => onChange(e.target.value)}
        onBlur={() => setEditing(false)}
        placeholder="What it does, in one line"
        className={cn(cls, 'max-h-40 resize-none overflow-auto bg-transparent text-foreground outline-none [field-sizing:content] placeholder:text-faint')}
      />
    )
  return (
    <button
      type="button"
      disabled={disabled}
      aria-label={label}
      title={value}
      onClick={() => setEditing(true)}
      className={cn(cls, 'line-clamp-2 cursor-text text-muted-foreground', !value && 'text-faint')}
    >
      {value || 'What it does, in one line'}
    </button>
  )
}
