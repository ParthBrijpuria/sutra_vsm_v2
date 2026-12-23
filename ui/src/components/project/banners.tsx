import { AnimatePresence, motion } from 'motion/react'
import { CircleAlert, Clock, Pause, ShieldAlert } from 'lucide-react'
import type { SutraState } from '@/model/state'
import { navigate } from '@/hooks/use-route'
import { DELIVERED_UNFINISHED, TRIGGER_LABEL } from '@/model/labels'
import { clock } from '@/lib/format'
import { onePrefix } from '@/lib/short'
import { cn } from '@/lib/utils'
import { failureText } from './output'

interface Banner {
  key: string
  tone: 'bad' | 'warn' | 'info'
  icon: typeof Clock
  text: string
  action?: { label: string; view: string | null; unitId?: string | null }
}

/** Calm status strips over the graph: open signals, failure, rate limits, pause. */
export function Banners({ state, projectId }: { state: SutraState; projectId: string }) {
  const out: Banner[] = []
  const p = state.project
  if (p.status === 'failed') {
    out.push({
      key: 'failed',
      tone: 'bad',
      icon: CircleAlert,
      // Short first: the analysis's headline; the rest is on the Output tab.
      text: p.statusReason === DELIVERED_UNFINISHED ? DELIVERED_UNFINISHED : state.failure ? failureText(state.failure, '').headline : `The project failed${p.statusReason ? `: ${p.statusReason}` : ''}`,
      action: { label: p.statusReason === DELIVERED_UNFINISHED ? 'See the files' : 'See what to fix', view: 'output' },
    })
  }
  for (const sig of state.signals) {
    const a = sig.approvalId ? state.approvals[sig.approvalId] : null
    if (a?.status !== 'pending') continue
    out.push({
      key: `sig-${sig.id}`,
      tone: 'bad',
      icon: ShieldAlert,
      // Short first: the card's one-line title; the detail is in Approvals.
      text: a.title ? `${TRIGGER_LABEL[sig.trigger]}: ${a.title}` : `${TRIGGER_LABEL[sig.trigger]}: ${onePrefix(sig.detail)}`,
      action: { label: 'Decide', view: 'approvals' },
    })
  }
  if (p.rateLimit) {
    out.push({
      key: 'rate',
      tone: 'warn',
      icon: Clock,
      text: `Rate limited by the Claude CLI. Everything resumes automatically${p.rateLimit.resumeAt ? ` at ${clock(p.rateLimit.resumeAt)}` : ''}.`,
    })
  }
  if (p.paused && !p.cancelled) out.push({ key: 'paused', tone: 'warn', icon: Pause, text: 'Paused. Running agent calls finish; nothing new starts.' })
  // A failed project's banner already says how it ended; a second "cancelled" strip only repeats it.
  if (p.cancelled && p.status !== 'failed') out.push({ key: 'cancelled', tone: 'info', icon: CircleAlert, text: 'This project was cancelled. Completed work stays in the workspace.' })

  return (
    <div className="pointer-events-none absolute inset-x-0 top-0 flex flex-col items-center gap-2 p-3 lg:px-[200px]">
      <AnimatePresence initial={false}>
        {out.map((b) => (
          <motion.div
            key={b.key}
            layout
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            transition={{ duration: 0.2 }}
            className={cn(
              'pointer-events-auto flex max-w-[min(640px,100%)] items-center gap-2.5 rounded-xl border bg-panel/95 py-2 pr-2 pl-3 text-[12.5px] shadow-[0_8px_30px_-12px_rgb(0_0_0/0.25)] backdrop-blur',
              b.tone === 'bad' && 'border-failed/40',
              b.tone === 'warn' && 'border-blocked/40',
            )}
            role="status"
          >
            <b.icon className={cn('size-4 shrink-0', b.tone === 'bad' ? 'text-failed' : b.tone === 'warn' ? 'text-blocked' : 'text-muted-foreground')} />
            <span className="min-w-0 flex-1 truncate" title={b.text}>{b.text}</span>
            {b.action && (
              <button
                type="button"
                onClick={() => navigate({ name: 'project', projectId, unitId: b.action!.unitId ?? null, view: b.action!.view })}
                className="shrink-0 rounded-md px-2 py-1 text-[12px] font-medium transition-colors hover:bg-accent"
              >
                {b.action.label}
              </button>
            )}
          </motion.div>
        ))}
      </AnimatePresence>
    </div>
  )
}
