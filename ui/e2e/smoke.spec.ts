import { expect, test, type Page } from '@playwright/test'

// Loads each recorded fixture, plays it to the end, then scrubs back and forth through it.
// Runs against a production build with `?source=mock`. Every wait is on app state, never on time.
// `units`: what the root's diagram shows: a circle per child unit, or only its Worker while it hasn't split.
const FIXTURES = [
  { id: 'p-small', units: ['role-leaf'], end: 'ready' },
  { id: 'p-split', units: ['unit-u-be', 'unit-u-fe', 'unit-u-csv'], end: 'ready' },
  { id: 'p-failed', units: ['role-leaf'], end: 'failed' },
  { id: 'p-vsm', units: ['unit-u-notes', 'unit-u-practice', 'unit-u-style'], end: 'ready' },
]

type Sutra = {
  source: { setWaitForUser(v: boolean): void; skipToEnd(id: string): void; playback(id: string): { finished: boolean; total: number } | null }
  projects: Record<string, { cursor: number | null; replayer: { length: number; head(): { project: { status: string } } } }>
}
const sutra = (page: Page) => page.evaluateHandle(() => (window as unknown as { __sutra: Sutra }).__sutra)

const cursorOf = (page: Page, id: string) =>
  page.evaluate((id) => (window as unknown as { __sutra: Sutra }).__sutra.projects[id]?.cursor ?? null, id)

const progress = (page: Page, id: string) =>
  page.evaluate((id) => {
    const s = (window as unknown as { __sutra: Sutra }).__sutra
    const p = s.projects[id]
    const pb = s.source.playback(id)
    return { events: p?.replayer.length ?? 0, finished: !!pb?.finished, total: pb?.total ?? -1, status: p?.replayer.head().project.status ?? '' }
  }, id)

async function open(page: Page, hash: string) {
  await page.goto(`/?source=mock#${hash}`)
  await page.waitForFunction(() => !!(window as unknown as { __sutra?: Sutra }).__sutra?.source?.playback)
}

for (const f of FIXTURES) {
  test(`${f.id}: plays to the end and scrubs`, async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))

    await open(page, `/p/${f.id}`)
    await (await sutra(page)).evaluate((s, id) => {
      s.source.setWaitForUser(false)
      s.source.skipToEnd(id)
    }, f.id)

    // The whole recording is in the store and folded to its final status.
    await expect.poll(() => progress(page, f.id)).toMatchObject({ finished: true, status: f.end })
    const { events } = await progress(page, f.id)
    for (const u of f.units) await expect(page.getByTestId(u)).toBeVisible()
    const slider = page.getByRole('slider', { name: 'Replay' })
    await expect(slider).toHaveAttribute('aria-valuemax', String(events))
    expect(events).toBeGreaterThan(10)

    // Keyboard: start, step, jump, back.
    await slider.focus()
    await page.keyboard.press('Home')
    await expect.poll(() => cursorOf(page, f.id)).toBe(0)
    await page.keyboard.press('ArrowRight')
    await page.keyboard.press('Shift+ArrowRight')
    await expect.poll(() => cursorOf(page, f.id)).toBe(11)
    await page.keyboard.press('ArrowLeft')
    await expect.poll(() => cursorOf(page, f.id)).toBe(10)
    await expect(slider).toHaveAttribute('aria-valuenow', '10')

    // Drag across the track: the cursor follows and stays off live while dragging.
    const box = (await slider.boundingBox())!
    const y = box.y + box.height / 2
    await page.mouse.move(box.x + 2, y)
    await page.mouse.down()
    let last = -1
    for (let i = 1; i <= 10; i++) {
      await page.mouse.move(box.x + (box.width * i) / 12, y)
      await expect.poll(() => cursorOf(page, f.id)).not.toBeNull()
      const c = (await cursorOf(page, f.id))!
      expect(c).toBeGreaterThanOrEqual(last)
      last = c
    }
    await page.mouse.up()
    expect(last).toBeGreaterThan(events / 2)
    await expect(page.getByTestId(f.units[0] === 'role-leaf' ? 'role-leaf' : 'role-s3')).toBeVisible()

    // Back to live: the full tree again.
    await slider.focus()
    await page.keyboard.press('End')
    await expect.poll(() => cursorOf(page, f.id)).toBeNull()
    for (const u of f.units) await expect(page.getByTestId(u)).toBeVisible()

    // The side views render at the end of the run.
    for (const tab of ['Approvals', 'Timeline', 'Output', 'Activity']) {
      const t = page.getByRole('tab', { name: new RegExp(`^${tab}`) })
      await t.click()
      await expect(t).toHaveAttribute('aria-selected', 'true')
    }
    expect(errors).toEqual([])
  })
}

test('settings: connectors start empty and Gmail is offered', async ({ page }) => {
  await open(page, '/settings')
  const box = page.getByTestId('connectors')
  await expect(box.getByText(/No connectors/)).toBeVisible()
  await box.getByRole('button', { name: /Add Gmail/ }).click()
  await expect(box.getByText('Gmail', { exact: true })).toBeVisible()
})

test('new project: starts intake under the given goal', async ({ page }) => {
  await open(page, '/new')
  await page.getByLabel('Goal').fill('Plan a weekend trip to Jaipur')
  await page.getByRole('button', { name: /Start intake/ }).click()
  await expect(page).toHaveURL(/#\/p\//)
  await expect(page.getByTestId('intake')).toBeVisible()
  await expect(page.getByText('Plan a weekend trip to Jaipur').first()).toBeVisible()
})
