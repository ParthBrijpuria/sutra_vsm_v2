import { expect, test, type Page } from '@playwright/test'

// The role panel (docs/vsm-view.md 14) on the mock's generated `p-vsm` project: a role's calls, and per
// call its Steps, Transcript, Instructions, Message and Events; replay; live steps. Waits are on app
// state, never on time.

type Ev = { type: string; unit_id: string | null; role?: string; approval_id?: string; [k: string]: unknown }
type Sutra = {
  source: {
    setWaitForUser(v: boolean): void
    setSpeed(v: number): void
    skipToEnd(id: string): void
    playback(id: string): { finished: boolean } | null
  }
  projects: Record<string, { cursor: number | null; replayer: { all: Ev[] } }>
  setCursor(id: string, n: number | null): void
}
const sutra = (page: Page) => page.evaluateHandle(() => (window as unknown as { __sutra: Sutra }).__sutra)

async function open(page: Page, hash: string, theme: 'light' | 'dark' = 'light') {
  await page.addInitScript((theme) => {
    localStorage.setItem('sutra.vsm-intro-seen', '1')
    localStorage.setItem('sutra.theme', theme)
  }, theme)
  await page.goto(`/?source=mock#/p/p-vsm${hash}`)
  await page.waitForFunction(() => !!(window as unknown as { __sutra?: Sutra }).__sutra?.source?.playback)
}

async function playToEnd(page: Page) {
  await (await sutra(page)).evaluate((s) => {
    s.source.setWaitForUser(false)
    s.source.skipToEnd('p-vsm')
  })
  await page.waitForFunction(() => !!(window as unknown as { __sutra: Sutra }).__sutra.source.playback('p-vsm')?.finished)
}

async function expand(page: Page, i: number, tab?: string) {
  const call = page.getByTestId('role-panel').getByTestId('role-call').nth(i)
  await call.getByRole('button').first().click()
  if (tab) await call.getByRole('tab', { name: tab }).click()
  return call
}

for (const theme of ['light', 'dark'] as const) {
  test(`a Worker's calls open into steps, transcript, instructions, message and events (${theme})`, async ({ page }) => {
    await open(page, '/r/u-notes/leaf', theme)
    await playToEnd(page)
    const panel = page.getByTestId('role-panel')
    await expect(panel).toHaveAttribute('data-role', 'leaf')
    await expect(panel.getByTestId('role-call')).toHaveCount(2)
    await expect(panel.getByTestId('role-call').first()).toContainText('rework: add sources')

    const call = await expand(page, 1, 'Steps')
    await expect(call.getByTestId('call-step')).toHaveCount(12)
    await expect(call.getByTestId('call-step').nth(1)).toContainText('read CONTRACT.md')
    await page.screenshot({ path: `test-results/role-panel-steps-${theme}.png` })

    await call.getByRole('tab', { name: 'Transcript' }).click()
    const write = call.getByTestId('transcript-item').filter({ hasText: 'write output/notes.md' })
    await expect(write).toBeVisible()
    await write.getByRole('button').click()
    await expect(write).toContainText('File created successfully')

    await call.getByRole('tab', { name: 'Instructions' }).click()
    await expect(call.getByTestId('call-instructions')).toContainText('You are a Worker (S1)')
    await call.getByRole('tab', { name: 'Message' }).click()
    await expect(call.getByTestId('call-message')).toContainText('Every syllabus topic has a page')
    await call.getByRole('tab', { name: 'Events' }).click()
    await expect(call.getByTestId('call-events')).toContainText('Notes for 12 topics')
    await page.screenshot({ path: `test-results/role-panel-events-${theme}.png` })
  })
}

test('replay: scrubbed into a call, it is running and shows only the steps made by then', async ({ page }) => {
  await open(page, '/r/u-notes/leaf')
  await playToEnd(page)
  const panel = page.getByTestId('role-panel')
  await expect(panel.getByTestId('role-call')).toHaveCount(2)
  await (await sutra(page)).evaluate((s) => {
    const all = s.projects['p-vsm'].replayer.all
    s.setCursor('p-vsm', all.findIndex((e) => e.type === 'approval_resolved' && e.approval_id === 'ap-fetch') + 1)
  })
  await expect(panel.getByTestId('role-panel-replay')).toBeVisible()
  await expect(panel.getByTestId('role-call')).toHaveCount(1)
  await expect(panel.getByTestId('role-call').first()).toHaveAttribute('data-status', 'running')
  const call = await expand(page, 0, 'Steps')
  await expect(call.getByTestId('call-step')).toHaveCount(4)
  await expect(call.getByTestId('steps-live')).toHaveCount(0)
  // back to live: the whole call
  await (await sutra(page)).evaluate((s) => s.setCursor('p-vsm', null))
  await expect(panel.getByTestId('role-call')).toHaveCount(2)
})

test('live: a running call streams its steps into the panel, then finishes', async ({ page }) => {
  // The route names the role before its unit exists; the panel shows once the unit is created.
  await open(page, '/r/u-style/leaf')
  // Step the mock one event at a time up to Style guide's Worker starting its call: no race with playback.
  await (await sutra(page)).evaluate((s) => {
    s.source.setWaitForUser(false)
    s.source.setSpeed(0.0001)
    const player = (s.source as unknown as { players: Map<string, { advance(): void; emitted: Ev[] }> }).players.get('p-vsm')!
    const started = () => player.emitted.some((e) => e.type === 'agent_call_started' && e.unit_id === 'u-style' && e.role === 'leaf')
    for (let i = 0; i < 500 && !started(); i++) player.advance()
  })
  const panel = page.getByTestId('role-panel')
  await expect(panel.getByTestId('role-call')).toHaveCount(1)
  await expect(panel.getByTestId('role-call').first()).toHaveAttribute('data-status', 'running')
  const call = await expand(page, 0, 'Steps')
  await expect(call.getByTestId('call-step')).toHaveCount(2)
  await expect(call.getByTestId('steps-live')).toBeVisible()
  // The call finishes: its remaining steps stream in.
  await (await sutra(page)).evaluate((s) => {
    const player = (s.source as unknown as { players: Map<string, { advance(): void; emitted: Ev[] }> }).players.get('p-vsm')!
    const ended = () => player.emitted.some((e) => e.type === 'agent_call_finished' && e.unit_id === 'u-style' && e.role === 'leaf')
    for (let i = 0; i < 50 && !ended(); i++) player.advance()
  })
  await expect(panel.getByTestId('role-call').first()).toHaveAttribute('data-status', 'ok')
  await expect(call.getByTestId('call-step')).toHaveCount(12)
  await expect(call.getByTestId('steps-live')).toHaveCount(0)
})
