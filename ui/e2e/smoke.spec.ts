import { expect, test, type Page } from '@playwright/test'

// Loads each recorded fixture, plays it to the end, then scrubs back and forth through it.
const FIXTURES = [
  { id: 'p-small', units: ['u-root'] },
  { id: 'p-split', units: ['u-root', 'u-be', 'u-fe', 'u-csv', 'u-api', 'u-settle'] },
  { id: 'p-failed', units: ['u-root'] },
]

const cursorOf = (page: Page, id: string) =>
  page.evaluate((id) => (window as unknown as { __sutra: { projects: Record<string, { cursor: number | null }> } }).__sutra.projects[id]?.cursor ?? null, id)

for (const f of FIXTURES) {
  test(`${f.id}: plays to the end and scrubs`, async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))

    await page.goto(`/#/p/${f.id}`)
    await page.waitForFunction(() => 'source' in ((window as unknown as { __sutra?: object }).__sutra ?? {}))
    await page.evaluate((id) => {
      const s = (window as unknown as { __sutra: { source: { setWaitForUser(v: boolean): void; skipToEnd(id: string): void } } }).__sutra.source
      s.setWaitForUser(false)
      s.skipToEnd(id)
    }, f.id)

    for (const u of f.units) await expect(page.getByTestId(`unit-${u}`)).toBeVisible()
    const slider = page.getByRole('slider', { name: 'Replay' })
    await expect(slider).toBeVisible()
    const total = Number(await slider.getAttribute('aria-valuemax'))
    expect(total).toBeGreaterThan(10)

    // Keyboard: start, step, jump, back to live.
    await slider.focus()
    await page.keyboard.press('Home')
    expect(await cursorOf(page, f.id)).toBe(0)
    await page.keyboard.press('ArrowRight')
    await page.keyboard.press('Shift+ArrowRight')
    expect(await cursorOf(page, f.id)).toBe(11)
    await page.keyboard.press('ArrowLeft')
    expect(await cursorOf(page, f.id)).toBe(10)

    // Drag across the track: the graph follows every frame.
    const box = (await slider.boundingBox())!
    await page.mouse.move(box.x + 2, box.y + box.height / 2)
    await page.mouse.down()
    for (let i = 1; i <= 10; i++) {
      await page.mouse.move(box.x + (box.width * i) / 12, box.y + box.height / 2)
      const c = await cursorOf(page, f.id)
      expect(c).not.toBeNull()
    }
    await page.mouse.up()
    await expect(page.getByTestId('unit-u-root')).toBeVisible()

    await slider.focus()
    await page.keyboard.press('End')
    expect(await cursorOf(page, f.id)).toBeNull()
    for (const u of f.units) await expect(page.getByTestId(`unit-${u}`)).toBeVisible()

    // The side views render at the end of the run.
    for (const tab of ['Approvals', 'Timeline', 'Output', 'Activity']) {
      await page.getByRole('tab', { name: new RegExp(`^${tab}`) }).click()
    }
    expect(errors).toEqual([])
  })
}

test('settings: connectors start empty and Gmail is offered', async ({ page }) => {
  await page.goto('/#/settings')
  const box = page.getByTestId('connectors')
  await expect(box.getByText(/No connectors/)).toBeVisible()
  await box.getByRole('button', { name: /Add Gmail/ }).click()
  await expect(box.getByText('Gmail', { exact: true })).toBeVisible()
})

test('new project: starts intake under the given goal', async ({ page }) => {
  await page.goto('/#/new')
  await page.getByLabel('Goal').fill('Plan a weekend trip to Jaipur')
  await page.getByRole('button', { name: /Start intake/ }).click()
  await expect(page).toHaveURL(/#\/p\//)
  await expect(page.getByTestId('intake')).toBeVisible()
  await expect(page.getByText('Plan a weekend trip to Jaipur').first()).toBeVisible()
})
