import type { Event } from '@/contracts/types'

/**
 * The generated contract types mark `type` and `seq` optional (pydantic defaults).
 * Events on the wire always carry both, so the UI works with a variant where they are
 * required; that lets TypeScript narrow the union on `type`.
 */
type Strict<E> = E extends { type?: infer T }
  ? Omit<E, 'type' | 'seq' | 'unit_id'> & { type: NonNullable<T>; seq: number; unit_id: string | null }
  : never

export type SutraEvent = Strict<Event>
export type EventType = SutraEvent['type']
export type EventOf<T extends EventType> = Extract<SutraEvent, { type: T }>

/** Parse one JSONL line (or a WebSocket frame payload) into an event. */
export function parseEvent(raw: string | object): SutraEvent {
  const e = (typeof raw === 'string' ? JSON.parse(raw) : raw) as SutraEvent
  return { ...e, unit_id: e.unit_id ?? null }
}

export function parseJsonl(text: string): SutraEvent[] {
  return text
    .split(/\r?\n/)
    .filter((l) => l.trim().length > 0)
    .map(parseEvent)
    .sort((a, b) => a.seq - b.seq)
}
