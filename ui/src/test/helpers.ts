import type { SutraEvent } from '@/model/events'
import { foldEvents } from '@/model/fold'
import type { SutraState } from '@/model/state'
import { FIXTURES, MockSource } from '@/source/mock'
import { SutraStore, setStore } from '@/store/store'

/** A store over a mock source that never plays on its own. */
export function quietStore() {
  const source = new MockSource({ autostart: false })
  const store = new SutraStore(source)
  setStore(store)
  return { store, source }
}

/** Fold a fixture up to (but not including) the first event matching `stop`. */
export function foldUntil(name: keyof typeof FIXTURES, stop?: (e: SutraEvent) => boolean): SutraState {
  const events = FIXTURES[name]
  const end = stop ? events.findIndex(stop) : -1
  return foldEvents(end === -1 ? events : events.slice(0, end), events[0].project_id)
}
