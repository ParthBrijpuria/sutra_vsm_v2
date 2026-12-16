import type { SutraState } from '@/model/state'

export function showIntake(s: SutraState) {
  return s.project.status === 'intake' && !s.intake.decision?.approved && !s.project.cancelled
}

export function IntakeView(_: { state: SutraState; projectId: string }) {
  return <div className="p-8 text-sm text-muted-foreground">Intake</div>
}
