import { useEffect, useRef, useState } from 'react'
import type { Positions } from './layout'

const DURATION = 720

// A soft ease-out with a touch of overshoot, so splits feel like they unfold.
function ease(t: number) {
  const c1 = 1.2
  const c3 = c1 + 1
  return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2)
}

export function prefersReducedMotion() {
  return typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
}

/**
 * Animate node positions towards a new layout. New nodes start at `spawn(id)`
 * (their parent's current position) so children grow out of the unit that split.
 */
export function useTweenedPositions(target: Positions, spawn: (id: string, current: Positions) => { x: number; y: number } | null) {
  const [pos, setPos] = useState<Positions>(target)
  const current = useRef<Positions>(target)
  const raf = useRef<number | null>(null)
  const spawnRef = useRef(spawn)
  spawnRef.current = spawn

  useEffect(() => {
    const from: Positions = {}
    for (const id of Object.keys(target)) {
      from[id] = current.current[id] ?? spawnRef.current(id, current.current) ?? target[id]
    }
    const same = Object.keys(target).every((id) => from[id].x === target[id].x && from[id].y === target[id].y)
    if (same || prefersReducedMotion()) {
      current.current = target
      setPos(target)
      return
    }
    const start = performance.now()
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / DURATION)
      const k = ease(t)
      const next: Positions = {}
      for (const id of Object.keys(target)) {
        next[id] = {
          x: from[id].x + (target[id].x - from[id].x) * k,
          y: from[id].y + (target[id].y - from[id].y) * k,
        }
      }
      current.current = next
      setPos(next)
      raf.current = t < 1 ? requestAnimationFrame(tick) : null
    }
    if (raf.current) cancelAnimationFrame(raf.current)
    raf.current = requestAnimationFrame(tick)
    return () => {
      if (raf.current) cancelAnimationFrame(raf.current)
    }
  }, [target])

  return pos
}
