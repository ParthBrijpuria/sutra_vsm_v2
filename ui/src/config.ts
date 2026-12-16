/**
 * Where events come from. `mock` plays the recorded fixtures in `fixtures/events/`;
 * `live` talks to the engine's REST API and `/api/stream` WebSocket.
 * Switch with VITE_EVENT_SOURCE=live (e.g. in `ui/.env.local`).
 */
export const EVENT_SOURCE: 'mock' | 'live' = import.meta.env.VITE_EVENT_SOURCE === 'live' ? 'live' : 'mock'

export const API_BASE = '/api'
