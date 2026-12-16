import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'

// One project through the real engine and VSM drivers on the FakeRunner, driven only through the UI.
// The fake script decides the questions, units and approvals, so the test reacts to what shows up
// instead of assuming names.

const WORKSPACES = process.env.SUTRA_E2E_WORKSPACES!

type Win = { __sutra: { projects: Record<string, { replayer: { length: number; head(): { project: { status: string }; units: Record<string, unknown> } } }> } }
type Head = {
  project: { status: string }
  units: Record<string, { driverFailures: { error: string }[] }>
  approvals: Record<string, { status: string }>
  approvalOrder: string[]
}
const head = (page: Page, id: string) =>
  page.evaluate((id) => {
    const p = (window as unknown as Win).__sutra.projects[id]
    if (!p) return null
    const h = p.replayer.head()
    const root = h.project.rootUnitId ? h.units[h.project.rootUnitId] : null
    return { status: h.project.status, units: Object.keys(h.units).length, children: root?.children.length ?? 0, events: p.replayer.length }
  }, id)

/** The root's diagram draws a circle per child unit, or its own Workers node when it has none. */
const drawsTheRoot = async (page: Page, id: string) => {
  const h = (await head(page, id))!
  if (h.children === 0) return (await page.getByTestId('role-leaf').count()) === 1
  return (await page.getByTestId(/^unit-/).count()) === h.children
}

const projectIdOf = (page: Page) => new URL(page.url()).hash.match(/#\/p\/([^/]+)/)?.[1] ?? ''

test.describe.configure({ mode: 'serial' })

// The VSM view's one-time intro is covered by the mock tests.
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('sutra.vsm-intro-seen', '1'))
})

test('a fresh install shows the welcome and the live source', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByTestId('welcome')).toBeVisible()
  await expect(page.getByText('No projects yet', { exact: false })).toBeVisible()
  // No mock playback controls in live mode.
  await expect(page.getByText(/^Recording/)).toHaveCount(0)
})

test('settings save to the backend and survive a reload', async ({ page }) => {
  await page.goto('/#/settings')
  const box = page.getByTestId('connectors')
  await expect(box.getByText(/No connectors/)).toBeVisible()
  await box.getByRole('button', { name: /Add Gmail/ }).click()
  const depth = page.getByLabel('Maximum depth').or(page.locator('label', { hasText: 'Maximum depth' }).locator('input'))
  await depth.fill('2')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('You have unsaved changes')).toBeHidden()
  await page.reload()
  await expect(page.locator('label', { hasText: 'Maximum depth' }).locator('input')).toHaveValue('2')
  await expect(page.getByTestId('connectors').getByText('Gmail', { exact: true })).toBeVisible()
  // Put it back so the project below runs with the defaults.
  await page.locator('label', { hasText: 'Maximum depth' }).locator('input').fill('3')
  await page.getByRole('button', { name: `Remove claude.ai Gmail` }).click()
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('You have unsaved changes')).toBeHidden()
})

test('create, answer intake, approve, and watch it run to Ready', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))

  await page.goto('/#/new')
  await page.getByLabel('Goal').fill('Build a tiny expense-splitting web app that runs on localhost')
  await page.getByText('Name, workspace and goal brief').click()
  await page.getByRole('textbox', { name: /Workspace folder/ }).fill(join(WORKSPACES, 'expenses'))
  await page.getByRole('button', { name: /Start intake/ }).click()
  await expect(page).toHaveURL(/#\/p\/p-/)
  const id = projectIdOf(page)
  await expect(page.getByTestId('intake')).toBeVisible()
  await expect(page.getByTestId('intake-steps')).toBeVisible()

  // Intake: answer whatever S5 asks (questions are optional), then approve the design.
  const answers = page.getByTestId('intake-answers')
  const decision = page.getByTestId('design-decision')
  const failure = page.getByTestId('call-failure')
  // A failed call stops intake: report the backend's own error instead of timing out.
  const stopIfFailed = async () => {
    if (!(await failure.isVisible().catch(() => false))) return
    throw new Error(`intake stopped: ${await failure.innerText()}`)
  }
  await expect(answers.or(decision).or(failure)).toBeVisible({ timeout: 60_000 })
  await stopIfFailed()
  if (await answers.isVisible()) {
    await expect(page.getByTestId('waiting-chip')).toContainText('answer')
    for (const box of await answers.locator('textarea').all()) await box.fill('University students; keep it simple.')
    await answers.getByRole('button', { name: 'Send answers' }).click()
  }
  await expect(decision.or(failure)).toBeVisible({ timeout: 60_000 })
  await stopIfFailed()
  await expect(page.getByTestId('identity-card')).toBeVisible()
  await decision.getByRole('button', { name: /Approve/ }).click()

  // The graph takes over and grows; approve anything that comes up until the project is Ready.
  await expect(page.getByTestId('intake')).toBeHidden({ timeout: 30_000 })
  await expect(page.getByTestId('role-s3')).toBeVisible()
  // Then wait on state only: either the project ends, or something needs us (an approval or a
  // driver failure). Approve, wait for that approval to resolve, repeat.
  let maxUnits = 0
  for (let round = 0; round < 50; round++) {
    const next = await page.waitForFunction(
      (id) => {
        const p = (window as unknown as Win).__sutra.projects[id]
        const h = p.replayer.head() as unknown as Head
        const pending = h.approvalOrder.find((a) => h.approvals[a].status === 'pending')
        const failed = Object.values(h.units).find((u) => u.driverFailures.length > 0)
        if (failed) return { kind: 'failed', detail: failed.driverFailures[0].error, units: Object.keys(h.units).length }
        if (pending) return { kind: 'approval', detail: pending, units: Object.keys(h.units).length }
        if (h.project.status === 'ready' || h.project.status === 'failed') return { kind: h.project.status, detail: '', units: Object.keys(h.units).length }
        return null
      },
      id,
      { timeout: 150_000, polling: 100 },
    )
    const w = (await next.jsonValue()) as { kind: string; detail: string; units: number }
    maxUnits = Math.max(maxUnits, w.units)
    if (w.kind === 'failed') throw new Error(`a driver failed: ${w.detail}`)
    if (w.kind !== 'approval') break
    await page.getByRole('tab', { name: /^Approvals/ }).click()
    // The first button approves: Allow once / Approve / the first option.
    await page.getByTestId(`approval-${w.detail}`).getByRole('button').first().click()
    await page.waitForFunction(
      ([id, a]) => ((window as unknown as Win).__sutra.projects[id].replayer.head() as unknown as Head).approvals[a].status !== 'pending',
      [id, w.detail] as const,
      { timeout: 60_000 },
    )
  }
  expect((await head(page, id))?.status).toBe('ready')
  expect(maxUnits).toBeGreaterThanOrEqual(1)
  await expect(page.getByText('Ready', { exact: true }).first()).toBeVisible()
  // The root's diagram is drawn (React Flow renders on the next frames: poll, don't count once).
  await expect.poll(() => drawsTheRoot(page, id)).toBe(true)

  // Output: deliverables and the run report are there.
  await page.getByRole('tab', { name: /^Output/ }).click()
  await expect(page.getByText('Deliverables')).toBeVisible()

  // A reload rebuilds the server's log from the backlog. Events may still arrive after Ready
  // (snapshots, the report), so compare with the server's own log, read in the same poll.
  await page.reload()
  await expect
    .poll(async () => {
      const server = await page.evaluate(async (id) => ((await (await fetch(`/api/projects/${id}/events`)).json()) as unknown[]).length, id)
      return (await head(page, id))?.events === server
    })
    .toBe(true)
  expect((await head(page, id))?.status).toBe('ready')
  await expect.poll(() => drawsTheRoot(page, id)).toBe(true)

  // The scrubber replays the live project too.
  const slider = page.getByRole('slider', { name: 'Replay' })
  await slider.focus()
  await page.keyboard.press('Home')
  await expect(slider).toHaveAttribute('aria-valuenow', '0')
  await page.keyboard.press('End')
  await expect(page.getByRole('button', { name: /Live/ }).last()).toHaveAttribute('aria-pressed', 'true')
  expect(errors).toEqual([])
})

test('the sidebar lists the project as Ready and a failed call shows a toast', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveURL(/#\/p\/p-/)
  const nav = page.getByRole('navigation', { name: 'Projects' })
  await expect(nav.getByText('Ready', { exact: true })).toBeVisible()
  // Rolling back to a commit that isn't a snapshot is refused by the server: the UI says so.
  const id = projectIdOf(page)
  await page.evaluate((id) => (window as unknown as { __sutra: { source: { rollback(p: string, c: string): Promise<unknown> } } }).__sutra.source.rollback(id, 'nope').catch(() => {}), id)
  await expect(page.getByRole('alert')).toContainText("Couldn't roll back")
})

// Needs a deliverable whose command prints for a few seconds (long enough to Stop) and exits 0:
// sutra --fake's demo has the "Ticker".
test('a deliverable runs with live output, stops, and keeps its log after a reload', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveURL(/#\/p\/p-/)
  const id = projectIdOf(page)
  await page.waitForFunction((id) => (window as unknown as Win).__sutra.projects[id]?.replayer.head().project.status === 'ready', id, { timeout: 10_000 })
  await page.getByRole('tab', { name: /^Output/ }).click()
  const runnableCard = page.locator('[data-testid^="deliverable-"]').filter({ has: page.getByRole('button', { name: 'Run' }) }).first()
  await expect(runnableCard).toBeVisible()
  // Pin the card by its id: its Run button turns into Stop while it runs.
  const cardId = (await runnableCard.getAttribute('data-testid'))!
  const card = page.getByTestId(cardId)
  const output = card.getByTestId('run-output')
  const stop = card.getByRole('button', { name: 'Stop' })
  const run = card.getByRole('button', { name: 'Run' })

  // A refused start (here the route's 409 for a multi-line command, which the manifest check
  // normally stops first) is shown on the card, not lost in a toast.
  const refusal = "'Ticker' has a command that spans several lines, which can't run reliably (put each step in setup_steps)"
  await page.route(/\/deliverables\/\d+\/run$/, (r) => r.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: refusal }) }), { times: 1 })
  await run.click()
  await expect(card.getByTestId('run-error')).toContainText(refusal)
  await expect(run).toBeEnabled()
  await card.getByTestId('run-error').getByRole('button', { name: 'Dismiss' }).click()
  await expect(card.getByTestId('run-error')).toHaveCount(0)

  // Run: the click is answered at once, then run_output frames stream into the card.
  const started = page.waitForResponse((r) => /\/deliverables\/\d+\/run$/.test(r.url()) && r.request().method() === 'POST')
  await run.click()
  const start = (await (await started).json()) as { run_id: string; kind?: string; url?: string | null }
  await expect(stop).toBeVisible()
  // A served item links to where it listens while it runs.
  if (start.kind === 'serve' && start.url) await expect(card.getByTestId('run-open')).toHaveAttribute('href', start.url)
  else await expect(card.getByTestId('run-open')).toHaveCount(0)
  await expect(output).toContainText('Running')
  // Output lines beyond the echoed commands ("$ ...") arrive while it runs.
  const outputLines = async () => (await output.locator('pre').innerText()).split('\n').filter((l) => l.trim() && !l.startsWith('$ ')).length
  await expect.poll(outputLines, { timeout: 30_000 }).toBeGreaterThanOrEqual(3)
  await expect(card.getByTestId('run-unreported')).toHaveCount(0)

  // Stop: the run ends as stopped (no exit code) and Run comes back.
  await stop.click()
  await expect(run).toBeVisible()
  await expect(output).toContainText('Stopped')

  // Run again, to the end this time.
  await run.click()
  await expect(output).toContainText('Exit 0', { timeout: 90_000 })
  const lastLine = (await output.locator('pre').innerText()).trim().split('\n').at(-1)!

  // After a reload the frames are gone: the card shows the saved log from the server.
  await page.reload()
  await page.getByRole('tab', { name: /^Output/ }).click()
  const again = page.getByTestId(cardId)
  await expect(again.getByTestId('run-output')).toContainText('Exit 0')
  await expect(again.getByTestId('run-output').locator('pre')).toContainText(lastLine)
})
