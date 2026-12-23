import { memo, useEffect, useState, type ReactNode } from 'react'
import { unitCode } from '@/model/unit-code'
import type { Node, NodeProps } from '@xyflow/react'
import { AnimatePresence, motion } from 'motion/react'
import { Hand, User } from 'lucide-react'
import type { Role } from '@/contracts/types'
import { FRESH_EVENTS, ROLE_INFO, ROLE_ORDER, ancestry, pendingCount, roleView, type RoleView, type Tone } from '@/model/vsm'
import type { ApprovalModel, SutraState } from '@/model/state'
import { FileChip } from '@/components/common/file-chip'
import { awaitsDecision } from '@/model/fold'
import { STATE_LABEL } from '@/model/labels'
import { cn } from '@/lib/utils'
import { SplitBadge } from '@/components/project/split-card'
import { setObserverUi } from '@/model/observer-ui'
import { STATE_COLOR } from '@/components/graph/colors'
import { useVsm } from './context'
import { CIRCLE } from './layout'
import { useFlash } from './effects'

export const TONE_COLOR: Record<Tone, string> = {
  neutral: 'var(--foreground)',
  info: 'var(--state-working)',
  good: 'var(--state-final)',
  bad: 'var(--state-failed)',
  warn: 'var(--state-blocked)',
  signal: 'var(--state-failed)',
  change: 'var(--state-delivered)',
}

type Sized = { w: number; h: number }
export type YouNodeT = Node<Sized, 'you'>
export type RoleNodeT = Node<Sized & { role: Role; worker?: boolean; enter?: boolean }, 'role'>
export type BandNodeT = Node<Sized & { enter?: boolean }, 'band'>
export type FrameNodeT = Node<Sized & { count: number; viable?: number; enter?: boolean }, 'frame'>
export type ChildNodeT = Node<Sized & { unitId: string; enter?: { dx: number; dy: number } | null }, 'child'>
export type EnvNodeT = Node<Sized, 'env'>

/** "Just finished" fades after a few seconds while following live; in replay the event window decides. */
function useFreshOutcome(v: RoleView, live: boolean) {
  const seq = v.outcome?.seq ?? null
  const [expired, setExpired] = useState<number | null>(null)
  useEffect(() => {
    if (seq === null || !live) return
    const t = setTimeout(() => setExpired(seq), 5000)
    return () => clearTimeout(t)
  }, [seq, live])
  if (v.status === 'finished' && live && expired === seq) return { ...v, status: 'idle' as const, outcome: null }
  return v
}

/** The intake preview is a plan, not activity: every role shows as idle. */
function planned(v: RoleView, preview: boolean): RoleView {
  return preview ? { ...v, status: 'idle', call: null, outcome: null, waitingFor: null, failed: false } : v
}

function elapsed(ms: number) {
  const s = Math.max(0, Math.round(ms / 1000))
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** A flash ring when a pulse arrives at this node. */
function Flash({ id, radius }: { id: string; radius: string }) {
  const flash = useFlash(id)
  return (
    <AnimatePresence>
      {flash && (
        <motion.div
          key={flash.key}
          aria-hidden
          className={cn('pointer-events-none absolute -inset-[3px] border-2', radius)}
          style={{ borderColor: TONE_COLOR[flash.tone] }}
          initial={{ opacity: 0.9, scale: 1 }}
          animate={{ opacity: 0, scale: flash.tone === 'signal' ? 1.1 : 1.04 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 1, ease: 'easeOut' }}
        />
      )}
    </AnimatePresence>
  )
}

function Glow({ on, color, radius }: { on: boolean; color: string; radius: string }) {
  return (
    <div
      aria-hidden
      className={cn('pointer-events-none absolute -inset-[5px] opacity-0 transition-opacity duration-500', radius, on && 'sutra-glow opacity-100')}
      style={{ ['--glow' as string]: color }}
    />
  )
}

/** The second line of a role node: what it is for, what it is doing, what it just did, or what it waits on. */
function RoleLine({ v, purpose, dormant }: { v: RoleView; purpose: string; dormant?: string }) {
  if (v.status === 'waiting')
    return (
      <span className="inline-flex min-w-0 items-center gap-1 rounded-full bg-blocked/15 px-1.5 py-px text-[11px] font-medium text-blocked">
        <Hand className="size-3 shrink-0" />
        <span className="truncate">Waiting on you: {v.waitingFor}</span>
      </span>
    )
  if (v.status === 'working' && v.call) return <span className="truncate text-[12px] text-foreground/90">{v.call.purpose}</span>
  if (v.status === 'finished' && v.outcome)
    return (
      <motion.span
        key={v.outcome.seq}
        initial={{ opacity: 0, y: 3 }}
        animate={{ opacity: 1, y: 0 }}
        className="inline-flex min-w-0 items-center rounded-full px-1.5 py-px text-[11px] font-medium"
        style={{ color: TONE_COLOR[v.outcome.tone], background: `color-mix(in oklch, ${TONE_COLOR[v.outcome.tone]} 12%, transparent)` }}
        data-testid="role-outcome"
      >
        <span className="truncate">{v.outcome.text}</span>
      </motion.span>
    )
  return <span className="truncate text-[11.5px] text-muted-foreground">{dormant ?? purpose}</span>
}

function StatusDot({ v }: { v: RoleView }) {
  const color = v.status === 'waiting' ? 'var(--state-blocked)' : v.status === 'working' ? 'var(--state-working)' : v.status === 'finished' && v.outcome ? TONE_COLOR[v.outcome.tone] : v.failed ? 'var(--state-failed)' : 'var(--faint)'
  return (
    <span className="relative flex size-2 shrink-0">
      {v.status === 'working' && <span className="sutra-dot-on absolute inset-0 rounded-full" style={{ background: color }} />}
      <span className="relative size-2 rounded-full" style={{ background: color, opacity: v.status === 'idle' ? 0.55 : 1 }} />
    </span>
  )
}

function Clickable({ label, onClick, children, className, disabled, testId, pressed }: { label: string; onClick: () => void; children: ReactNode; className?: string; disabled?: boolean; testId?: string; pressed?: boolean }) {
  return (
    <button
      type="button"
      aria-label={label}
      aria-pressed={pressed}
      disabled={disabled}
      onClick={onClick}
      data-testid={testId}
      className={cn('nodrag nopan block h-full w-full text-left outline-none focus-visible:ring-2 focus-visible:ring-ring/60 disabled:cursor-default', className)}
    >
      {children}
    </button>
  )
}

// ------------------------------------------------------------------ You

export const YouNode = memo(function YouNode({ data }: NodeProps<YouNodeT>) {
  const { state, onYou, preview } = useVsm()
  const pending = pendingCount(state)
  return (
    <div className="relative" style={{ width: data.w, height: data.h }}>
      <Flash id="you" radius="rounded-full" />
      <Clickable label={pending ? `You: ${pending} waiting on you` : 'You'} onClick={onYou} disabled={preview} testId="vsm-you" className="rounded-full">
        <div
          className={cn(
            'flex h-full items-center justify-center gap-2 rounded-full border bg-card px-4 shadow-xs transition-colors',
            pending > 0 && 'border-blocked/60 bg-blocked/8',
            !preview && 'hover:border-foreground/25',
          )}
        >
          <span className="flex size-6 items-center justify-center rounded-full bg-foreground text-background">
            <User className="size-3.5" />
          </span>
          <span className="text-[13.5px] font-semibold tracking-[-0.01em]">You</span>
          {pending > 0 && <span className="tabular rounded-full bg-blocked px-1.5 text-[10.5px] font-semibold text-white dark:text-black">{pending}</span>}
        </div>
      </Clickable>
    </div>
  )
})

// ------------------------------------------------------------------ roles (S5, S4, S3, S3*, and a leaf unit's Workers)

/** The five functions appear one after another when the unit becomes a viable system. */
function enterProps(on: boolean | undefined, role: Role) {
  // animate stays set after the entrance, so a quick next change can't freeze a node half-faded.
  return { initial: on ? { opacity: 0, scale: 0.86 } : false, animate: { opacity: 1, scale: 1 }, transition: { duration: 0.45, delay: 0.08 * ROLE_ORDER.indexOf(role), ease: [0.2, 0.8, 0.2, 1] as const } }
}

/** "about S1.2": a call this unit's function makes about another unit. */
function About({ state, at, unitId }: { state: SutraState; at: string; unitId: string | undefined }) {
  if (!unitId || unitId === at) return null
  return <span className="shrink-0 rounded-full bg-subtle px-1.5 py-px text-[10.5px] font-medium text-muted-foreground" data-testid="role-about">about {unitCode(state, unitId) ?? state.units[unitId]?.title ?? unitId}</span>
}

export const RoleNode = memo(function RoleNode({ data }: NodeProps<RoleNodeT>) {
  const { state, at, onRole, selectedRole, live, now, lastStep, preview } = useVsm()
  const v = useFreshOutcome(planned(roleView(state, at, data.role), preview), live)
  const info = ROLE_INFO[data.role]
  const step = v.call ? lastStep(v.call.callId) : null
  const glow = v.status === 'working'
  const selected = selectedRole === data.role
  if (data.worker) return <WorkerNode data={data} v={v} />
  return (
    <motion.div className="relative" style={{ width: data.w, height: data.h }} data-testid={`role-${data.role}`} data-status={v.status} {...enterProps(data.enter, data.role)}>
      <Glow on={glow} color="var(--state-working)" radius="rounded-[16px]" />
      <Flash id={data.role} radius="rounded-[14px]" />
      <Clickable label={`${info.name} (${info.code}): ${v.status}`} onClick={() => onRole(data.role)} disabled={preview} pressed={selected} className="rounded-xl">
        <div
          className={cn(
            'flex h-full flex-col justify-center gap-1 rounded-xl border bg-card px-3.5 shadow-xs transition-[border-color,box-shadow,opacity] duration-300',
            v.status === 'idle' && 'opacity-[0.78]',
            v.status === 'waiting' && 'border-blocked/70',
            selected && 'ring-2 ring-foreground/70 ring-offset-2 ring-offset-background',
            !preview && 'hover:border-foreground/25',
          )}
        >
          <div className="flex items-center gap-2">
            <StatusDot v={v} />
            <span className="text-[13.5px] font-semibold tracking-[-0.01em]">{info.name}</span>
            <span className="font-mono text-[10.5px] text-faint">{info.code}</span>
            {v.status === 'working' && <About state={state} at={at} unitId={v.call?.aboutUnitId} />}
            {v.status === 'working' && v.call && (
              <span className="tabular ml-auto text-[11px] text-muted-foreground">
                {elapsed(now - Date.parse(v.call.startedTs))}
                <span className="ml-1.5 text-faint">{v.call.model}</span>
              </span>
            )}
          </div>
          <div className="flex min-w-0 pl-4">
            <RoleLine v={v} purpose={info.purpose} />
          </div>
          {step && v.status === 'working' && (
            <div
              className={cn('flex min-w-0 items-baseline gap-1.5 pl-4 font-mono text-[10.5px] text-muted-foreground', step.ok === false && 'text-[var(--state-failed)]')}
              data-testid="role-step"
              data-kind={step.kind}
              title={step.summary}
            >
              <span className="text-faint" aria-hidden>{step.kind === 'text' ? '“' : step.kind === 'result' ? (step.ok === false ? '✗' : '↳') : '›'}</span>
              <span className="min-w-0 truncate">{step.summary}</span>
              <span className="tabular ml-auto shrink-0 text-faint">{elapsed(now - Date.parse(step.ts))}</span>
            </div>
          )}
        </div>
      </Clickable>
    </motion.div>
  )
})

/**
 * A worker's own node: its work, its contract, the brief from its parent,
 * and no functions of its own until its split is approved.
 */
function WorkerNode({ data, v }: { data: RoleNodeT['data']; v: RoleView }) {
  const { state, at, onRole, selectedRole, now, lastStep, preview } = useVsm()
  const u = state.units[at]
  const step = v.call ? lastStep(v.call.callId) : null
  const brief = u?.policy?.scope?.trim()
  const byOther = v.call && v.call.role !== 'leaf' ? ROLE_INFO[v.call.role] : null
  return (
    <div className="relative" style={{ width: data.w, height: data.h }} data-testid="role-leaf" data-worker data-status={v.status}>
      <Glow on={v.status === 'working'} color="var(--state-working)" radius="rounded-[16px]" />
      <Flash id="leaf" radius="rounded-[14px]" />
      <Clickable label={`Worker: ${v.status}`} onClick={() => onRole('leaf')} disabled={preview} pressed={selectedRole === 'leaf'} className="rounded-xl">
        <div
          className={cn(
            'flex h-full flex-col justify-center gap-1 rounded-xl border bg-card px-4 shadow-xs transition-[border-color,box-shadow] duration-300',
            v.status === 'waiting' && 'border-blocked/70',
            selectedRole === 'leaf' && 'ring-2 ring-foreground/70 ring-offset-2 ring-offset-background',
            !preview && 'hover:border-foreground/25',
          )}
        >
          <div className="flex items-center gap-2">
            <StatusDot v={v} />
            <span className="text-[13.5px] font-semibold tracking-[-0.01em]">Worker</span>
            <span className="font-mono text-[10.5px] text-faint">S1</span>
            {byOther && v.status === 'working' && <span className="font-mono text-[10.5px] text-muted-foreground">{byOther.code} {byOther.name}</span>}
            {v.status === 'working' && v.call && (
              <span className="tabular ml-auto text-[11px] text-muted-foreground">
                {elapsed(now - Date.parse(v.call.startedTs))}
                <span className="ml-1.5 text-faint">{v.call.model}</span>
              </span>
            )}
          </div>
          <div className="flex min-w-0 pl-4">
            <RoleLine v={v} purpose="A worker. It gets its own S2–S5 only if it splits." />
          </div>
          {step && v.status === 'working' && (
            <div className="flex min-w-0 items-baseline gap-1.5 pl-4 font-mono text-[10.5px] text-muted-foreground" data-testid="role-step" title={step.summary}>
              <span className="text-faint" aria-hidden>›</span>
              <span className="min-w-0 truncate">{step.summary}</span>
            </div>
          )}
          {u?.contract?.goal && (
            <div className="truncate pl-4 text-[11.5px] text-muted-foreground" title={u.contract.goal}>
              <span className="font-medium text-foreground/80">Contract</span> · {u.contract.goal}
            </div>
          )}
          {brief && (
            <div className="truncate pl-4 text-[11.5px] text-muted-foreground" title={brief}>
              <span className="font-medium text-foreground/80">Brief from the parent (S5)</span> · {brief}
            </div>
          )}
        </div>
      </Clickable>
    </div>
  )
}

// ------------------------------------------------------------------ the Coordinator band

export const BandNode = memo(function BandNode({ data }: NodeProps<BandNodeT>) {
  const { state, at, onRole, selectedRole, live, preview } = useVsm()
  const v = useFreshOutcome(planned(roleView(state, at, 's2'), preview), live)
  const info = ROLE_INFO.s2
  const board = (state.boards[at] ?? []).filter((d) => d.supersededSeq === null).length
  const conflicts = Object.values(state.conflicts).filter((c) => c.at === at)
  const open = conflicts.filter((c) => !c.resolution).length
  return (
    <motion.div className="relative" style={{ width: data.w, height: data.h }} data-testid="role-s2" data-status={v.dormant ? 'dormant' : v.status} {...enterProps(data.enter, 's2')}>
      <Glow on={v.status === 'working'} color="var(--state-working)" radius="rounded-[16px]" />
      <Flash id="s2" radius="rounded-[14px]" />
      <Clickable label={`${info.name} (${info.code}): ${v.dormant ? 'nothing to coordinate' : v.status}`} onClick={() => onRole('s2')} disabled={preview} pressed={selectedRole === 's2'} className="rounded-xl">
        <div
          className={cn(
            'flex h-full items-center gap-3 rounded-xl border bg-card px-4 shadow-xs transition-opacity duration-300',
            v.dormant && 'border-dashed bg-background text-muted-foreground shadow-none [&>*]:opacity-60',
            selectedRole === 's2' && 'ring-2 ring-foreground/70 ring-offset-2 ring-offset-background',
            !preview && 'hover:border-foreground/25',
          )}
        >
          <StatusDot v={v} />
          <span className="text-[13.5px] font-semibold tracking-[-0.01em]">{info.name}</span>
          <span className="font-mono text-[10.5px] text-faint">{info.code}</span>
          <div className="flex min-w-0 flex-1">
            <RoleLine v={v} purpose={info.purpose} dormant={v.dormant ? 'nothing to coordinate' : undefined} />
          </div>
          {!v.dormant && (board > 0 || conflicts.length > 0) && (
            <span className="tabular shrink-0 text-[11px] text-muted-foreground">
              {board > 0 && `${board} on the board`}
              {board > 0 && conflicts.length > 0 && ' · '}
              {conflicts.length > 0 && (open ? <span className="text-blocked">{open} conflict open</span> : `${conflicts.length} conflict${conflicts.length === 1 ? '' : 's'} settled`)}
            </span>
          )}
        </div>
      </Clickable>
    </motion.div>
  )
})

// ------------------------------------------------------------------ the Workers frame and the Environment strip

/** "2 workers", or "3 units, 1 split further" once some have split. */
export function workersLabel(count: number, viable: number): string {
  if (!count) return 'this unit does the work itself'
  if (!viable) return `${count} ${count === 1 ? 'worker' : 'workers'}`
  return `${count} ${count === 1 ? 'unit' : 'units'}, ${viable} split further`
}

export const FrameNode = memo(function FrameNode({ data }: NodeProps<FrameNodeT>) {
  return (
    <div className={cn('flex flex-col justify-end rounded-2xl border border-dashed bg-subtle/40', data.enter && 'sutra-fade-in')} style={{ width: data.w, height: data.h }}>
      <div className="flex items-baseline gap-2 px-4 pb-3">
        <span className="text-[12px] font-semibold">Workers</span>
        <span className="font-mono text-[10.5px] text-faint">S1</span>
        <span className="text-[11.5px] text-muted-foreground">{workersLabel(data.count, data.viable ?? 0)}</span>
      </div>
    </div>
  )
})

/** What a permission asked to do outside, briefly: the URL's host and path, the command, or the title. */
function actionTarget(a: ApprovalModel): string {
  const i = a.toolInput ?? {}
  const url = typeof i.url === 'string' ? i.url : null
  if (url) {
    try {
      const u = new URL(url)
      return `${u.host}${u.pathname === '/' ? '' : u.pathname}`
    } catch {
      return url
    }
  }
  if (typeof i.command === 'string') return i.command
  return a.title
}

/** The unit's latest output files and the outbound actions asked for in its part of the tree (decision 13). */
export function envItems(s: SutraState, at: string) {
  const u = s.units[at]
  // The root's own files are the deliverables once the manifest is written.
  const files =
    u?.submissions.at(-1)?.paths ??
    (at === s.project.rootUnitId ? (s.manifest?.items ?? []).map((d) => d.entry_point).filter(Boolean) : [])
  const inside = (id: string | null) => !!id && ancestry(s, id).includes(at)
  const actions = Object.values(s.approvals)
    .filter((a) => a.kind === 'permission' && (inside(a.unitId) || (!a.unitId && at === s.project.rootUnitId)))
    .sort((a, b) => b.requestedSeq - a.requestedSeq)
  return { files, actions }
}

const MAX_ENV = 4

export const EnvNode = memo(function EnvNode({ data }: NodeProps<EnvNodeT>) {
  const { state, at, preview } = useVsm()
  const { files, actions } = preview ? { files: [], actions: [] } : envItems(state, at)
  const empty = files.length === 0 && actions.length === 0
  const more = Math.max(0, files.length - MAX_ENV) + Math.max(0, actions.length - MAX_ENV)
  return (
    <div
      className="flex items-center gap-2 overflow-hidden rounded-xl border border-dashed px-4 text-[11.5px] text-faint"
      style={{ width: data.w, height: data.h }}
      data-testid="vsm-env"
    >
      <span className="shrink-0 font-medium text-muted-foreground">Environment</span>
      {empty && <span className="truncate">{preview ? 'output files and outbound actions' : 'no output files or outbound actions yet'}</span>}
      {files.slice(0, MAX_ENV).map((p) => (
        <span key={p} className="nodrag nopan flex min-w-0 max-w-[220px] shrink" data-testid="env-file">
          <FileChip projectId={state.project.id} path={p} unitId={at} className="max-w-full min-w-0" />
        </span>
      ))}
      {actions.slice(0, MAX_ENV).map((a) => {
        const st = a.status === 'pending' ? 'waiting on you' : a.status === 'approved' ? 'allowed' : 'denied'
        const color = a.status === 'pending' ? 'var(--state-blocked)' : a.status === 'approved' ? 'var(--state-final)' : 'var(--state-failed)'
        return (
          <span
            key={a.id}
            className="inline-flex min-w-0 shrink items-center gap-1.5 rounded-md border bg-card px-1.5 py-px text-[11px] text-muted-foreground"
            title={`${a.toolName ?? 'Action'}: ${actionTarget(a)} (${st}${a.unitId ? `, ${state.units[a.unitId]?.title ?? a.unitId}` : ''})`}
            data-testid="env-action"
            data-status={a.status}
          >
            <span className="size-1.5 shrink-0 rounded-full" style={{ background: color }} aria-hidden />
            <span className="shrink-0 font-medium text-foreground/80">{a.toolName ?? 'Action'}</span>
            <span className="min-w-0 truncate font-mono text-[10.5px]">{actionTarget(a)}</span>
            <span className="shrink-0" style={{ color }}>{st}</span>
          </span>
        )
      })}
      {more > 0 && <span className="shrink-0">+{more} more</span>}
    </div>
  )
})

// ------------------------------------------------------------------ a child unit, as a circle with its role lights

export const ChildNode = memo(function ChildNode({ data }: NodeProps<ChildNodeT>) {
  const { state, onChild, highlight, preview } = useVsm()
  const u = state.units[data.unitId]
  if (!u) return null
  // A viable unit shows a light per function; a worker has only its work, so one light.
  const viable = u.kind === 'viable'
  const views = (viable ? ROLE_ORDER : (['leaf'] as Role[])).map((r) => planned(roleView(state, u.id, r), preview))
  const freshlyViable = viable && !preview && u.viableSeq !== null && state.lastSeq - u.viableSeq <= FRESH_EVENTS
  const working = views.some((v) => v.status === 'working')
  const waiting = views.some((v) => v.status === 'waiting')
  const failed = u.failed || highlight.has(u.id)
  const color = failed ? 'var(--state-failed)' : waiting ? 'var(--state-blocked)' : STATE_COLOR[u.state]
  const below = u.children.length
  const code = unitCode(state, u.id)
  const stateText = preview ? 'Planned' : failed ? 'Failed' : u.cancelled ? 'Cancelled' : u.held ? 'Needs your note' : waiting ? 'Waiting on you' : u.blockedOn ? 'Waiting for another unit' : awaitsDecision(u) ? 'Waiting for a decision' : STATE_LABEL[u.state]
  return (
    <motion.div
      className="relative flex flex-col items-center"
      style={{ width: data.w, height: data.h }}
      data-testid={`unit-${u.id}`}
      data-state={u.state}
      data-enter={data.enter ? 'grow' : undefined}
      // A new unit grows out of where it came from (the Workers node, on a split).
      initial={data.enter ? { x: data.enter.dx, y: data.enter.dy, scale: 0.3, opacity: 0 } : false}
      animate={{ x: 0, y: 0, scale: 1, opacity: 1 }}
      transition={{ type: 'spring', stiffness: 170, damping: 22, mass: 0.9 }}
    >
      <Clickable label={`Open ${code ? `${code} ` : ''}${u.title}`} onClick={() => onChild(u.id)} disabled={preview} className="flex !h-auto !w-auto justify-center rounded-full">
        <div className="relative rounded-full" style={{ width: CIRCLE, height: CIRCLE }}>
          <Glow on={working} color="var(--state-working)" radius="rounded-full" />
          <Flash id={`child:${u.id}`} radius="rounded-full" />
          <motion.div
            initial={false}
            className={cn('flex h-full w-full flex-col items-center justify-center gap-1 rounded-full border-2 bg-card px-3 text-center shadow-xs transition-colors', !preview && 'hover:bg-subtle')}
            style={{ borderColor: `color-mix(in oklch, ${color} 70%, transparent)`, opacity: u.cancelled ? 0.55 : 1 }}
          >
            {code && <span className="text-[10.5px] leading-none font-semibold text-muted-foreground" data-testid="unit-code">{code}</span>}
            <span className="line-clamp-2 text-[12.5px] leading-tight font-semibold tracking-[-0.01em]">{u.title}</span>
            <span className="text-[10.5px] font-medium" style={{ color }}>
              {stateText}
            </span>
            {viable ? (
              <motion.span key="lights" initial={freshlyViable ? { opacity: 0, scale: 0.4 } : false} animate={{ opacity: 1, scale: 1 }} transition={{ duration: 0.4 }}>
                <RoleLights views={views} />
              </motion.span>
            ) : (
              <RoleLights views={views} />
            )}
          </motion.div>
          {waiting && <span className="absolute -top-0.5 -right-0.5 flex size-5 items-center justify-center rounded-full bg-blocked text-white dark:text-black"><Hand className="size-3" /></span>}
        </div>
      </Clickable>
      {!preview && <SplitBadge state={state} unitId={u.id} onOpen={() => setObserverUi(state.project.id, { splitCard: u.id })} className="mt-1" />}
      <div className="mt-1 h-4 text-[11px] leading-4 text-muted-foreground">{below > 0 ? `${below} ${below === 1 ? 'unit' : 'units'} inside` : viable ? 'splitting' : ''}</div>
    </motion.div>
  )
})

/** One light per role, top to bottom of the stack: Policy, Strategist, Manager, Auditor, Coordinator, Workers. */
export function RoleLights({ views }: { views: RoleView[] }) {
  return (
    <span className="mt-1 flex items-center gap-1" aria-hidden>
      {views.map((v) => {
        // Active is bright with a halo, just finished takes its outcome's colour (or warm amber),
        // idle stays quiet but visible at a normal zoom.
        const color =
          v.status === 'working'
            ? 'var(--state-working)'
            : v.status === 'waiting'
              ? 'var(--state-blocked)'
              : v.status === 'finished'
                ? v.outcome
                  ? TONE_COLOR[v.outcome.tone]
                  : 'var(--state-blocked)'
                : 'var(--muted-foreground)'
        const lit = v.status !== 'idle' && !v.dormant
        return (
          <span
            key={v.role}
            title={`${ROLE_INFO[v.role].name}: ${v.status}`}
            className={cn('size-[7px] rounded-full', v.status === 'working' && 'sutra-dot-on')}
            style={{
              background: color,
              opacity: lit ? 1 : v.dormant ? 0.22 : 0.42,
              boxShadow: v.status === 'working' || v.status === 'waiting' ? `0 0 0 2px color-mix(in oklch, ${color} 28%, transparent)` : undefined,
            }}
            data-role={v.role}
            data-status={v.status}
          />
        )
      })}
    </span>
  )
}

export const nodeTypes = { you: YouNode, role: RoleNode, band: BandNode, frame: FrameNode, child: ChildNode, env: EnvNode }
