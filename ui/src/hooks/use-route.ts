import { useSyncExternalStore } from 'react'

export type Route =
  | { name: 'home' }
  | { name: 'new' }
  | { name: 'settings' }
  | { name: 'project'; projectId: string; unitId: string | null; view: string | null }

export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent)
  if (parts[0] === 'new') return { name: 'new' }
  if (parts[0] === 'settings') return { name: 'settings' }
  if (parts[0] === 'p' && parts[1]) {
    const unitId = parts[2] === 'u' && parts[3] ? parts[3] : null
    const view = parts[2] && parts[2] !== 'u' ? parts[2] : null
    return { name: 'project', projectId: parts[1], unitId, view }
  }
  return { name: 'home' }
}

export function href(r: Route): string {
  switch (r.name) {
    case 'home':
      return '#/'
    case 'new':
      return '#/new'
    case 'settings':
      return '#/settings'
    case 'project': {
      const base = `#/p/${encodeURIComponent(r.projectId)}`
      if (r.unitId) return `${base}/u/${encodeURIComponent(r.unitId)}`
      if (r.view) return `${base}/${r.view}`
      return base
    }
  }
}

export function navigate(r: Route | string) {
  const h = typeof r === 'string' ? r : href(r)
  if (location.hash !== h) location.hash = h
}

const subscribe = (l: () => void) => {
  window.addEventListener('hashchange', l)
  return () => window.removeEventListener('hashchange', l)
}

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, () => location.hash)
  return parseRoute(hash)
}
