import { useMemo } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import type { Route } from '@/hooks/use-route'
import { navigate } from '@/hooks/use-route'
import { getStore, useProjectEntry, useProjectState } from '@/store/store'
import { OrgGraph } from '@/components/graph/org-graph'
import { Scrubber } from '@/components/graph/scrubber'
import { ProjectHeader } from './project-header'
import { RightRail } from './right-rail'
import { Banners } from './banners'
import { WaitingChip } from './waiting-chip'
import { IntakeView, showIntake } from '@/components/intake/intake-view'

export function ProjectView({ route }: { route: Extract<Route, { name: 'project' }> }) {
  const { projectId, unitId } = route
  const entry = useProjectEntry(projectId)
  const state = useProjectState(projectId)
  // Make sure the project is streaming (live mode subscribes on demand).
  useMemo(() => getStore().ensure(projectId), [projectId])

  const events = entry?.replayer.all ?? []
  const select = (id: string | null) =>
    navigate({ name: 'project', projectId, unitId: id, view: id ? null : route.view })

  if (!state || !entry) return null

  // Only an empty log means "nothing yet": scrubbing to 0 must keep the scrubber mounted.
  if (events.length === 0) {
    return (
      <div className="flex flex-1 items-center justify-center text-sm text-muted-foreground">
        {entry.backlogDone ? 'No events yet.' : 'Connecting…'}
      </div>
    )
  }

  const intake = showIntake(state)
  const highlight = state.project.status === 'failed' ? state.failure?.failed_unit_ids : undefined

  return (
    <div className="flex h-full min-h-0 flex-col">
      <ProjectHeader state={state} entry={entry} />
      <div className="flex min-h-0 flex-1">
        <div className="relative flex min-w-0 flex-1 flex-col">
          <AnimatePresence mode="wait" initial={false}>
            {intake ? (
              <motion.div
                key="intake"
                className="min-h-0 flex-1"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0, scale: 0.98 }}
                transition={{ duration: 0.25 }}
              >
                <IntakeView state={state} projectId={projectId} />
              </motion.div>
            ) : (
              <motion.div
                key="graph"
                className="relative min-h-0 flex-1"
                initial={{ opacity: 0, scale: 1.02 }}
                animate={{ opacity: 1, scale: 1 }}
                transition={{ duration: 0.4, ease: [0.2, 0.8, 0.2, 1] }}
              >
                <OrgGraph
                  state={state}
                  events={events}
                  selectedId={unitId}
                  onSelect={select}
                  highlight={highlight}
                />
                <Banners state={state} projectId={projectId} />
              </motion.div>
            )}
          </AnimatePresence>
          <div className="pointer-events-none absolute inset-x-0 bottom-0 flex flex-col items-center px-4 pb-3">
            <WaitingChip head={entry.replayer.head()} projectId={projectId} replaying={entry.cursor !== null} />
            <Scrubber
              className="pointer-events-auto w-full max-w-[760px]"
              events={events}
              cursor={entry.cursor}
              offline={entry.connection === 'closed'}
              onCursor={(n) => getStore().setCursor(projectId, n)}
            />
          </div>
        </div>
        <RightRail state={state} projectId={projectId} unitId={unitId} view={route.view} />
      </div>
    </div>
  )
}
