import type { SutraState } from './state'

/**
 * VSM numbering for units: the root's children are S1.1, S1.2, … in the order the root created them
 * (`children` is kept in creation order by the fold); their children extend it (S1.2.1, S1.2.2, …).
 * The root itself has no code. One helper, so S1.2 names the same unit on every screen.
 */
const cache = new WeakMap<SutraState['units'], Map<string, string>>()

export function unitCode(s: SutraState, id: string | null | undefined): string | null {
  if (!id) return null
  let m = cache.get(s.units)
  if (!m) cache.set(s.units, (m = new Map()))
  const hit = m.get(id)
  if (hit) return hit
  const u = s.units[id]
  let code: string | null = null
  if (u?.parentId && s.units[u.parentId]) {
    const parent = s.units[u.parentId]
    const n = parent.children.indexOf(id) + 1
    const base = parent.parentId ? unitCode(s, parent.id) : 'S1'
    code = n > 0 && base ? `${base}.${n}` : null
  }
  // Codes never change once given (children only append), so a hit is safe even if the fold mutates in place;
  // a miss (unit not created yet, e.g. while scrubbing) is not cached.
  if (code) m.set(id, code)
  return code
}

/** "S1.2 Game engine and gameplay"; the root (no code) is its title alone. */
export function unitLabel(s: SutraState, id: string | null | undefined): string {
  if (!id) return ''
  const title = s.units[id]?.title ?? id
  const code = unitCode(s, id)
  return code ? `${code} ${title}` : title
}
