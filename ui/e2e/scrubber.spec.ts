import { expect, test, type Page } from '@playwright/test'

// Scrubber marks (docs/vsm-view.md, decision 21) on the mock: `p-vsm` has every interaction,
// `p-big` is a dense 50-unit run. Every wait is on app state, never on time.

type Sutra = {
  source: { setWaitForUser(v: boolean): void; skipToEnd(id: string): void; playback(id: string): { finished: boolean } | null }
  projects: Record<string, { cursor: number | null; replayer: { all: { type: string }[] } }>
}
const sutra = (page: Page) => page.evaluateHandle(() => (window as unknown as { __sutra: Sutra }).__sutra)

async function finished(page: Page, id: string, hash = '') {
  await page.addInitScript(() => localStorage.setItem('sutra.vsm-intro-seen', '1'))
  await page.goto(`/?source=mock#/p/${id}${hash}`)
  await page.waitForFunction(() => !!(window as unknown as { __sutra?: Sutra }).__sutra?.source?.playback)
  await (await sutra(page)).evaluate((s, id) => {
    s.source.setWaitForUser(false)
    s.source.skipToEnd(id)
  }, id)
  await page.waitForFunction((id) => !!(window as unknown as { __sutra: Sutra }).__sutra.source.playback(id)?.finished, id)
}

const marks = (page: Page) => page.getByTestId('scrubber').getByTestId('scrubber-mark')
const cursorOf = (page: Page, id: string) => page.evaluate((id) => (window as unknown as { __sutra: Sutra }).__sutra.projects[id].cursor, id)

test('marks of every kind, coloured by kind', async ({ page }) => {
  await finished(page, 'p-vsm')
  for (const kind of ['work', 'audit', 'rework', 'split', 'approval', 'alarm'])
    await expect(marks(page).and(page.locator(`[data-kinds~="${kind}"]`)).first()).toBeAttached() // a rework often shares its failed audit's cluster
  const colors = await marks(page).evaluateAll((els) =>
    Object.fromEntries(els.map((el) => [el.getAttribute('data-kind'), getComputedStyle(el).backgroundColor])),
  )
  expect(new Set([colors.work, colors.split, colors.alarm]).size).toBe(3)
})

test('drilled into a unit, its marks and its descendants’ are bright, the rest faint', async ({ page }) => {
  await finished(page, 'p-vsm')
  await expect(marks(page).and(page.locator('[data-bright="0"]'))).toHaveCount(0) // the root: all bright
  await page.goto('/?source=mock#/p/p-vsm/at/u-practice')
  await expect(page.getByTestId('vsm-view')).toHaveAttribute('data-at', 'u-practice')
  await expect(marks(page).and(page.locator('[data-bright="1"]')).first()).toBeAttached()
  await expect(marks(page).and(page.locator('[data-bright="0"]')).first()).toBeAttached()
  const faint = marks(page).and(page.locator('[data-bright="0"]')).first()
  expect(Number(await faint.evaluate((el) => getComputedStyle(el).opacity))).toBeLessThan(0.3)
})

test('clicking an audit mark jumps there and selects the Auditor', async ({ page }) => {
  await finished(page, 'p-vsm')
  const audit = marks(page).and(page.locator('[data-kind="audit"][data-count="1"]')).first()
  const index = Number(await audit.getAttribute('data-index'))
  await audit.click()
  await expect.poll(() => cursorOf(page, 'p-vsm')).toBe(index)
  const type = await page.evaluate(([id, i]) => (window as unknown as { __sutra: Sutra }).__sutra.projects[id as string].replayer.all[(i as number) - 1].type, ['p-vsm', index])
  expect(type).toBe('audit_completed')
  await expect.poll(() => page.evaluate(() => location.hash)).toMatch(/\/r\/[^/]+\/s3\*$/)
  await expect(page.getByTestId('role-s3*').locator('[aria-pressed="true"]')).toBeVisible()
})

test('clicking an approval mark opens the approvals; a click on a mark is not a drag', async ({ page }) => {
  await finished(page, 'p-vsm')
  const approval = marks(page).and(page.locator('[data-kind="approval"]')).first()
  const index = Number(await approval.getAttribute('data-index'))
  await approval.click()
  await expect.poll(() => cursorOf(page, 'p-vsm')).toBe(index)
  await expect.poll(() => page.evaluate(() => location.hash)).toMatch(/\/approvals$/)
})

test('a dense run clusters close marks, with a count and a tooltip', async ({ page }) => {
  await finished(page, 'p-big')
  const cluster = marks(page).and(page.locator('[data-count]:not([data-count="1"])')).first()
  await expect(cluster).toBeAttached()
  const n = Number(await cluster.getAttribute('data-count'))
  expect(n).toBeGreaterThan(1)
  const total = await page.evaluate(() => (window as unknown as { __sutra: Sutra }).__sutra.projects['p-big'].replayer.all.length)
  expect(await marks(page).count()).toBeLessThan(total / 2)
  await cluster.hover()
  await expect(page.getByTestId('scrubber-mark-tip')).toContainText(`${n} marks:`)
})

for (const scheme of ['light', 'dark'] as const) {
  test(`the marks read in ${scheme} mode`, async ({ page }, info) => {
    await page.emulateMedia({ colorScheme: scheme })
    await finished(page, 'p-vsm', '/at/u-practice')
    const bar = page.getByTestId('scrubber')
    await expect(marks(page).first()).toBeVisible()
    // every mark stands out from the scrubber's background
    const panel = await bar.evaluate((el) => getComputedStyle(el).backgroundColor)
    const fills = await marks(page).evaluateAll((els) => els.map((el) => getComputedStyle(el).backgroundColor))
    for (const f of fills) expect(f).not.toBe(panel)
    await bar.screenshot({ path: info.outputPath(`scrubber-${scheme}.png`) })
  })
}
