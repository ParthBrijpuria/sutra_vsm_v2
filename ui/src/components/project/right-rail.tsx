import type { SutraState } from '@/model/state'

export function RightRail({ state, unitId }: { state: SutraState; projectId: string; unitId: string | null; view: string | null }) {
  const u = unitId ? state.units[unitId] : null
  return (
    <aside className="hidden w-[380px] shrink-0 flex-col border-l bg-background lg:flex">
      <div className="p-4 text-sm text-muted-foreground">{u ? u.title : 'Activity'}</div>
    </aside>
  )
}
