import { useEffect, useRef, useState } from 'react'
import { useProjectEntry, useStore } from '@/store/store'
import type { FlowData } from '@/source/types'

/**
 * The Flow of one canvas level (`GET /observer/flow?level=`). Refetched, debounced, when new events
 * arrive or an `observer` frame says captions, cards or the meter changed. The last flow stays shown
 * while a refetch runs.
 */
export function useFlow(projectId: string, level: string | null, enabled = true) {
  const source = useStore((s) => s.source)
  const entry = useProjectEntry(projectId)
  const tick = useStore((s) => s.observerTick[projectId] ?? 0)
  const version = entry?.version ?? 0
  const [flow, setFlow] = useState<FlowData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const levelRef = useRef(level)

  useEffect(() => {
    if (!enabled) return
    let live = true
    const changedLevel = levelRef.current !== level
    levelRef.current = level
    const t = setTimeout(
      () => {
        source.observerFlow(projectId, level).then(
          (f) => {
            if (!live) return
            setFlow(f)
            setError(null)
          },
          (e: unknown) => live && setError((e as { detail?: string; message?: string })?.detail || (e as Error)?.message || 'Flow is not available.'),
        )
      },
      changedLevel || !flow ? 0 : 700,
    )
    return () => {
      live = false
      clearTimeout(t)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, level, version, tick, reload, source, enabled])

  return { flow, error, refresh: () => setReload((n) => n + 1) }
}
