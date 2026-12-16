/** A tiny toast queue. Toasts are for things the user did that didn't work; the rest of the UI shows state. */
export interface Toast {
  id: number
  title: string
  detail?: string
  tone: 'error' | 'info'
  /** One follow-up the user can take from the toast (e.g. Show in folder after a refused Open). */
  action?: { label: string; run: () => void }
}

type Listener = () => void
let toasts: Toast[] = []
let next = 1
const listeners = new Set<Listener>()
const notify = () => listeners.forEach((l) => l())

export function toast(t: Omit<Toast, 'id' | 'tone'> & { tone?: Toast['tone'] }, ms = 6000) {
  // The same message twice in a row (a retry loop, a double click) stays one toast.
  const dup = toasts.find((x) => x.title === t.title && x.detail === t.detail && x.action?.label === t.action?.label)
  if (dup) return dup.id
  const id = next++
  toasts = [...toasts.slice(-3), { tone: 'error', ...t, id }]
  notify()
  if (ms > 0) setTimeout(() => dismiss(id), ms)
  return id
}

export function dismiss(id: number) {
  toasts = toasts.filter((t) => t.id !== id)
  notify()
}

export const toastStore = {
  subscribe(l: Listener) {
    listeners.add(l)
    return () => {
      listeners.delete(l)
    }
  },
  get: () => toasts,
}

/** An API call that failed. `detail` is the server's own words when it sent any. */
export class ApiError extends Error {
  readonly status: number
  readonly detail: string
  toasted = false
  constructor(status: number, detail: string, what: string) {
    super(`${what}: ${status} ${detail}`)
    this.status = status
    this.detail = detail
  }
}

/** A short human message for any error. */
export function errorText(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 0) return "Can't reach Sutra. Is it still running?"
    if (err.detail) return err.detail
    return `The server answered ${err.status}.`
  }
  if (err instanceof TypeError) return "Can't reach Sutra. Is it still running?"
  return err instanceof Error ? err.message : String(err)
}
