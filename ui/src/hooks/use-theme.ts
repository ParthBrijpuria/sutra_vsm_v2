import { useCallback, useSyncExternalStore } from "react"

export type ThemePref = 'light' | 'dark' | 'system'

const KEY = 'sutra.theme'
const listeners = new Set<() => void>()

function read(): ThemePref {
  try {
    const v = localStorage.getItem(KEY)
    if (v === 'light' || v === 'dark' || v === 'system') return v
  } catch {
    /* storage unavailable */
  }
  return 'system'
}

let pref: ThemePref = typeof window === 'undefined' ? 'system' : read()

const media = () => (typeof window === 'undefined' ? null : window.matchMedia('(prefers-color-scheme: dark)'))

export function resolvedTheme(p: ThemePref = pref): 'light' | 'dark' {
  if (p === 'system') return media()?.matches ? 'dark' : 'light'
  return p
}

function apply() {
  const dark = resolvedTheme() === 'dark'
  document.documentElement.classList.toggle('dark', dark)
  document.documentElement.style.colorScheme = dark ? 'dark' : 'light'
}

export function initTheme() {
  apply()
  media()?.addEventListener('change', () => {
    apply()
    listeners.forEach((l) => l())
  })
}

export function useTheme() {
  const value = useSyncExternalStore(
    (l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    },
    () => pref + ':' + resolvedTheme(),
  )
  const [p, resolved] = value.split(':') as [ThemePref, 'light' | 'dark']
  const set = useCallback((next: ThemePref) => {
    pref = next
    try {
      localStorage.setItem(KEY, next)
    } catch {
      /* storage unavailable */
    }
    apply()
    listeners.forEach((l) => l())
  }, [])
  return { pref: p, resolved, setTheme: set }
}
