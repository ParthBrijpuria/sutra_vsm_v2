import type { ChangeRequestModel, SutraState } from './state'

/** The units that make a change: where its routes end (a unit that passed its part on isn't one of them). */
export function changedUnits(cr: ChangeRequestModel, s: SutraState): string[] {
  const passedOn = new Set(cr.routes.filter((r) => r.route.to_existing_child !== r.route.at_unit_id).map((r) => r.route.at_unit_id))
  const names = cr.routes.flatMap(({ route: r }) => {
    if (!r.to_existing_child) return [r.new_child?.title ?? 'a new unit']
    return passedOn.has(r.to_existing_child) ? [] : [s.units[r.to_existing_child]?.title ?? r.to_existing_child]
  })
  return [...new Set(names)]
}

/** What is happening with a change, in a few plain words. */
export function changeStatus(cr: ChangeRequestModel, s: SutraState): string {
  const units = changedUnits(cr, s).join(', ')
  const before = s.changeRequestOrder.map((id) => s.changeRequests[id]).filter((c) => c.status === 'queued').indexOf(cr)
  switch (cr.status) {
    case 'running':
      if (s.project.status === 'failed') return 'Stopped with the project'
      return units ? `Applying now: ${units}` : 'Applying now: finding the units it touches'
    case 'completed':
      return units ? `Done: ${units}` : 'Done'
    case 'queued':
      if (s.project.status === 'intake') return 'Queued: starts when you approve the organisation'
      if (s.project.status !== 'running') return before >= 0 ? `Queued · #${before + 1}` : 'Queued'
      if (s.project.paused) return 'Queued: starts when you resume the project'
      return Object.values(s.changeRequests).some((c) => c.status === 'running') || before > 0
        ? 'Queued: starts once the change before it has been handed out'
        : 'Queued'
    case 'approved':
      return 'Approved: about to start'
    case 'denied':
      return 'Denied'
    case 'withdrawn':
      return 'Withdrawn'
  }
}
