import { useEffect, useMemo, useState } from 'react'
import type { SutraState } from '@/model/state'
import type { AgentStep as StreamedStep } from '@/source/types'
import { getStore, useStore } from '@/store/store'

/** A streamed step; `index` orders steps that share a ts (Runtime's step store). */
export type AgentStep = StreamedStep & { index?: number }

/** The stored-steps route, when the source has it (Runtime adds it to both sources). */
type StepsSource = { callSteps?: (projectId: string, callId: string) => Promise<AgentStep[]> }

/** Steps fetched from the step store, by `project:call`. Shared by every diagram; a call's steps never change once fetched while it isn't running. */
const fetched = new Map<string, AgentStep[]>()
const pending = new Set<string>()

function order(a: AgentStep, b: AgentStep) {
  const t = Date.parse(a.ts) - Date.parse(b.ts)
  return t || (a.index ?? 0) - (b.index ?? 0)
}

function same(a: AgentStep, b: AgentStep) {
  return a.index !== undefined && b.index !== undefined ? a.index === b.index : a.ts === b.ts && a.summary === b.summary && a.kind === b.kind
}

/** One call's steps: what was fetched from the store, plus what streamed live since (decision 22). */
export function mergeSteps(stored: readonly AgentStep[] = [], streamed: readonly AgentStep[] = []): AgentStep[] {
  const out = [...stored]
  for (const s of streamed) if (!out.some((x) => same(x, s))) out.push(s)
  return out.sort(order)
}

/** The newest step at the event clock `now`: replay shows exactly what live showed then. */
export function stepAt(steps: readonly AgentStep[], now: number): AgentStep | null {
  for (let i = steps.length - 1; i >= 0; i--) if (Date.parse(steps[i].ts) <= now) return steps[i]
  return null
}

/**
 * The latest step of each call running in `at`'s diagram (the role nodes' step line). Live
 * frames arrive in the store; a call we joined late, or one seen in replay, is fetched once from
 * the step store so its line is right from the start.
 */
export function useStepLine(state: SutraState, at: string, now: number) {
  const [version, setVersion] = useState(0)
  const calls = Object.keys(state.units[at]?.activeCalls ?? {})
  const key = calls.join(',')
  // The store appends streamed steps in place: watch their counts.
  const streamedSig = useStore((s) => calls.map((id) => s.steps[id]?.length ?? 0).join(','), [key])
  const projectId = state.project.id

  useEffect(() => {
    const source = getStore().source as unknown as StepsSource
    if (!source.callSteps) return
    let alive = true
    for (const id of calls) {
      const k = `${projectId}:${id}`
      if (fetched.has(k) || pending.has(k)) continue
      pending.add(k)
      source
        .callSteps(projectId, id)
        .then((steps) => fetched.set(k, steps))
        .catch(() => fetched.set(k, []))
        .finally(() => {
          pending.delete(k)
          if (alive) setVersion((v) => v + 1)
        })
    }
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, projectId])

  const merged = useMemo(
    () => Object.fromEntries(calls.map((id) => [id, mergeSteps(fetched.get(`${projectId}:${id}`), getStore().steps[id])])),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key, streamedSig, version, projectId],
  )
  return (callId: string) => stepAt(merged[callId] ?? [], now)
}
