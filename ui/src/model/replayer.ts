import type { SutraEvent } from './events'
import { applyEvent } from './fold'
import { type SutraState, emptyState } from './state'

const CHECKPOINT_EVERY = 16

/**
 * Folds a growing event list and answers "what did the project look like after the
 * first n events?" quickly, which is what the replay scrubber asks on every frame.
 * Returned states are fresh objects and are never mutated afterwards.
 */
export class Replayer {
  private events: SutraEvent[] = []
  private seqs = new Set<number>()
  private checkpoints = new Map<number, SutraState>()
  private cache: { n: number; state: SutraState } | null = null

  private projectId: string

  constructor(projectId: string) {
    this.projectId = projectId
    this.checkpoints.set(0, emptyState(projectId))
  }

  get length() {
    return this.events.length
  }

  get all(): readonly SutraEvent[] {
    return this.events
  }

  /** Append events; ignores duplicates and keeps seq order. */
  push(...incoming: SutraEvent[]) {
    let resort = false
    for (const e of incoming) {
      if (this.seqs.has(e.seq)) continue
      const last = this.events[this.events.length - 1]?.seq ?? 0
      if (e.seq < last) resort = true
      this.seqs.add(e.seq)
      this.events.push(e)
    }
    if (resort) {
      this.events.sort((a, b) => a.seq - b.seq)
      this.checkpoints = new Map([[0, emptyState(this.projectId)]])
      this.cache = null
    }
  }

  /** Index (event count) of the last event with seq <= the given seq. */
  indexOfSeq(seq: number): number {
    let lo = 0
    let hi = this.events.length
    while (lo < hi) {
      const mid = (lo + hi) >> 1
      if (this.events[mid].seq <= seq) lo = mid + 1
      else hi = mid
    }
    return lo
  }

  stateAt(n: number): SutraState {
    n = Math.max(0, Math.min(n, this.events.length))
    if (this.cache?.n === n) return this.cache.state
    // Start from the nearest checkpoint (or the cached state if it is closer and earlier).
    let base = Math.floor(n / CHECKPOINT_EVERY) * CHECKPOINT_EVERY
    while (!this.checkpoints.has(base)) base -= CHECKPOINT_EVERY
    let from = base
    let state: SutraState
    if (this.cache && this.cache.n <= n && this.cache.n > base) {
      from = this.cache.n
      state = structuredClone(this.cache.state)
    } else {
      state = structuredClone(this.checkpoints.get(base)!)
    }
    for (let i = from; i < n; i++) {
      applyEvent(state, this.events[i])
      const k = i + 1
      if (k % CHECKPOINT_EVERY === 0 && !this.checkpoints.has(k)) this.checkpoints.set(k, structuredClone(state))
    }
    this.cache = { n, state }
    return state
  }

  head(): SutraState {
    return this.stateAt(this.events.length)
  }
}
