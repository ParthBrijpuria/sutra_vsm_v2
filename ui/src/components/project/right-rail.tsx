import { AnimatePresence, motion } from 'motion/react'
import type { SutraState } from '@/model/state'
import type { SutraEvent } from '@/model/events'
import { navigate, type Route } from '@/hooks/use-route'
import { RolePanel } from './role-panel'
import { cn } from '@/lib/utils'
import { UnitDetail } from './unit-detail'
import { ApprovalsPanel, heldUnits, pendingApprovals } from './approvals'
import { Timeline } from './timeline'
import { ChatThread, Composer } from './chat'
import { OutputPanel } from './output'

const TABS = [
  { key: null, label: 'Activity' },
  { key: 'approvals', label: 'Approvals' },
  { key: 'timeline', label: 'Timeline' },
  { key: 'output', label: 'Output' },
] as const

export type RailTab = (typeof TABS)[number]['key']

/**
 * The right panel (decision 17): a role → its role panel; a unit title → the unit panel;
 * You → Approvals; nothing selected → the project tabs.
 */
export function RightRail({
  state,
  events,
  projectId,
  route,
  at,
}: {
  state: SutraState
  events: readonly SutraEvent[]
  projectId: string
  route: Extract<Route, { name: 'project' }>
  at: string | null
}) {
  const { unitId, view } = route
  const unit = unitId ? state.units[unitId] : null
  const role = route.role && state.units[route.role.unit] ? route.role : null
  const tab = (TABS.find((t) => t.key === view)?.key ?? null) as RailTab
  const pending = pendingApprovals(state).length + heldUnits(state).length
  const keepAt = at && at !== state.project.rootUnitId ? at : null
  const go = (key: RailTab) => navigate({ name: 'project', projectId, unitId: null, view: key, at: keepAt })

  return (
    <aside
      // On a narrow screen only an opened unit or role shows, over the graph.
      className={cn('flex w-[400px] shrink-0 flex-col border-l bg-background', unit || role ? 'max-lg:absolute max-lg:inset-y-0 max-lg:right-0 max-lg:z-20 max-md:w-full' : 'max-lg:hidden')}
      data-testid="right-rail"
    >
      <AnimatePresence mode="wait" initial={false}>
        {role ? (
          <motion.div
            key={`r-${role.unit}-${role.role}`}
            className="flex min-h-0 flex-1 flex-col"
            initial={{ opacity: 0, x: 12 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: 12 }}
            transition={{ duration: 0.18 }}
          >
            <RolePanel
              state={state}
              events={events}
              unitId={role.unit}
              role={role.role}
              onClose={() => navigate({ name: 'project', projectId, unitId: null, view: null, at: keepAt })}
              onUnit={() => navigate({ name: 'project', projectId, unitId: role.unit, view: null, at: keepAt })}
            />
          </motion.div>
        ) : unit ? (
          <motion.div
            key={`u-${unit.id}`}
            className="flex min-h-0 flex-1 flex-col"
            initial={{ opacity: 0, x: 12 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: 12 }}
            transition={{ duration: 0.18 }}
          >
            <UnitDetail state={state} projectId={projectId} unit={unit} onClose={() => navigate({ name: 'project', projectId, unitId: null, view, at: keepAt })} />
          </motion.div>
        ) : (
          <motion.div key="tabs" className="flex min-h-0 flex-1 flex-col" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.15 }}>
            <nav className="flex h-11 shrink-0 items-end gap-4 border-b px-4" role="tablist">
              {TABS.map((t) => (
                <button
                  key={t.label}
                  role="tab"
                  aria-selected={tab === t.key}
                  onClick={() => go(t.key)}
                  className={cn(
                    'relative flex h-full items-center gap-1.5 text-[13px] transition-colors',
                    tab === t.key ? 'font-medium text-foreground' : 'text-muted-foreground hover:text-foreground',
                  )}
                >
                  {t.label}
                  {t.key === 'approvals' && pending > 0 && (
                    <span className="tabular rounded-full bg-blocked px-1.5 text-[10.5px] font-semibold text-white dark:text-black">{pending}</span>
                  )}
                  {tab === t.key && <motion.span layoutId="rail-tab" className="absolute inset-x-0 -bottom-px h-[1.5px] rounded-full bg-foreground" />}
                </button>
              ))}
            </nav>
            <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto">
              {tab === null && <ChatThread state={state} projectId={projectId} />}
              {tab === 'approvals' && <ApprovalsPanel state={state} projectId={projectId} />}
              {tab === 'timeline' && <Timeline state={state} projectId={projectId} />}
              {tab === 'output' && <OutputPanel state={state} projectId={projectId} />}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
      <Composer state={state} projectId={projectId} />
    </aside>
  )
}
