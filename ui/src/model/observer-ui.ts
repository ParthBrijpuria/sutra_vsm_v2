// View state of the observer (docs/observer.md): VSM or Flow, the lane chip, "Show all steps", the
// selected step, the steps an answer cites (they glow), and the split card that's open. Per project,
// in memory; the canvas mode is remembered across reloads.
import { useSyncExternalStore } from 'react'

export type CanvasMode = 'vsm' | 'flow'

export interface ObserverUi {
  mode: CanvasMode
  /** null: Project (all lanes, key steps); else one lane alone, all its steps. */
  lane: string | null
  showAll: boolean
  selected: string | null
  glow: string[]
  /** The call whose panel should open at Summary (set by a step click). */
  focusCall: string | null
  /** A unit whose split card is open ("split ×N · why?"). */
  splitCard: string | null
  /** Flow only: the right panel shown with nothing opened in it (it hides by default to give lanes room). */
  panel: boolean
}

const MODE_KEY = 'sutra.canvas-mode'
const listeners = new Set<() => void>()
const byProject = new Map<string, ObserverUi>()

function initialMode(): CanvasMode {
  try {
    return localStorage.getItem(MODE_KEY) === 'flow' ? 'flow' : 'vsm'
  } catch {
    return 'vsm'
  }
}

function get(projectId: string): ObserverUi {
  let u = byProject.get(projectId)
  if (!u) byProject.set(projectId, (u = { mode: initialMode(), lane: null, showAll: false, selected: null, glow: [], focusCall: null, splitCard: null, panel: false }))
  return u
}

export function setObserverUi(projectId: string, patch: Partial<ObserverUi>) {
  const next = { ...get(projectId), ...patch }
  byProject.set(projectId, next)
  if (patch.mode) {
    try {
      localStorage.setItem(MODE_KEY, patch.mode)
    } catch {
      // private mode: the switch resets next time
    }
  }
  for (const l of listeners) l()
}

export function useObserverUi(projectId: string): ObserverUi {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    },
    () => get(projectId),
  )
}
