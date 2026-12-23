import { cn } from '@/lib/utils'
import { useEffect, useMemo, useRef } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import type { Route } from '@/hooks/use-route'
import { navigate } from '@/hooks/use-route'
import { getStore, useProjectEntry, useProjectState } from '@/store/store'
import type { Role } from '@/contracts/types'
import type { SutraState } from '@/model/state'
import { VsmView } from '@/components/vsm/lazy'
import { Crumbs, Intro, TopBar, useIntro } from '@/components/vsm/chrome'
import { MiniMap } from '@/components/vsm/minimap'
import { Scrubber } from '@/components/graph/scrubber'
import { scrubberMarks, subtreeOf, type Mark } from '@/model/marks'
import { actingUnitOf } from '@/model/vsm'
import { ProjectHeader } from './project-header'
import { RightRail } from './right-rail'
import { Banners } from './banners'
import { WaitingChip } from './waiting-chip'
import { IntakeView, showIntake } from '@/components/intake/intake-view'
import { setObserverUi, useObserverUi } from '@/model/observer-ui'
import { FlowCanvas, ModeSwitch } from '@/components/flow/flow-canvas'
import { CodeStepCard, selectStep } from '@/components/flow/flow-view'
import { AskDock } from '@/components/flow/ask'
import { useFlow } from '@/components/flow/use-flow'
import { unitLabel } from '@/model/unit-code'
import { projectTitle } from '@/lib/format'
import { SplitDialog, SplitBadge } from './split-card'
import type { FlowStep } from '@/source/types'

export function ProjectView({ route }: { route: Extract<Route, { name: 'project' }> }) {
  const { projectId } = route
  const entry = useProjectEntry(projectId)
  const state = useProjectState(projectId)
  // The browser tab names the project (cleaned for display, as in the header and sidebar).
  const tabTitle = state ? projectTitle(state.project.name || state.project.goal) : ''
  useEffect(() => {
    if (!tabTitle) return
    document.title = `${tabTitle} · Sutra`
    return () => {
      document.title = 'Sutra'
    }
  }, [tabTitle])
  // Make sure the project is streaming (live mode subscribes on demand).
  useMemo(() => getStore().ensure(projectId), [projectId])

  const events = entry?.replayer.all ?? []
  const intro = useIntro()
  const at = state ? diagramUnit(state, entry?.replayer.head() ?? null, route) : null
  const go = (r: Partial<Extract<Route, { name: 'project' }>>) =>
    navigate({ name: 'project', projectId, unitId: null, view: null, at: at === state?.project.rootUnitId ? null : at, role: null, ...r })
  const onRole = (role: Role) =>
    route.role?.unit === at && route.role.role === role ? go({ view: route.view }) : go({ role: { unit: at!, role } })
  const onChild = (id: string) => go({ at: id, view: route.view })
  const onAt = (id: string) => go({ at: id === state?.project.rootUnitId ? null : id, view: route.view })
  // Drilling in grows the new diagram from the middle; going up shrinks it into place.
  const depth = at && state ? (state.units[at]?.depth ?? 0) : 0
  const prevDepth = useRef(depth)
  const zoomFrom = depth > prevDepth.current ? 0.92 : depth < prevDepth.current ? 1.06 : 1
  useEffect(() => {
    prevDepth.current = depth
  }, [depth])
  const reduce = useReducedMotion()
  const ui = useObserverUi(projectId)
  const flowMode = ui.mode === 'flow'
  const { flow, error: flowError, refresh: refreshFlow } = useFlow(projectId, at, flowMode && !!at)
  // In Flow the side panel hides unless something is opened in it (a call, a unit, a view) or asked for.
  const railShown = !flowMode || (!!state && showIntake(state)) || ui.panel || !!route.role || !!route.unitId || !!route.view
  const togglePanel = () => {
    if (railShown) {
      setObserverUi(projectId, { panel: false })
      if (route.role || route.unitId || route.view) go({})
    } else setObserverUi(projectId, { panel: true })
  }
  const codeStep = flowMode && flow && ui.selected ? (flow.steps.find((s) => s.step_id === ui.selected && s.kind === 'code') ?? null) : null
  const onStep = (s: FlowStep) => {
    if (ui.selected === s.step_id && s.kind === 'code') return selectStep(projectId, null)
    selectStep(projectId, s)
    // The Flow stays at its level: the call opens in the rail, the canvas doesn't follow it down.
    if (s.kind === 'call' && s.unit_id && s.role) go({ role: { unit: s.unit_id, role: s.role }, at })
  }
  const onUnit = (id: string) => go({ unitId: id })
  const onYou = () => go({ view: 'approvals' })
  const head = entry?.replayer.head() ?? null
  // The event list grows in place, so its length is the key (head is rebuilt from it).
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const marks = useMemo(() => scrubberMarks(events, head), [events, events.length])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const focus = useMemo(() => subtreeOf(head, at), [at, events.length])
  // A clicked mark: the cursor has jumped there; open the diagram where it happened and select its node.
  const onMark = (m: Mark) => {
    const root = state?.project.rootUnitId ?? head?.project.rootUnitId
    const t = m.target
    const atOf = (id: string | null | undefined) => (!id || id === root ? null : id)
    if (t.kind === 'role') navigate({ name: 'project', projectId, unitId: null, view: null, at: null, role: { unit: t.unit, role: t.role } })
    else if (t.kind === 'unit') navigate({ name: 'project', projectId, unitId: t.unit, view: null, at: atOf(head?.units[t.unit]?.parentId), role: null })
    else navigate({ name: 'project', projectId, unitId: null, view: 'approvals', at: atOf(t.unit), role: null })
  }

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
  const highlightSet = new Set(highlight ?? [])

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
                {at && (
                  <motion.div
                    key={at}
                    className="absolute inset-0"
                    initial={reduce ? false : { opacity: 0, scale: zoomFrom }}
                    animate={{ opacity: 1, scale: 1 }}
                    transition={{ duration: 0.32, ease: [0.2, 0.8, 0.2, 1] }}
                  >
                  {flowMode ? (
                    <>
                      <FlowCanvas
                        flow={flow}
                        error={flowError}
                        state={state}
                        at={at}
                        events={events}
                        projectId={projectId}
                        crumbs={<Crumbs state={state} at={at} onAt={onAt} />}
                        panelOpen={railShown}
                        onPanel={togglePanel}
                        title={
                          <button type="button" className="min-w-0 truncate rounded-md px-2 py-1 text-[13px] font-semibold tracking-[-0.01em] hover:bg-accent" onClick={() => onUnit(at)}>
                            {unitLabel(state, at)}
                          </button>
                        }
                        onStep={onStep}
                        onDrill={onChild}
                        onRefresh={refreshFlow}
                      />
                      {codeStep && (
                        <div className="absolute top-24 right-3 z-20 w-[340px] max-w-[calc(100%-24px)]">
                          <CodeStepCard step={codeStep} state={state} events={events} onClose={() => selectStep(projectId, null)} />
                        </div>
                      )}
                    </>
                  ) : (
                  <VsmView
                    state={state}
                    events={events}
                    at={at}
                    selectedRole={route.role && actingUnitOf(state, route.role.unit, route.role.role) === at ? route.role.role : null}
                    onRole={onRole}
                    onChild={onChild}
                    onYou={onYou}
                    highlight={highlight}
                    live={entry.cursor === null}
                    receivedAt={entry.receivedAt}
                  >
                    <TopBar
                      state={state}
                      at={at}
                      onUnit={onUnit}
                      onHelp={intro.show}
                      crumbs={<Crumbs state={state} at={at} onAt={onAt} />}
                      extra={
                        <>
                          <ModeSwitch projectId={projectId} className="ml-1" />
                          <SplitBadge full state={state} unitId={at} onOpen={() => setObserverUi(projectId, { splitCard: at })} />
                        </>
                      }
                    />
                    <MiniMap state={state} at={at} onAt={onAt} highlight={highlightSet} />
                  </VsmView>
                  )}
                  </motion.div>
                )}
                <Intro open={intro.open} onClose={intro.close} />
                {!flowMode && <Banners state={state} projectId={projectId} />}
              </motion.div>
            )}
          </AnimatePresence>
          <div
            className={cn(
              'pointer-events-none flex flex-col items-center gap-2 px-4 pb-3',
              intake ? 'shrink-0 pt-3' : 'absolute inset-x-0 bottom-0 z-20',
              !intake && flowMode && 'bg-gradient-to-t from-background via-background/85 to-transparent pt-8',
            )}
          >
            {!intake && flowMode && flow && <AskDock projectId={projectId} steps={flow.steps} selected={ui.selected} />}
            <WaitingChip head={entry.replayer.head()} projectId={projectId} replaying={entry.cursor !== null} />
            <Scrubber
              className="pointer-events-auto w-full max-w-[760px]"
              events={events}
              cursor={entry.cursor}
              offline={entry.connection === 'closed'}
              onCursor={(n) => getStore().setCursor(projectId, n)}
              marks={marks}
              focus={focus}
              onMark={onMark}
            />
          </div>
        </div>
        {railShown && <RightRail state={state} events={events} projectId={projectId} route={route} at={at} />}
        <SplitDialog state={state} unitId={ui.splitCard} onClose={() => setObserverUi(projectId, { splitCard: null })} />
      </div>
    </div>
  )
}

/**
 * The unit whose diagram fills the canvas: the route's `at`, else the root. A unit opened in the
 * panel without `at` shows where it sits (its parent's diagram); a role, the unit whose functions act
 * for it (a worker's Auditor is its parent's). While scrubbing back to before the unit existed, its
 * nearest ancestor that did.
 */
function diagramUnit(s: SutraState, head: SutraState | null, route: Extract<Route, { name: 'project' }>): string | null {
  const root = s.project.rootUnitId ?? head?.project.rootUnitId ?? null
  const wanted = route.at ?? (route.unitId ? ((head ?? s).units[route.unitId]?.parentId ?? route.unitId) : route.role && actingUnitOf(s, route.role.unit, route.role.role)) ?? root
  let cur: string | null = wanted
  while (cur && !s.units[cur]) cur = (head ?? s).units[cur]?.parentId ?? null
  return cur ?? (root && s.units[root] ? root : null)
}
