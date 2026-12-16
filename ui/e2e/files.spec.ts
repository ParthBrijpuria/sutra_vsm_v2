import { expect, test, type Page } from '@playwright/test'

// File chips in a unit's Outputs and on deliverable cards, against the mock source (which records
// every Open / Show in folder instead of opening anything).
type FileCall = { action: string; projectId: string; path?: string; unitId?: string | null; index?: number }
type Mock = {
  fileCalls: FileCall[]
  setWaitForUser(v: boolean): void
  skipToEnd(id: string): void
  playback(id: string): { finished: boolean } | null
  player(id: string): { emit(e: Record<string, unknown>): void }
}
const mock = (page: Page) => page.evaluateHandle(() => (window as unknown as { __sutra: { source: Mock } }).__sutra.source)
const calls = (page: Page) => page.evaluate(() => (window as unknown as { __sutra: { source: Mock } }).__sutra.source.fileCalls)

async function finished(page: Page, hash: string) {
  await page.goto(`/?source=mock#${hash}`)
  await page.waitForFunction(() => !!(window as unknown as { __sutra?: { source?: Mock } }).__sutra?.source?.playback)
  await (await mock(page)).evaluate((s) => {
    s.setWaitForUser(false)
    s.skipToEnd('p-small')
  })
  await page.waitForFunction(() => !!(window as unknown as { __sutra: { source: Mock } }).__sutra.source.playback('p-small')?.finished)
}

test('outputs: a file chip opens on click; its menu shows the folder and copies the path', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await finished(page, '/p/p-small/u/u-root')
  await page.getByRole('tab', { name: 'Outputs' }).click()
  const chip = page.getByTestId('unit-detail').getByTestId('file-chip').filter({ hasText: 'output/report.md' }).first()

  await chip.getByRole('button', { name: 'Open output/report.md' }).click()
  await expect.poll(() => calls(page)).toEqual([{ action: 'open', projectId: 'p-small', path: 'output/report.md', unitId: 'u-root' }])

  await chip.getByRole('button', { name: 'More actions for output/report.md' }).click()
  await page.getByRole('menuitem', { name: 'Show in folder' }).click()
  await expect.poll(async () => (await calls(page)).at(-1)).toEqual({ action: 'reveal', projectId: 'p-small', path: 'output/report.md', unitId: 'u-root' })

  await chip.getByRole('button', { name: 'More actions for output/report.md' }).click()
  await page.getByRole('menuitem', { name: 'Copy path' }).click()
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('output/report.md')
})

test("outputs: a file that would run is refused with the server's reason and Show in folder", async ({ page }) => {
  await finished(page, '/p/p-small/u/u-root')
  await (await mock(page)).evaluate((s) =>
    s.player('p-small').emit({ type: 'deliverable_submitted', unit_id: 'u-root', summary: 'Build script added', paths: ['output/build.sh'] }),
  )
  await page.getByRole('tab', { name: 'Outputs' }).click()
  await page.getByTestId('unit-detail').getByRole('button', { name: 'Open output/build.sh' }).click()
  const toast = page.getByRole('alert').filter({ hasText: "Sutra won't open build.sh" })
  await expect(toast).toContainText('This file would run, not open')
  expect(await calls(page)).toEqual([])
  await toast.getByRole('button', { name: 'Show in folder' }).click()
  await expect(toast).toBeHidden()
  await expect.poll(() => calls(page)).toEqual([{ action: 'reveal', projectId: 'p-small', path: 'output/build.sh', unitId: 'u-root' }])
})

test('deliverables: a document opens in its default app; its path is a file chip too', async ({ page }) => {
  await finished(page, '/p/p-small')
  await page.getByRole('tab', { name: /^Output/ }).click()
  const card = page.getByTestId('deliverable-0')
  await card.getByTestId('deliverable-open').click()
  await expect(page.getByRole('status').filter({ hasText: 'Opened Report in its default app' })).toBeVisible()
  await card.getByRole('button', { name: 'Open output/report.md' }).click()
  await expect.poll(() => calls(page)).toEqual([
    { action: 'open-deliverable', projectId: 'p-small', index: 0 },
    { action: 'open', projectId: 'p-small', path: 'output/report.md', unitId: 'u-root' },
  ])
})
