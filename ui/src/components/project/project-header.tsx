import { useState } from 'react'
import { projectTitle } from '@/lib/format'
import { ChevronLeft, FastForward, MoreHorizontal, Pause, Play, RotateCcw, Square } from 'lucide-react'
import type { SutraState } from '@/model/state'
import type { ProjectEntry } from '@/store/store'
import { getStore, useStore } from '@/store/store'
import { PROJECT_STATUS_LABEL } from '@/model/labels'
import { money, over, pct } from '@/lib/format'
import { cn } from '@/lib/utils'
import { navigate } from '@/hooks/use-route'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { ConfirmDialog } from '@/components/common/confirm-dialog'
import { isMock } from '@/source/types'
import { restartProject } from '@/components/shell/playback'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'

export const STATUS_STYLE: Record<string, string> = {
  intake: 'text-muted-foreground bg-subtle',
  running: 'text-working bg-working/10',
  ready: 'text-final bg-final/10',
  failed: 'text-failed bg-failed/10',
}

export function StatusPill({ status, paused, className }: { status: SutraState['project']['status']; paused?: boolean; className?: string }) {
  return (
    <span
      className={cn(
        'inline-flex h-5 items-center gap-1.5 rounded-full px-2 text-[11.5px] font-medium',
        paused ? 'bg-blocked/12 text-blocked' : STATUS_STYLE[status],
        className,
      )}
    >
      <span className="size-1.5 rounded-full bg-current" />
      {paused ? 'Paused' : PROJECT_STATUS_LABEL[status]}
    </span>
  )
}

export function ProjectHeader({ state, entry }: { state: SutraState; entry: ProjectEntry }) {
  const p = state.project
  const root = p.rootUnitId ? state.units[p.rootUnitId] : null
  const total = root ? root.budget.allocated.cost_usd : p.budget.cost_usd
  const spent = state.totals.spent.cost_usd
  const past = over(spent, total)
  const used = past ? 1 : total > 0 ? spent / total : 0
  const [confirm, setConfirm] = useState(false)
  const mock = useStore((s) => (isMock(s.source) ? s.source : null))
  const playback = useStore((s) => (isMock(s.source) ? s.source.playback(p.id) : null), [p.id])
  const running = p.status === 'running' || p.status === 'intake'
  const ended = p.cancelled || p.status === 'failed'
  const control = (action: 'pause' | 'resume' | 'cancel') => void getStore().source.control(p.id, { action })

  return (
    <header className="flex h-12 shrink-0 items-center gap-3 border-b px-4 max-md:gap-2 max-md:px-2">
      <Button variant="ghost" size="icon-sm" className="md:hidden" onClick={() => navigate({ name: 'home' })} aria-label="All projects">
        <ChevronLeft />
      </Button>
      <div className="flex min-w-0 items-center gap-2.5">
        <h1 className="truncate text-[14px] font-semibold tracking-[-0.01em]" title={p.goal}>
          {projectTitle(p.name || p.goal)}
        </h1>
        <StatusPill status={p.status} paused={p.paused} />
        {entry.cursor !== null && (
          <span className="rounded-full bg-working/10 px-2 py-0.5 text-[11px] font-medium text-working">Replaying</span>
        )}
      </div>

      <Tooltip>
        <TooltipTrigger asChild>
          <div className="ml-2 hidden items-center gap-2 md:flex">
            <div className="h-1 w-20 overflow-hidden rounded-full bg-subtle">
              <div
                className="h-full rounded-full transition-[width] duration-500"
                style={{ width: pct(used), background: used > 0.9 ? 'var(--state-failed)' : 'var(--foreground)', opacity: used > 0.9 ? 1 : 0.5 }}
              />
            </div>
            <span className="tabular whitespace-nowrap text-[11.5px] text-muted-foreground">
              {money(spent)} <span className="text-faint">of {money(total)}</span>
              {past && <span className="ml-1.5 text-failed">{past}</span>}
            </span>
          </div>
        </TooltipTrigger>
        <TooltipContent>Spent across the organisation, of the root's budget bundle</TooltipContent>
      </Tooltip>

      <div className="ml-auto flex items-center gap-1.5">
        {mock && playback && (
          <div className="mr-1 flex items-center gap-1 text-[11.5px] text-muted-foreground">
            {playback.waitingFor && (
              <span className="mr-1 rounded-full bg-blocked/12 px-2 py-0.5 font-medium text-blocked">Waiting for you</span>
            )}
            <span className="tabular hidden whitespace-nowrap xl:inline">
              Recording {playback.emitted}/{playback.total}
            </span>
          </div>
        )}
        {running && !ended && (
          <Button variant="outline" size="sm" onClick={() => control(p.paused ? 'resume' : 'pause')}>
            {p.paused ? <Play /> : <Pause />}
            {p.paused ? 'Resume' : 'Pause'}
          </Button>
        )}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon-sm" aria-label="More">
              <MoreHorizontal />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-56">
            {mock && (
              <>
                <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">Recording</DropdownMenuLabel>
                <DropdownMenuItem onSelect={() => mock.skipToEnd(p.id)}>
                  <FastForward /> Skip to the end
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => restartProject(p.id)}>
                  <RotateCcw /> Play from the start
                </DropdownMenuItem>
                <DropdownMenuSeparator />
              </>
            )}
            <DropdownMenuItem variant="destructive" disabled={ended || p.status === 'ready'} onSelect={() => setConfirm(true)}>
              <Square /> Cancel project
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title="Cancel this project?"
        description="Every unit stops and agent sessions end. Completed work stays in the workspace."
        confirmLabel="Cancel project"
        destructive
        onConfirm={() => control('cancel')}
      />
    </header>
  )
}
