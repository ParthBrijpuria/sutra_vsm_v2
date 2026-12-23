import { useSyncExternalStore } from 'react'

import type { Role } from '@/contracts/types'

export type Route =
  | { name: 'home' }
  | { name: 'new' }
  | { name: 'settings' }
  | { name: 'library' }
  | {
      name: 'project'
      projectId: string
      /** The unit whose panel is open (the unit title). */
      unitId: string | null
      /** A right-panel tab when nothing is selected. */
      view: string | null
      /** The unit whose diagram fills the canvas (drill-in); the root when absent. */
      at?: string | null
      /** A role of a unit, whose panel is open. */
      role?: { unit: string; role: Role } | null
    }

const ROLES: Role[] = ['s5', 's4', 's3', 's3*', 's2', 'leaf']

/** `#/p/<id>[/at/<unit>][/u/<unit> | /r/<unit>/<role> | /<view>]` */
export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent)
  if (parts[0] === 'new') return { name: 'new' }
  if (parts[0] === 'settings') return { name: 'settings' }
  if (parts[0] === 'library') return { name: 'library' }
  if (parts[0] === 'p' && parts[1]) {
    const r: Extract<Route, { name: 'project' }> = { name: 'project', projectId: parts[1], unitId: null, view: null, at: null, role: null }
    let i = 2
    if (parts[i] === 'at' && parts[i + 1]) {
      r.at = parts[i + 1]
      i += 2
    }
    if (parts[i] === 'u' && parts[i + 1]) r.unitId = parts[i + 1]
    else if (parts[i] === 'r' && parts[i + 1] && ROLES.includes(parts[i + 2] as Role)) r.role = { unit: parts[i + 1], role: parts[i + 2] as Role }
    else if (parts[i]) r.view = parts[i]
    return r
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
    case 'library':
      return '#/library'
    case 'project': {
      const e = encodeURIComponent
      let base = `#/p/${e(r.projectId)}`
      if (r.at) base += `/at/${e(r.at)}`
      if (r.unitId) return `${base}/u/${e(r.unitId)}`
      if (r.role) return `${base}/r/${e(r.role.unit)}/${e(r.role.role)}`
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
