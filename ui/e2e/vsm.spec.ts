import { expect, test, type Page } from '@playwright/test'

// The VSM view (docs/vsm-view.md) on the mock: the generated `p-vsm` project has every
// interaction, `p-big` is a 50-unit organisation. Every wait is on app state, never on time.

type Ev = { type: string; unit_id: string | null; approval_id?: string; role?: string; [k: string]: unknown }
type Sutra = {
  source: { setWaitForUser(v: boolean): void; skipToEnd(id: string): void; playback(id: string): { finished: boolean } | null }
  projects: Record<string, { cursor: number | null; replayer: { all: Ev[] } }>
  setCursor(id: string, n: number | null): void
}
const w = (page: Page) => page.evaluateHandle(() => (window as unknown as { __sutra: Sutra }).__sutra)

/** Open a project played to the end, with the intro already seen unless asked. */
export async function finished(page: Page, id: string, hash = '', opts: { intro?: boolean } = {}) {
  if (!opts.intro) await page.addInitScript(() => localStorage.setItem('sutra.vsm-intro-seen', '1'))
  await page.goto(`/?source=mock#/p/${id}${hash}`)
  await page.waitForFunction(() => !!(window as unknown as { __sutra?: Sutra }).__sutra?.source?.playback)
  await (await w(page)).evaluate((s, id) => {
    s.source.setWaitForUser(false)
    s.source.skipToEnd(id)
  }, id)
  await page.waitForFunction((id) => !!(window as unknown as { __sutra: Sutra }).__sutra.source.playback(id)?.finished, id)
}

/** Move the replay to just after the first event matching `match` (fields compared by equality). */
export async function scrubTo(page: Page, id: string, match: Partial<Ev>) {
  const n = await (await w(page)).evaluate(
    (s, [id, match]) => {
      const all = s.projects[id].replayer.all
      const i = all.findIndex((e) => Object.entries(match).every(([k, v]) => e[k] === v))
      if (i < 0) throw new Error(`no event ${JSON.stringify(match)}`)
      s.setCursor(id, i + 1)
      return i + 1
    },
    [id, match] as const,
  )
  await page.waitForFunction(([id, n]) => (window as unknown as { __sutra: Sutra }).__sutra.projects[id].cursor === n, [id, n] as const)
  return n
}

test('the root diagram: every role, the Coordinator, a circle per child, the environment', async ({ page }) => {
  await finished(page, 'p-vsm')
  for (const r of ['s5', 's4', 's3', 's3*', 's2']) await expect(page.getByTestId(`role-${r}`)).toBeVisible()
  await expect(page.getByTestId('role-s2')).not.toHaveAttribute('data-status', 'dormant')
  for (const u of ['u-notes', 'u-practice', 'u-style']) await expect(page.getByTestId(`unit-${u}`)).toBeVisible()
  await expect(page.getByTestId('unit-u-practice')).toContainText('2 units inside')
  await expect(page.getByTestId('vsm-you')).toBeVisible()
  await expect(page.getByTestId('vsm-env')).toBeVisible()
  await expect(page.getByTestId('role-leaf')).toHaveCount(0)
})

test("a unit with no children: one Workers node, and the Coordinator has nothing to coordinate", async ({ page }) => {
  await finished(page, 'p-small')
  await expect(page.getByTestId('role-leaf')).toBeVisible()
  await expect(page.getByTestId('role-s2')).toHaveAttribute('data-status', 'dormant')
  await expect(page.getByTestId('role-s2')).toContainText('nothing to coordinate')
})

test('role states follow the events: working, waiting on you, just finished', async ({ page }) => {
  await finished(page, 'p-vsm')
  await scrubTo(page, 'p-vsm', { type: 'agent_call_started', unit_id: 'u-root', role: 's3', purpose: 'judge split' })
  await expect(page.getByTestId('role-s3')).toHaveAttribute('data-status', 'working')
  await expect(page.getByTestId('role-s3')).toContainText('judge split')
  await expect(page.getByTestId('role-s4')).not.toHaveAttribute('data-status', 'working')
  // A child's own roles light up on its circle.
  await scrubTo(page, 'p-vsm', { type: 'agent_call_started', unit_id: 'u-practice', role: 's4' })
  await expect(page.getByTestId('unit-u-practice').locator('[data-role="s4"]')).toHaveAttribute('data-status', 'working')

  await scrubTo(page, 'p-vsm', { type: 'approval_requested', approval_id: 'ap-fetch' })
  await expect(page.getByTestId('vsm-you')).toContainText('1')
  await expect(page.getByTestId('unit-u-notes')).toContainText('Waiting on you')

  await scrubTo(page, 'p-vsm', { type: 'check_recorded', unit_id: 'u-notes', passed: false })
  await expect(page.getByTestId('role-s3*')).toHaveAttribute('data-status', 'finished')
  await expect(page.getByTestId('role-s3*').getByTestId('role-outcome')).toHaveText('✗ Notes failed c2 → rework')
})

test('the right panel: a role opens its panel, the title the unit panel, You the approvals', async ({ page }) => {
  await finished(page, 'p-vsm')
  await page.getByTestId('role-s3*').getByRole('button').click()
  const panel = page.getByTestId('role-panel')
  await expect(panel).toHaveAttribute('data-role', 's3*')
  await expect(panel).toContainText('Auditor')
  await expect(panel.getByTestId('role-call')).toHaveCount(3)
  await panel.getByTestId('role-call').first().getByRole('button').click()
  await expect(panel).toContainText('Practice')

  await page.getByTestId('vsm-title').click()
  await expect(page.getByTestId('unit-detail')).toContainText('Root')

  await page.getByTestId('vsm-you').click()
  await expect(page.getByRole('tab', { name: /^Approvals/ })).toHaveAttribute('aria-selected', 'true')
})

test('the intro shows once, and comes back from the help button', async ({ page }) => {
  await finished(page, 'p-vsm', '', { intro: true })
  const intro = page.getByTestId('vsm-intro')
  await expect(intro).toBeVisible()
  await expect(intro).toContainText('Coordinator')
  await intro.getByRole('button', { name: 'Got it' }).click()
  await expect(intro).toBeHidden()
  await page.reload()
  await page.waitForFunction(() => !!(window as unknown as { __sutra?: Sutra }).__sutra?.source?.playback)
  await (await w(page)).evaluate((s) => {
    s.source.setWaitForUser(false)
    s.source.skipToEnd('p-vsm')
  })
  await expect(page.getByTestId('role-s5')).toBeVisible()
  await expect(intro).toBeHidden()
  await page.getByRole('button', { name: 'How Sutra organises work' }).click()
  await expect(intro).toBeVisible()
})

test('50 units: the root shows its 7 departments, and scrubbing the whole run stays quick', async ({ page }) => {
  await finished(page, 'p-big')
  await expect(page.locator('[data-testid^="unit-u-d"]')).toHaveCount(7)
  const ms = await (await w(page)).evaluate(async (s) => {
    const n = s.projects['p-big'].replayer.all.length
    const t0 = performance.now()
    for (let i = 1; i <= n; i += 8) {
      s.setCursor('p-big', i)
      await new Promise((r) => requestAnimationFrame(() => r(null)))
    }
    s.setCursor('p-big', null)
    return (performance.now() - t0) / Math.ceil(n / 8)
  })
  // One scrub step (fold + render) per frame-ish, even with 50 units.
  expect(ms).toBeLessThan(60)
})

test('drill in: a child circle opens its diagram, the crumbs lead back to the root', async ({ page }) => {
  await finished(page, 'p-vsm')
  await page.getByTestId('unit-u-practice').click()
  await expect(page).toHaveURL(/#\/p\/p-vsm\/at\/u-practice/)
  await expect(page.getByTestId('vsm-title')).toHaveText('Practice')
  await expect(page.getByTestId('crumb-u-root')).toHaveText('Root')
  for (const u of ['u-quiz', 'u-cards']) await expect(page.getByTestId(`unit-${u}`)).toBeVisible()
  await expect(page.getByTestId('unit-u-notes')).toHaveCount(0)
  await page.getByTestId('unit-u-quiz').click()
  await expect(page.getByTestId('crumb-u-practice')).toBeVisible()
  await expect(page.getByTestId('role-leaf')).toBeVisible()
  await page.getByTestId('crumb-u-root').click()
  await expect(page.getByTestId('vsm-title')).toHaveText('Root')
  await expect(page.getByTestId('unit-u-practice')).toBeVisible()
})

test('the mini-map: the whole tree, the open unit marked, a click opens that unit', async ({ page }) => {
  await finished(page, 'p-vsm')
  const map = page.getByTestId('minimap')
  await expect(map.locator('[data-testid^="minimap-unit-"]')).toHaveCount(6)
  await expect(map.getByTestId('minimap-unit-u-root')).toHaveAttribute('data-current', 'true')
  await map.getByTestId('minimap-unit-u-quiz').click()
  await expect(page).toHaveURL(/\/at\/u-quiz/)
  await expect(map.getByTestId('minimap-unit-u-quiz')).toHaveAttribute('data-current', 'true')
  await expect(map.getByTestId('minimap-unit-u-root')).not.toHaveAttribute('data-current', 'true')
  await expect(page.getByTestId('role-leaf')).toBeVisible()
})

test('scrubbing back before an open unit existed shows its nearest ancestor', async ({ page }) => {
  await finished(page, 'p-vsm', '/at/u-quiz')
  await expect(page.getByTestId('vsm-title')).toHaveText('Quiz')
  await scrubTo(page, 'p-vsm', { type: 'unit_created', unit_id: 'u-practice' })
  await expect(page.getByTestId('vsm-title')).toHaveText('Practice')
  await (await w(page)).evaluate((s) => s.setCursor('p-vsm', null))
  await expect(page.getByTestId('vsm-title')).toHaveText('Quiz')
})

test('the mini-map holds all 50 units of the big organisation', async ({ page }) => {
  await finished(page, 'p-big')
  await expect(page.getByTestId('minimap').locator('[data-testid^="minimap-unit-"]')).toHaveCount(50)
  await page.getByTestId('unit-u-d0').click()
  await expect(page.getByTestId('minimap-unit-u-d0')).toHaveAttribute('data-current', 'true')
  await expect(page.locator('[data-testid^="unit-u-d0-"]')).toHaveCount(6)
})
