/**
 * Where events come from. `mock` plays the recorded fixtures in `fixtures/events/`;
 * `live` talks to the engine's REST API and `/api/stream` WebSocket.
 *
 * - `npm run dev`: mock, unless VITE_EVENT_SOURCE=live (e.g. in `ui/.env.local`, with `sutra` on :8787).
 * - `npm run build` (what `sutra` serves): live, unless VITE_EVENT_SOURCE=mock.
 * - Either way, `?source=mock` or `?source=live` in the URL overrides it for that tab.
 */
function pick(): 'mock' | 'live' {
  const fromUrl = typeof location !== 'undefined' ? new URLSearchParams(location.search).get('source') : null
  if (fromUrl === 'mock' || fromUrl === 'live') return fromUrl
  const env = import.meta.env.VITE_EVENT_SOURCE
  if (env === 'mock' || env === 'live') return env
  return import.meta.env.PROD ? 'live' : 'mock'
}

export const EVENT_SOURCE: 'mock' | 'live' = pick()

export const API_BASE = '/api'
