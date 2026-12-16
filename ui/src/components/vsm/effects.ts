import { createContext, useContext, useEffect, useState } from 'react'
import type { DiagramPulse, Tone } from '@/model/vsm'

/** A node flashing as a pulse arrives at it. */
export interface Flash {
  key: string
  node: string
  tone: Tone
}

type Listener = (x: { pulse?: DiagramPulse; flash?: Flash; clear?: true }) => void

/** A tiny pub/sub so pulses and flashes animate without re-rendering the diagram. */
export class EffectBus {
  private listeners = new Set<Listener>()
  on(l: Listener) {
    this.listeners.add(l)
    return () => {
      this.listeners.delete(l)
    }
  }
  pulse(p: DiagramPulse) {
    for (const l of this.listeners) l({ pulse: p })
  }
  flash(f: Flash) {
    for (const l of this.listeners) l({ flash: f })
  }
  /** The view jumped (a scrub, a fast scrub): labels in flight would be stale. */
  clear() {
    for (const l of this.listeners) l({ clear: true })
  }
}

export const EffectsContext = createContext<EffectBus | null>(null)

export function prefersReducedMotion() {
  return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
}

/** The current flash on a node, for about a second. */
export function useFlash(node: string) {
  const bus = useContext(EffectsContext)
  const [flash, setFlash] = useState<Flash | null>(null)
  useEffect(() => {
    if (!bus) return
    const timers: ReturnType<typeof setTimeout>[] = []
    const off = bus.on(({ flash: f }) => {
      if (!f || f.node !== node) return
      setFlash(f)
      timers.push(setTimeout(() => setFlash((x) => (x?.key === f.key ? null : x)), 1100))
    })
    return () => {
      off()
      timers.forEach(clearTimeout)
    }
  }, [bus, node])
  return flash
}
