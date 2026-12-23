import { useEffect, useMemo, useRef, useState } from 'react'
import { motion } from 'motion/react'
import {
  AppWindow,
  CircleAlert,
  Code2,
  Database,
  ExternalLink,
  FileText,
  FolderOpen,
  GitCommitHorizontal,
  History,
  Play,
  RotateCcw,
  Sparkles,
  Square,
} from 'lucide-react'
import type { DeliverableItem } from '@/contracts/types'
import type { SutraState } from '@/model/state'
import type { RunStart } from '@/source/types'
import { errorText, toast } from '@/lib/toast'
import { getStore, useProjectEntry, useStore } from '@/store/store'
import { navigate } from '@/hooks/use-route'
import { BUDGET_PRESETS } from '@/lib/presets'
import { clock, duration, money, over, plural } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Chip, Empty, Mono, Section } from '@/components/common/bits'
import { Disclosure } from '@/components/ui/disclosure'
import { criterionStatus, criterionTitle, firstSentence } from '@/lib/short'
import { Markdown, fixText } from '@/lib/mini-md'
import { DELIVERED_UNFINISHED, PROJECT_STATUS_LABEL } from '@/model/labels'
import { IdentityCard } from './identity-card'
import { ReworkText } from './contract-parts'
import { ConfirmDialog } from '@/components/common/confirm-dialog'
import { FileChip } from '@/components/common/file-chip'

export function OutputPanel({ state, projectId }: { state: SutraState; projectId: string }) {
  const failed = state.project.status === 'failed'
  return (
    <div className="space-y-7 p-4">
      {failed && <FailureView state={state} projectId={projectId} />}
      <Deliverables state={state} projectId={projectId} />
      <Changes state={state} projectId={projectId} />
      <RunReport state={state} projectId={projectId} />
    </div>
  )
}

// ------------------------------------------------------------------ failure view (Q63)

/**
 * Short first, detail on demand: `cause` is one bold line and `details` (Markdown) sits behind "Show details".
 * Older analyses have one long `cause` and no `details`: its first sentence is the headline, the rest the details.
 */
export function failureText(f: SutraState['failure'], fallback: string): { headline: string; details: string } {
  const cause = fixText((f?.cause ?? fallback).trim())
  const details = fixText(((f as { details?: string } | null)?.details ?? '').trim())
  if (details) return { headline: cause, details }
  if (cause.length <= 160 && !cause.includes('\n')) return { headline: cause, details: '' }
  const headline = firstSentence(cause, 400).replace(/…$/, '')
  return { headline, details: cause.startsWith(headline) ? cause.slice(headline.length).trim() : cause }
}

export function FailureView({ state, projectId }: { state: SutraState; projectId: string }) {
  const f = state.failure
  const [sent, setSent] = useState<string | null>(null)
  const name = (id: string) => state.units[id]?.title ?? id
  const send = async (text: string) => {
    setSent(text)
    await getStore().source.sendFollowUp(projectId, text, BUDGET_PRESETS.medium)
    navigate({ name: 'project', projectId, unitId: null, view: null })
  }
  const { headline, details } = failureText(f, state.project.statusReason ?? 'No cause recorded yet.')
  const unitChips = (ids: string[], tone: 'failed' | 'final') =>
    ids.map((id) => (
      <button
        key={id}
        type="button"
        onClick={() => navigate({ name: 'project', projectId, unitId: id, view: null })}
        className="inline-flex max-w-full items-center gap-1.5 rounded-md border bg-card px-2 py-0.5 text-[12px] font-medium transition-colors hover:border-foreground/30"
      >
        <span className={cn('size-1.5 shrink-0 rounded-full', tone === 'failed' ? 'bg-failed' : 'bg-final')} />
        <span className="truncate">{name(id)}</span>
      </button>
    ))
  return (
    <section className="space-y-4 rounded-xl border border-failed/35 bg-[color-mix(in_oklch,var(--background),var(--state-failed)_4%)] p-4" data-testid="failure-view">
      <div className="flex items-start gap-2.5">
        <CircleAlert className="mt-0.5 size-4 shrink-0 text-failed" />
        <div className="min-w-0 flex-1 space-y-1.5">
          <div className="text-[11px] font-medium tracking-wide text-failed uppercase">{state.project.statusReason === DELIVERED_UNFINISHED ? 'Not finished' : 'The project failed'}</div>
          <h3 className="text-[14px] leading-snug font-semibold" data-testid="failure-cause">{headline}</h3>
          {details && (
            <Disclosure summary="Show details" summaryClassName="text-[12px] text-muted-foreground" testId="failure-details">
              <Markdown text={details} className="pt-1 text-muted-foreground" />
            </Disclosure>
          )}
        </div>
      </div>
      {state.unfinished && (
        <div className="flex flex-wrap items-center gap-2 text-[12.5px]" data-testid="unfinished">
          <span className="min-w-0 flex-1">
            What exists so far is in <Mono>{state.unfinished}/</Mono>. UNFINISHED.md there says what is done and what isn't.
          </span>
          <Button size="sm" variant="outline" onClick={() => void getStore().source.revealFile(projectId, state.unfinished)}>
            <FolderOpen /> Show in folder
          </Button>
        </div>
      )}
      {f && (
        <>
          <dl className="space-y-2.5 border-t border-failed/15 pt-3 text-[12px]">
            <div className="space-y-1">
              <dt className="text-[11.5px] text-muted-foreground">Failed here</dt>
              <dd className="flex flex-wrap gap-1.5">
                {f.failed_unit_ids.length ? unitChips(f.failed_unit_ids, 'failed') : <span className="text-faint">No unit failed its own work</span>}
              </dd>
            </div>
            <div className="space-y-1">
              <dt className="text-[11.5px] text-muted-foreground">Completed, still usable</dt>
              <dd className="flex flex-wrap gap-1.5">
                {f.completed_unit_ids.length ? unitChips(f.completed_unit_ids, 'final') : <span className="text-faint">Nothing yet</span>}
              </dd>
            </div>
          </dl>
          {f.suggestions.length > 0 && (
            <div className="space-y-2">
              <div className="text-[11.5px] text-muted-foreground">Suggested fixes · each sends a change request; only the failed branch reopens</div>
              {f.suggestions.map((sg) => (
                <button
                  key={sg.title}
                  type="button"
                  disabled={sent !== null}
                  onClick={() => void send(sg.change_request)}
                  title={fixText(sg.change_request)}
                  className={cn(
                    'group flex w-full items-start gap-2.5 rounded-lg border bg-card px-3 py-2.5 text-left transition-colors hover:border-foreground/30 disabled:opacity-60',
                    sent === sg.change_request && 'border-final/50',
                  )}
                >
                  <Sparkles className="mt-0.5 size-3.5 shrink-0 text-muted-foreground group-hover:text-foreground" />
                  <span className="min-w-0 flex-1">
                    <span className="block text-[12.5px] font-medium">{fixText(sg.title)}</span>
                    <span className="line-clamp-2 text-[11.5px] text-muted-foreground">{fixText(sg.change_request)}</span>
                  </span>
                  <span className="shrink-0 self-center rounded-md border px-2 py-0.5 text-[11px] text-muted-foreground group-hover:text-foreground">{sent === sg.change_request ? 'Sent' : 'Send'}</span>
                </button>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  )
}

// ------------------------------------------------------------------ deliverables (Q45, Q50–Q52)

const TYPE_ICON = { web_app: AppWindow, static_site: AppWindow, script: Code2, document: FileText, data: Database, other: FileText }
const TYPE_LABEL = { web_app: 'Web app', static_site: 'Static site', script: 'Script', document: 'Document', data: 'Data', other: 'File' }

function Deliverables({ state, projectId }: { state: SutraState; projectId: string }) {
  const m = state.manifest
  return (
    <Section title="Deliverables">
      {!m ? (
        <Empty className="rounded-xl border border-dashed py-6">
          {state.project.status === 'failed' ? 'No finished deliverable was produced.' : 'The deliverables appear here once the root is Final.'}
        </Empty>
      ) : (
        <div className="space-y-3">
          {m.summary && <p className="text-[12.5px] text-muted-foreground">{m.summary}</p>}
          {m.items.map((item, i) => (
            <DeliverableCard key={`${item.name}-${i}`} item={item} index={i} state={state} projectId={projectId} />
          ))}
          <CouldBeBetter state={state} projectId={projectId} />
        </div>
      )}
    </Section>
  )
}

/** What would most improve the result, from the auditor of the whole: one click asks for it. */
function CouldBeBetter({ state, projectId }: { state: SutraState; projectId: string }) {
  const root = state.project.rootUnitId
  const ideas = (root && state.units[root]?.audits.findLast((a) => a.result.unit_id === root)?.result.could_be_better) || []
  const [sent, setSent] = useState<string[]>([])
  if (!ideas.length) return null
  return (
    <div className="space-y-2" data-testid="result-could-be-better">
      <div className="text-[11.5px] text-muted-foreground">Could be better · the auditor's ideas; each sends a change request</div>
      {ideas.map((idea) => (
        <button
          key={idea}
          type="button"
          disabled={sent.includes(idea)}
          onClick={() => void getStore().source.sendFollowUp(projectId, idea).then(() => setSent((s) => [...s, idea]))}
          className="group flex w-full items-start gap-2.5 rounded-lg border bg-card px-3 py-2 text-left transition-colors hover:border-foreground/30 disabled:opacity-60"
        >
          <Sparkles className="mt-0.5 size-3.5 shrink-0 text-muted-foreground group-hover:text-foreground" />
          <span className="min-w-0 flex-1 text-[12.5px]">{fixText(idea)}</span>
          <span className="shrink-0 self-center rounded-md border px-2 py-0.5 text-[11px] text-muted-foreground group-hover:text-foreground">{sent.includes(idea) ? 'Sent' : 'Send'}</span>
        </button>
      ))}
    </div>
  )
}

/** What each Run click started (kind and served URL), kept across tab switches. The server doesn't log the URL. */
const runStarts = new Map<string, RunStart>()

function DeliverableCard({ item, index, state, projectId }: { item: DeliverableItem; index: number; state: SutraState; projectId: string }) {
  const Icon = TYPE_ICON[item.type]
  const web = item.type === 'web_app' || item.type === 'static_site'
  const runnable = !!(item.run_command || item.serve_command)
  const runs = state.deliverableRunOrder.map((id) => state.deliverableRuns[id]).filter((r) => r.index === index)
  const latest = runs.at(-1)
  const running = latest && !latest.finished
  const entry = useProjectEntry(projectId)
  const replaying = !!entry && entry.cursor !== null
  const [opening, setOpening] = useState(false)
  // Between clicking Run and the server's deliverable_run_started: never leave the click unanswered.
  const [pending, setPending] = useState<{ before: number; runId: string | null; at: number } | null>(null)
  const [runError, setRunError] = useState<string | null>(null)
  const src = getStore().source
  const waiting = pending !== null && runs.length <= pending.before
  const now = useTicker(waiting)
  const run = async () => {
    setPending({ before: runs.length, runId: null, at: Date.now() })
    setRunError(null)
    try {
      const start = await src.runDeliverable(projectId, index)
      runStarts.set(`${projectId}/${start.runId}`, start)
      setPending((p) => (p ? { ...p, runId: start.runId } : p))
    } catch (err) {
      // Shown on the card, not as a toast: it's about this deliverable (a refused command stays refused).
      setPending(null)
      setRunError(errorText(err))
    }
  }

  const served = running ? runStarts.get(`${projectId}/${latest.runId}`) : undefined
  const servedUrl = served?.kind === 'serve' ? served.url : null

  const open = async () => {
    setOpening(true)
    try {
      const r = await src.openDeliverable(projectId, index)
      if (r.url) window.open(r.url, '_blank', 'noopener')
      else if (r.opened) toast({ title: `Opened ${item.name} in its default app`, tone: 'info' }, 2500)
      else toast({ title: `Couldn't open ${item.name}`, detail: "This Sutra server can't open files in other apps. Use Show in folder." })
    } finally {
      setOpening(false)
    }
  }

  return (
    <article className="overflow-hidden rounded-xl border bg-card shadow-xs" data-testid={`deliverable-${index}`}>
      <div className="flex items-start gap-3 p-3.5">
        <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-subtle">
          <Icon className="size-4" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h4 className="truncate text-[13.5px] font-medium">{item.name}</h4>
            <Chip>{TYPE_LABEL[item.type]}</Chip>
          </div>
          {item.description && <p className="mt-0.5 text-[12px] text-muted-foreground">{item.description}</p>}
          <FileChip className="mt-1" projectId={projectId} unitId={state.project.rootUnitId} path={item.entry_point} />
        </div>
      </div>
      <div className="flex flex-wrap gap-1.5 px-3.5 pb-3">
        {servedUrl ? (
          <Button size="sm" asChild>
            <a href={servedUrl} target="_blank" rel="noopener noreferrer" data-testid="run-open">
              <ExternalLink /> Open <span className="font-mono text-[11.5px] opacity-80">{servedUrl.replace(/^https?:\/\//, '').replace(/\/$/, '')}</span>
            </a>
          </Button>
        ) : item.type !== 'script' && (
          // Web items open in the browser; the rest in their default app (the server opens those itself).
          <Button size="sm" variant={runnable && !web ? 'outline' : 'default'} onClick={() => void open()} disabled={opening} data-testid="deliverable-open">
            <ExternalLink /> Open
          </Button>
        )}
        <Button size="sm" variant="outline" onClick={() => void src.revealDeliverable(projectId, index)}>
          <FolderOpen /> Show in folder
        </Button>
        {runnable &&
          (running ? (
            <Button size="sm" variant="outline" onClick={() => void src.stopDeliverableRun(projectId, latest.runId)}>
              <Square /> Stop
            </Button>
          ) : (
            <Button size="sm" variant={web ? 'outline' : 'default'} disabled={replaying || (waiting && !pending?.runId)} onClick={() => void run()}>
              <Play /> {waiting && !pending?.runId ? 'Starting…' : 'Run'}
            </Button>
          ))}
      </div>
      {(item.setup_steps?.length || item.run_command || item.serve_command) && (
        <div className="space-y-1.5 border-t bg-subtle/40 px-3.5 py-2.5 text-[12px]">
          <div className="text-[11px] text-muted-foreground">How to run it yourself</div>
          <ol className="space-y-1">
            {item.setup_steps?.map((s) => (
              <li key={s}>
                <Mono>{s}</Mono>
              </li>
            ))}
            {(item.serve_command || item.run_command) && (
              <li>
                <Mono>{item.serve_command || item.run_command}</Mono>
              </li>
            )}
          </ol>
          <p className="text-[11px] text-faint">From {item.entry_point.split('/').slice(0, -1).join('/') || 'the workspace'} in {state.project.workspace}</p>
        </div>
      )}
      {runError && (
        <div className="flex items-start gap-2 border-t bg-failed/5 px-3.5 py-2.5 text-[12px]" role="alert" data-testid="run-error">
          <span className="min-w-0 flex-1">
            <span className="font-medium text-failed">Couldn't start it.</span> <span className="text-muted-foreground">{runError}</span>
          </span>
          <button type="button" className="shrink-0 text-[11px] text-muted-foreground underline-offset-2 hover:underline" onClick={() => setRunError(null)}>
            Dismiss
          </button>
        </div>
      )}
      {waiting && pending.runId && now - pending.at > 4000 && (
        <div className="border-t px-3.5 py-2.5 text-[12px] text-muted-foreground" data-testid="run-unreported">
          Started, but this server doesn't report the run yet, so there's no live output here. The full log is saved in{' '}
          <Mono>.sutra/runs/</Mono> in the workspace.
          <button type="button" className="ml-1 underline-offset-2 hover:underline" onClick={() => setPending(null)}>
            Dismiss
          </button>
        </div>
      )}
      {latest && <RunOutputView projectId={projectId} runId={latest.runId} command={latest.command} finished={latest.finished} />}
    </article>
  )
}

/** Re-render every second while `on`. */
function useTicker(on: boolean) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!on) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [on])
  return now
}

function RunOutputView({
  projectId,
  runId,
  command,
  finished,
}: {
  projectId: string
  runId: string
  command: string
  finished: SutraState['deliverableRuns'][string]['finished']
}) {
  const live = useStore((s) => s.runOutput[runId] ?? null, [runId])
  const [log, setLog] = useState<string | null>(null)
  const box = useRef<HTMLPreElement>(null)
  // After a reload the live frames are gone: fetch the saved log instead.
  useEffect(() => {
    if (!live && finished) void getStore().source.deliverableRunLog(projectId, runId).then(setLog).catch(() => setLog(null))
  }, [live, finished, projectId, runId])
  // Follow the tail, live or loaded from the saved log.
  useEffect(() => {
    box.current?.scrollTo({ top: box.current.scrollHeight })
  }, [live?.length, log])
  return (
    <div className="border-t" data-testid="run-output">
      <div className="flex items-center gap-2 px-3.5 py-2 text-[11px] text-muted-foreground">
        {finished ? (
          <span className={cn('size-1.5 rounded-full', finished.exitCode === 0 ? 'bg-final' : finished.exitCode === null ? 'bg-faint' : 'bg-failed')} />
        ) : (
          <span className="relative flex size-1.5">
            <span className="absolute inline-flex size-full animate-ping rounded-full bg-working opacity-60" />
            <span className="relative inline-flex size-1.5 rounded-full bg-working" />
          </span>
        )}
        <span className="truncate font-mono">{command}</span>
        <span className="ml-auto shrink-0">
          {finished ? (finished.exitCode === null ? 'Stopped' : `Exit ${finished.exitCode}`) : 'Running'}
        </span>
      </div>
      <pre ref={box} className="scrollbar-thin max-h-56 overflow-auto bg-[oklch(0.17_0.003_286)] px-3.5 py-2.5 font-mono text-[11.5px] leading-relaxed text-[oklch(0.9_0_0)]">
        {live
          ? live.map((l, i) => (
              <span key={i} className={l.stream === 'stderr' ? 'text-[oklch(0.78_0.12_60)]' : undefined}>
                {l.text}
              </span>
            ))
          : (log ?? 'Waiting for output…')}
      </pre>
    </div>
  )
}

// ------------------------------------------------------------------ changes per change request (Q60)

function Changes({ state, projectId }: { state: SutraState; projectId: string }) {
  const crs = state.changeRequestOrder.map((id) => state.changeRequests[id]).filter((c) => c.startCommit)
  const [diff, setDiff] = useState<{ title: string; text: string } | null>(null)
  const [rollback, setRollback] = useState<{ commit: string; label: string } | null>(null)
  const src = getStore().source
  const show = async (title: string, from: string, to: string) => setDiff({ title, text: await src.diff(projectId, from, to) })
  const lastRollback = state.rollbacks.at(-1)

  return (
    <Section title="Changes" aside={<History className="size-3.5 text-faint" />}>
      {crs.length === 0 && state.snapshots.length === 0 ? (
        <Empty className="rounded-xl border border-dashed py-6">Snapshots of the workspace appear here: at intake approval, at Final, and around each change request.</Empty>
      ) : (
        <div className="space-y-3">
          {crs.map((c) => (
            <div key={c.id} className="rounded-xl border p-3">
              <p className="text-[12.5px]">{c.text}</p>
              <div className="mt-2 flex items-center gap-1.5 text-[11px] text-muted-foreground">
                <Mono>{c.startCommit!.slice(0, 7)}</Mono>→<Mono>{c.endCommit ? c.endCommit.slice(0, 7) : 'running'}</Mono>
                <div className="ml-auto flex gap-1">
                  {c.endCommit && (
                    <Button size="xs" variant="outline" onClick={() => void show(c.text, c.startCommit!, c.endCommit!)}>
                      View diff
                    </Button>
                  )}
                  {c.endCommit && (
                    <Button size="xs" variant="ghost" onClick={() => setRollback({ commit: c.startCommit!, label: `before “${c.text}”` })}>
                      <RotateCcw /> Roll back
                    </Button>
                  )}
                </div>
              </div>
            </div>
          ))}
          <ol className="space-y-1.5 pl-1">
            {[...state.snapshots].reverse().map((s) => (
              <li key={s.seq} className="flex items-center gap-2 text-[12px]">
                <GitCommitHorizontal className="size-3.5 shrink-0 text-faint" />
                <Mono>{s.commit.slice(0, 7)}</Mono>
                <span className="min-w-0 flex-1 truncate text-muted-foreground">{s.label}</span>
                {lastRollback?.toCommit === s.commit && <Chip>current</Chip>}
                <span className="text-[10.5px] text-faint">{clock(s.ts)}</span>
              </li>
            ))}
          </ol>
        </div>
      )}
      <Dialog open={!!diff} onOpenChange={(o) => !o && setDiff(null)}>
        <DialogContent className="max-h-[80vh] overflow-hidden sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle className="text-[14px]">{diff?.title}</DialogTitle>
          </DialogHeader>
          <DiffView text={diff?.text ?? ''} />
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={!!rollback}
        onOpenChange={(o) => !o && setRollback(null)}
        title="Roll back the workspace?"
        description={`The workspace goes back to the snapshot ${rollback?.label ?? ''}. The event log keeps the full history.`}
        confirmLabel="Roll back"
        destructive
        onConfirm={() => rollback && void src.rollback(projectId, rollback.commit)}
      />
    </Section>
  )
}

export function DiffView({ text }: { text: string }) {
  return (
    <pre className="scrollbar-thin max-h-[60vh] overflow-auto rounded-lg border bg-subtle/40 py-2 font-mono text-[11.5px] leading-relaxed" data-testid="diff">
      {text.split('\n').map((l, i) => (
        <div
          key={i}
          className={cn(
            'px-3',
            l.startsWith('+') && !l.startsWith('+++') && 'bg-final/10 text-[color-mix(in_oklch,var(--state-final),var(--foreground)_35%)]',
            l.startsWith('-') && !l.startsWith('---') && 'bg-failed/10 text-[color-mix(in_oklch,var(--state-failed),var(--foreground)_35%)]',
            (l.startsWith('diff ') || l.startsWith('@@')) && 'text-muted-foreground',
            l.startsWith('diff ') && 'mt-2 font-semibold first:mt-0',
          )}
        >
          {l || ' '}
        </div>
      ))}
    </pre>
  )
}

// ------------------------------------------------------------------ run report (Q45)

function RunReport({ state, projectId }: { state: SutraState; projectId: string }) {
  const units = Object.values(state.units)
  const splits = units.flatMap((u) => u.splits.map((s) => ({ u, s })))
  const conflicts = Object.values(state.conflicts)
  const rework = state.rework
  const root = state.project.rootUnitId ? state.units[state.project.rootUnitId] : null
  const total = root ? root.budget.allocated.cost_usd : state.project.budget.cost_usd
  const elapsed = state.lastTs && state.project.createdTs ? (Date.parse(state.lastTs) - Date.parse(state.project.createdTs)) / 1000 : 0
  const maxDepth = Math.max(0, ...units.map((u) => u.depth))
  const status = state.project.status
  const outcome = runOutcome(state)
  const stats = useMemo(
    () => [
      { label: 'Spent', value: money(state.totals.spent.cost_usd), sub: [`of ${money(total)}`, over(state.totals.spent.cost_usd, total)].filter(Boolean).join(' · ') },
      { label: 'Time', value: duration(elapsed), sub: `${state.totals.calls} agent calls` },
      { label: 'Units', value: String(units.length), sub: `depth ${maxDepth} · ${plural(rework.length, 'rework')}` },
    ],
    [state.totals, total, elapsed, units.length, maxDepth, rework.length],
  )
  // What you accepted without a check, in any unit's current work.
  const unchecked = units.flatMap((u) =>
    ([...u.audits].reverse().find((a) => a.result.unit_id === u.id)?.result.results ?? [])
      .filter((r) => criterionStatus(r) === 'accepted')
      .map((r) => {
        const c = u.contract?.acceptance.find((x) => x.id === r.criterion_id)
        return { key: `${u.id}-${r.criterion_id}`, title: c ? criterionTitle(c) : r.criterion_id, unit: u.parentId ? u.title : '' }
      }),
  )
  const happened = splits.length + conflicts.length + rework.length

  return (
    <Section title="Run report">
      <motion.div initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} className="space-y-3 rounded-xl border p-3.5" data-testid="run-summary">
        <div className="flex items-center gap-2">
          <span
            className={cn(
              'rounded-full px-2 py-0.5 text-[11px] font-medium',
              status === 'ready' ? 'bg-final/12 text-final' : status === 'failed' ? 'bg-failed/12 text-failed' : 'bg-working/12 text-working',
            )}
          >
            {PROJECT_STATUS_LABEL[status]}
          </span>
          <span className="min-w-0 flex-1 truncate text-[12.5px]" title={outcome}>
            {outcome}
          </span>
        </div>
        {status === 'ready' && unchecked.length > 0 && (
          <div className="rounded-lg border border-blocked/40 bg-blocked/8 px-3 py-2 text-[12.5px]" data-testid="accepted-unchecked">
            <p className="font-medium">Not checked, accepted by you:</p>
            <ul className="ml-4 list-disc">
              {unchecked.map((x) => (
                <li key={x.key}>
                  {x.title}
                  {x.unit && <span className="text-muted-foreground"> ({x.unit})</span>}
                </li>
              ))}
            </ul>
          </div>
        )}
        <div className="grid grid-cols-3 gap-2">
          {stats.map((s) => (
            <div key={s.label}>
              <div className="text-[11px] text-muted-foreground">{s.label}</div>
              <div className="tabular text-[16px] font-semibold tracking-tight">{s.value}</div>
              <div className="text-[10.5px] text-faint">{s.sub}</div>
            </div>
          ))}
        </div>
      </motion.div>
      <IdentityCard state={state} />
      {happened > 0 && (
        <Disclosure summary={<span className="text-muted-foreground">What happened: {[splits.length && plural(splits.length, 'split'), conflicts.length && plural(conflicts.length, 'conflict'), rework.length && plural(rework.length, 'rework')].filter(Boolean).join(', ')}</span>}>
          <ul className="space-y-2">
            {splits.map(({ u, s }) => (
              <li key={`${u.id}-${s.seq}`} className="flex gap-2">
                <span className="mt-[7px] size-1.5 shrink-0 rounded-full bg-working" />
                <span>
                  <span className="font-medium">{u.title}</span> split into {s.proposal.children.map((c) => c.title).join(', ')}: {firstSentence(s.proposal.reason)}
                  {s.verdict && <span className="text-muted-foreground"> ({s.verdict.verdict})</span>}
                </span>
              </li>
            ))}
            {conflicts.map((c) => (
              <li key={c.conflict.id} className="flex gap-2">
                <span className="mt-[7px] size-1.5 shrink-0 rounded-full bg-blocked" />
                <span>
                  Conflict in {state.units[c.at]?.title ?? c.at}: {firstSentence(c.conflict.description)}
                  {c.resolution && <span className="text-muted-foreground"> → {firstSentence(c.resolution.text)}</span>}
                </span>
              </li>
            ))}
            {rework.map((r) => (
              <li key={r.seq} className="flex gap-2">
                <span className="mt-[7px] size-1.5 shrink-0 rounded-full bg-failed" />
                <ReworkText className="min-w-0 flex-1" reason={r.reason} prefix={`Rework sent to ${state.units[r.to]?.title ?? r.to}: `} />
              </li>
            ))}
          </ul>
        </Disclosure>
      )}
      {state.runReportPath && (
        <Disclosure summary={<span className="font-medium">Full report</span>} testId="full-report">
          <FullReport projectId={projectId} />
        </Disclosure>
      )}
    </Section>
  )
}

/** One line on how the run ended (or where it is). */
function runOutcome(state: SutraState): string {
  const p = state.project
  if (p.statusReason) return firstSentence(p.statusReason, 160)
  if (p.status === 'ready') {
    const n = state.manifest?.items.length ?? 0
    return n ? `Delivered ${plural(n, 'deliverable')}.` : 'Delivered.'
  }
  if (p.status === 'failed') return 'The run failed.'
  return 'Still running.'
}

/** The engine's full run report, loaded when opened. */
function FullReport({ projectId }: { projectId: string }) {
  const [text, setText] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    getStore()
      .source.report(projectId)
      .then(
        (t) => live && setText(t),
        (e: unknown) => live && setError(errorText(e)),
      )
    return () => {
      live = false
    }
  }, [projectId])
  if (error) return <p className="text-failed">Couldn't load the report: {error}</p>
  if (text === null) return <p className="text-muted-foreground">Loading the report…</p>
  return <pre className="scrollbar-thin max-h-[60vh] overflow-auto font-sans text-[12.5px] leading-relaxed whitespace-pre-wrap">{text}</pre>
}
