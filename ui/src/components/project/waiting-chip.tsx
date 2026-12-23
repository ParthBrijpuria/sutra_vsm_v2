import { AnimatePresence, motion } from 'motion/react'
import { ArrowRight, CircleAlert, Hand } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { SutraState } from '@/model/state'
import { navigate } from '@/hooks/use-route'
import { designReady, getStore, pendingForUser } from '@/store/store'
import { plural } from '@/lib/format'

/** What the project is waiting on from the user, if anything. */
export function waitingOn(s: SutraState, id = s.project.id): { kind: 'failure' | 'held' | 'answer' | 'design' | 'approvals'; text: string; action: string; go: () => void } | null {
  if (pendingForUser(s) === 0) return null

  const failed = Object.values(s.units).find((u) => u.driverFailures.length > 0)
  if (failed) {
    const f = failed.driverFailures.at(-1)!
    return {
      kind: 'failure',
      text: `${f.role === 'leaf' ? 'The worker' : f.role.toUpperCase()} couldn't finish in ${failed.title}`,
      action: 'Review',
      go: () => {
        if (document.querySelector('[data-testid=intake]')) focusSoon('[data-testid=call-failure] button')
        else navigate({ name: 'project', projectId: id, unitId: failed.id, view: null })
      },
    }
  }
  const held = Object.values(s.units)
    .filter((u) => u.held)
    .sort((a, b) => a.held!.seq - b.held!.seq)[0]
  if (held) {
    return {
      kind: 'held',
      text: `${held.title} is waiting for your note`,
      action: 'Write',
      go: () => {
        navigate({ name: 'project', projectId: id, unitId: held.id, view: null })
        setTimeout(() => focusSoon(`[data-testid=held-${held.id}] textarea`), 250)
      },
    }
  }
  if (s.project.status === 'intake' && s.intake.questions.length > 0 && !s.intake.answers) {
    return { kind: 'answer', text: 'Waiting for your answer', action: 'Answer', go: () => focusSoon('[data-testid=intake-answers] textarea') }
  }
  if (s.project.status === 'intake' && designReady(s)) {
    return { kind: 'design', text: 'Waiting for you to approve the design', action: 'Review', go: () => focusSoon('[data-testid=design-decision] button:last-of-type') }
  }
  const n = s.approvalOrder.filter((a) => s.approvals[a].status === 'pending').length
  return {
    kind: 'approvals',
    text: `${plural(n, 'approval')} waiting for you`,
    action: 'Open',
    go: () => navigate({ name: 'project', projectId: id, unitId: null, view: 'approvals' }),
  }
}

function focusSoon(selector: string) {
  requestAnimationFrame(() => {
    const el = document.querySelector<HTMLElement>(selector)
    el?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    el?.focus({ preventScroll: true })
  })
}

/**
 * Sits on top of the scrubber. The stream has stopped because it needs you, so say so,
 * and offer the one click that gets you there (going back to live first if scrubbed back).
 */
export function WaitingChip({ head, projectId, replaying }: { head: SutraState; projectId: string; replaying: boolean }) {
  const found = waitingOn(head, projectId)
  // At the live end the design's own sticky Approve bar already says it; the chip would repeat it.
  const w = found?.kind === 'design' && !replaying ? null : found
  return (
    <AnimatePresence>
      {w && (
        <motion.div
          key={w.text}
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: 6 }}
          transition={{ duration: 0.2 }}
          className={cn(
            'pointer-events-auto mb-2 flex items-center gap-2 rounded-full border bg-panel/95 py-1 pr-1 pl-3 text-[12.5px] shadow-[0_8px_30px_-12px_rgb(0_0_0/0.3)] backdrop-blur',
            w.kind === 'failure' ? 'border-failed/40' : 'border-blocked/35',
          )}
          data-kind={w.kind}
          role="status"
          data-testid="waiting-chip"
        >
          {w.kind === 'failure' ? <CircleAlert className="size-3.5 text-failed" /> : <Hand className="size-3.5 text-blocked" />}
          <span className="font-medium">{w.text}</span>
          {replaying && <span className="text-muted-foreground">at the live end</span>}
          <button
            type="button"
            onClick={() => {
              if (replaying) getStore().setCursor(projectId, null)
              w.go()
            }}
            className="inline-flex h-6 items-center gap-1 rounded-full bg-foreground px-2.5 text-[12px] font-medium text-background transition-opacity hover:opacity-90"
          >
            {replaying ? 'Go live' : w.action} <ArrowRight className="size-3" />
          </button>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
