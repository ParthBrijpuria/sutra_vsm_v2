// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LiveSource } from './live'
import { ApiError, toastStore } from '@/lib/toast'
import { withToasts } from './with-toasts'

class FakeWS {
  static all: FakeWS[] = []
  url: string
  onopen: (() => void) | null = null
  onmessage: ((m: { data: string }) => void) | null = null
  onclose: ((e: { code: number }) => void) | null = null
  constructor(url: string) {
    this.url = url
    FakeWS.all.push(this)
  }
  close() {
    this.onclose?.({ code: 1000 })
  }
  open() {
    this.onopen?.()
  }
  send(msg: object) {
    this.onmessage?.({ data: JSON.stringify(msg) })
  }
  drop(code = 1006) {
    this.onclose?.({ code })
  }
}

const ev = (seq: number) => ({ kind: 'event', event: { seq, ts: '2026-12-16T10:00:00Z', project_id: 'p1', unit_id: null, type: 'project_paused' } })

describe('LiveSource stream', () => {
  beforeEach(() => {
    FakeWS.all = []
    vi.stubGlobal('WebSocket', FakeWS)
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('reconnects after a drop, asking only for what it has not seen, and never applies an event twice', async () => {
    const got: number[] = []
    const status: string[] = []
    const unsub = new LiveSource().subscribe('p1', 0, { onEvents: (es) => got.push(...es.map((e) => e.seq)), onStatus: (s) => status.push(s) })
    const first = FakeWS.all[0]
    expect(first.url).toContain('project=p1&after=0')
    first.open()
    first.send(ev(1))
    first.send(ev(2))
    first.send({ kind: 'backlog_done' })
    await Promise.resolve()
    first.drop() // backend restart
    expect(status.at(-1)).toBe('closed')
    await vi.advanceTimersByTimeAsync(600)
    const second = FakeWS.all[1]
    expect(second.url).toContain('after=2')
    second.open()
    second.send(ev(2)) // a duplicate from an overlapping backlog is ignored
    second.send(ev(3))
    second.send({ kind: 'backlog_done' })
    await Promise.resolve()
    expect(got).toEqual([1, 2, 3])
    expect(status.at(-1)).toBe('open')
    unsub()
    await vi.advanceTimersByTimeAsync(5000)
    expect(FakeWS.all).toHaveLength(2) // no reconnect after unsubscribing
  })

  it('backs off to at most 2s, and checks back slowly for an unknown project', async () => {
    new LiveSource().subscribe('p1', 0, { onEvents: () => {} })
    for (let i = 0; i < 6; i++) {
      FakeWS.all.at(-1)!.drop()
      await vi.advanceTimersByTimeAsync(2000)
    }
    expect(FakeWS.all).toHaveLength(7)
    FakeWS.all.at(-1)!.drop(4404)
    await vi.advanceTimersByTimeAsync(2000)
    expect(FakeWS.all).toHaveLength(7)
    await vi.advanceTimersByTimeAsync(3100)
    expect(FakeWS.all).toHaveLength(8)
  })
})

describe('API errors', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('turns a FastAPI error into a toast with the server’s words', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ detail: 'abc is not one of this project’s snapshots' }), { status: 404 })))
    const src = withToasts(new LiveSource())
    const err = await src.rollback('p1', 'abc').catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect((err as ApiError).toasted).toBe(true)
    const t = toastStore.get().at(-1)!
    expect(t.title).toBe("Couldn't roll back")
    expect(t.detail).toBe('abc is not one of this project’s snapshots')
  })

  it('says the server is unreachable when fetch itself fails', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('Failed to fetch'))))
    const src = withToasts(new LiveSource())
    await src.decideApproval('p1', 'ap1', { approved: true }).catch(() => {})
    expect(toastStore.get().at(-1)!.detail).toMatch(/Can't reach Sutra/)
  })

  it('leaves calls without a toast title alone', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 500 })))
    const before = toastStore.get().length
    await withToasts(new LiveSource()).listProjects().catch(() => {})
    expect(toastStore.get().length).toBe(before)
  })
})
