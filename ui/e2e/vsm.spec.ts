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

test('a unit that never split: only its Worker, no functions of its own', async ({ page }) => {
  await finished(page, 'p-small')
  await expect(page.getByTestId('role-leaf')).toContainText('It gets its own S2–S5 only if it splits.')
  for (const r of ['s5', 's4', 's3', 's3*', 's2']) await expect(page.getByTestId(`role-${r}`)).toHaveCount(0)
})

test('a unit whose split was just approved has its functions, and the Coordinator has nothing to coordinate yet', async ({ page }) => {
  await finished(page, 'p-vsm', '/at/u-practice')
  await scrubTo(page, 'p-vsm', { type: 'unit_kind_changed', unit_id: 'u-practice' })
  for (const r of ['s5', 's4', 's3', 's3*']) await expect(page.getByTestId(`role-${r}`)).toBeVisible()
  await expect(page.getByTestId('role-s2')).toHaveAttribute('data-status', 'dormant')
  await expect(page.getByTestId('role-s2')).toContainText('nothing to coordinate')
})

test('role states follow the events: working, waiting on you, just finished', async ({ page }) => {
  await finished(page, 'p-vsm')
  await scrubTo(page, 'p-vsm', { type: 'agent_call_started', unit_id: 'u-root', role: 's3', purpose: 'judge split' })
  await expect(page.getByTestId('role-s3')).toHaveAttribute('data-status', 'working')
  await expect(page.getByTestId('role-s3')).toContainText('judge split')
  await expect(page.getByTestId('role-s4')).not.toHaveAttribute('data-status', 'working')
  // Practice is still a worker: the root's Strategist acts for it, and its circle has one light.
  await scrubTo(page, 'p-vsm', { type: 'agent_call_started', unit_id: 'u-practice', role: 's4' })
  await expect(page.getByTestId('role-s4')).toHaveAttribute('data-status', 'working')
  await expect(page.getByTestId('role-s4').getByTestId('role-about')).toHaveText('about S1.2')
  await expect(page.getByTestId('unit-u-practice').locator('[data-role]')).toHaveCount(1)
  await expect(page.getByTestId('vsm-view')).toContainText('3 workers')
  // Once it has split, its own functions light up on its circle.
  await scrubTo(page, 'p-vsm', { type: 'agent_call_started', unit_id: 'u-practice', role: 's2' })
  await expect(page.getByTestId('unit-u-practice').locator('[data-role="s2"]')).toHaveAttribute('data-status', 'working')
  await expect(page.getByTestId('vsm-view')).toContainText('3 units, 1 viable')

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
  await expect(page.getByTestId('vsm-title')).toHaveText('S1.2 Practice')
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
  await expect(page.getByTestId('vsm-title')).toHaveText('S1.2.1 Quiz')
  await scrubTo(page, 'p-vsm', { type: 'unit_created', unit_id: 'u-practice' })
  await expect(page.getByTestId('vsm-title')).toHaveText('S1.2 Practice')
  await (await w(page)).evaluate((s) => s.setCursor('p-vsm', null))
  await expect(page.getByTestId('vsm-title')).toHaveText('S1.2.1 Quiz')
})

test('the mini-map holds all 50 units of the big organisation', async ({ page }) => {
  await finished(page, 'p-big')
  await expect(page.getByTestId('minimap').locator('[data-testid^="minimap-unit-"]')).toHaveCount(50)
  await page.getByTestId('unit-u-d0').click()
  await expect(page.getByTestId('minimap-unit-u-d0')).toHaveAttribute('data-current', 'true')
  await expect(page.locator('[data-testid^="unit-u-d0-"]')).toHaveCount(6)
})

// ---------------------------------------------------------------- stage c: pulses on the lines

/** Step the replay onto the nth event matching `match`: one event of change, so it animates. */
async function stepOnto(page: Page, id: string, match: Partial<Ev>, nth = 0) {
  const n = await (await w(page)).evaluate(
    (s, [id, match, nth]) => {
      const all = s.projects[id].replayer.all
      const hits = all.flatMap((e, i) => (Object.entries(match).every(([k, v]) => e[k] === v) ? [i] : []))
      if (hits[nth] === undefined) throw new Error(`no event ${JSON.stringify(match)} #${nth}`)
      return hits[nth] + 1
    },
    [id, match, nth] as const,
  )
  const at = async (k: number) => {
    await (await w(page)).evaluate((s, [id, k]) => s.setCursor(id, k), [id, k] as const)
    await page.waitForFunction(([id, k]) => (window as unknown as { __sutra: Sutra }).__sutra.projects[id].cursor === k, [id, k] as const)
    // Renders are coalesced per frame: wait until the diagram has drawn this step.
    await expect(page.getByTestId('vsm-view')).toHaveAttribute('data-count', String(k))
  }
  await at(n - 1)
  await at(n)
}

const label = (page: Page, edge: string) => page.locator(`[data-testid="pulse-label"][data-edge="${edge}"]`)

test('pulse: a contract goes down from the Manager to the child', async ({ page }) => {
  await finished(page, 'p-vsm')
  await stepOnto(page, 'p-vsm', { type: 'contract_signed', unit_id: 'u-notes' })
  await expect(label(page, 'cmd:u-notes')).toHaveText('contract')
  await expect(page.getByTestId('pulse-dot')).toHaveCount(1)
  // The label goes after about two seconds.
  await expect(label(page, 'cmd:u-notes')).toHaveCount(0, { timeout: 4000 })
})

test('pulse: a submission goes up from the child to the Manager', async ({ page }) => {
  await finished(page, 'p-vsm')
  await stepOnto(page, 'p-vsm', { type: 'deliverable_submitted', unit_id: 'u-style' })
  await expect(label(page, 'cmd:u-style')).toHaveText('submitted: Stylesheet ready')
})

test('pulse: the Auditor fails Notes', async ({ page }) => {
  await finished(page, 'p-vsm')
  await stepOnto(page, 'p-vsm', { type: 'audit_completed', unit_id: 'u-root' })
  await expect(label(page, 'audit')).toHaveText('✗ Notes failed c2')
  await expect(label(page, 'audit')).toHaveAttribute('data-tone', 'bad')
  // Jumping past the later pass clears the label: it would be stale.
  await scrubTo(page, 'p-vsm', { type: 'algedonic_signal_raised' })
  await expect(page.getByTestId('pulse-label')).toHaveCount(0)
  await expect(page.getByTestId('role-s3*').getByTestId('role-outcome')).toContainText('passed')
})

test('pulse: rework goes down to the unit', async ({ page }) => {
  await finished(page, 'p-vsm')
  await stepOnto(page, 'p-vsm', { type: 'rework_routed' })
  await expect(label(page, 'cmd:u-notes')).toContainText('✗ rework: Add a sources section')
})

test('pulse: the Auditor passes Notes after the rework', async ({ page }) => {
  await finished(page, 'p-vsm')
  await stepOnto(page, 'p-vsm', { type: 'audit_completed', unit_id: 'u-root' }, 1)
  await expect(label(page, 'audit')).toHaveText('✓ Notes passed 2/2')
  await expect(label(page, 'audit')).toHaveAttribute('data-tone', 'good')
})

test('pulse: a child asks to split', async ({ page }) => {
  await finished(page, 'p-vsm')
  await stepOnto(page, 'p-vsm', { type: 'split_proposed', unit_id: 'u-practice' })
  await expect(label(page, 'cmd:u-practice')).toHaveText('asks to split into 2')
})

test('pulse: the split is approved', async ({ page }) => {
  await finished(page, 'p-vsm')
  await stepOnto(page, 'p-vsm', { type: 'split_decided', unit_id: 'u-practice' })
  await expect(label(page, 'cmd:u-practice')).toHaveText('✓ split approved')
})

test('pulse: an alarm from two levels down goes straight to You, in red', async ({ page }) => {
  await finished(page, 'p-vsm')
  await stepOnto(page, 'p-vsm', { type: 'algedonic_signal_raised' })
  await expect(label(page, 'alarm')).toHaveText('alarm: low on turns')
  await expect(label(page, 'alarm')).toHaveAttribute('data-tone', 'signal')
})

test('pulse: an approval goes up to You', async ({ page }) => {
  await finished(page, 'p-vsm')
  await stepOnto(page, 'p-vsm', { type: 'approval_requested', approval_id: 'ap-fetch' })
  await expect(label(page, 'you')).toHaveText('approval: Fetch the AQA syllabus')
})

test('pulse: inside Practice, the Coordinator raises a conflict with both children', async ({ page }) => {
  await finished(page, 'p-vsm', '/at/u-practice')
  await stepOnto(page, 'p-vsm', { type: 'conflict_raised' })
  await expect(label(page, 'co:u-quiz')).toHaveText('conflict: Numbering vs titles')
  await expect(label(page, 'co:u-cards')).toHaveText('conflict: Numbering vs titles')
})

test('no pulses for a jump, and no moving dot under reduced motion', async ({ page }) => {
  await finished(page, 'p-vsm')
  await scrubTo(page, 'p-vsm', { type: 'rework_routed' })
  await expect(page.getByTestId('role-s3')).toBeVisible()
  await expect(page.getByTestId('pulse-label')).toHaveCount(0)

  await page.emulateMedia({ reducedMotion: 'reduce' })
  await stepOnto(page, 'p-vsm', { type: 'contract_signed', unit_id: 'u-notes' })
  await expect(label(page, 'cmd:u-notes')).toHaveText('contract')
  await expect(page.getByTestId('pulse-dot')).toHaveCount(0)
})

test('hovering a line shows its recent messages in full', async ({ page }) => {
  await finished(page, 'p-vsm')
  await page.locator('[data-hit="you"]').hover({ force: true })
  const card = page.getByTestId('edge-card')
  await expect(card).toHaveAttribute('data-edge', 'you')
  await expect(card).toContainText('You ↔ Policy')
  await expect(card).toContainText('Quiz writing and flashcards are different crafts, so each got its own unit.')
  await expect(card).toContainText('You approved "Flashcards is low on turns"')
  await page.mouse.move(5, 5)
  await expect(card).toBeHidden()
})

// ---------------------------------------------------------------- the live step line (d)

test('the step line shows the newest step at the replay position: stored steps, then live ones', async ({ page }) => {
  await finished(page, 'p-vsm', '/at/u-notes')
  type Step = { ts: string; summary: string; index?: number }
  const info = await (await w(page)).evaluate(async (s) => {
    const all = s.projects['p-vsm'].replayer.all
    const start = all.find((e) => e.type === 'agent_call_started' && e.unit_id === 'u-notes' && e.role === 'leaf')!
    const resolved = all.find((e) => e.type === 'approval_resolved' && e.approval_id === 'ap-fetch')!
    const callId = start.call_id as string
    const stored = await (s.source as unknown as { callSteps(p: string, c: string): Promise<Step[]> }).callSteps('p-vsm', callId)
    return { callId, startTs: start.ts as string, resolvedTs: resolved.ts as string, stored, start: all.indexOf(start) + 1, resolved: all.indexOf(resolved) + 1 }
  })
  // What the line should show at a time: the newest stored step at or before it.
  const newest = (at: string) => info.stored.filter((x) => Date.parse(x.ts) <= Date.parse(at)).at(-1)?.summary ?? null
  const expected = newest(info.resolvedTs)
  expect(expected).not.toBeNull()
  const line = page.getByTestId('role-leaf').getByTestId('role-step')

  await (await w(page)).evaluate((s, n) => s.setCursor('p-vsm', n), info.resolved)
  await expect(line).toContainText(expected!)
  // At the call's first event, nothing had happened yet (or only the earliest steps).
  await (await w(page)).evaluate((s, n) => s.setCursor('p-vsm', n), info.start)
  const early = newest(info.startTs)
  if (early) await expect(line).toContainText(early)
  else await expect(line).toHaveCount(0)

  // A step streamed live joins the stored ones.
  await (await w(page)).evaluate((s, i) => {
    const store = s as unknown as { steps: Record<string, unknown[]>; emit(): void }
    ;(store.steps[i.callId] ??= []).push({ project_id: 'p-vsm', unit_id: 'u-notes', role: 'leaf', call_id: i.callId, ts: i.resolvedTs, kind: 'tool', tool: 'WebFetch', summary: 'Streamed: WebFetch https://www.aqa.org.uk/', index: 9999 })
    store.emit()
  }, info)
  await (await w(page)).evaluate((s, n) => s.setCursor('p-vsm', n), info.resolved)
  await expect(line).toContainText('Streamed: WebFetch')
  // Once the call finishes, the line goes.
  await (await w(page)).evaluate((s) => s.setCursor('p-vsm', null))
  await expect(page.getByTestId('role-leaf').getByTestId('role-step')).toHaveCount(0)
})

// ---------------------------------------------------------------- stage e: splits and the environment strip

test('a split: the new units grow out of the Workers node, and a jump draws them in place', async ({ page }) => {
  await finished(page, 'p-vsm', '/at/u-practice')
  await stepOnto(page, 'p-vsm', { type: 'unit_created', unit_id: 'u-quiz' })
  await expect(page.getByTestId('unit-u-quiz')).toHaveAttribute('data-enter', 'grow')
  await expect(page.getByTestId('role-leaf')).toHaveCount(0)
  await expect(page.getByTestId('role-s2')).not.toHaveAttribute('data-status', 'dormant')

  await scrubTo(page, 'p-vsm', { type: 'conflict_raised' })
  await expect(page.getByTestId('unit-u-cards')).toBeVisible()
  await (await w(page)).evaluate((s) => s.setCursor('p-vsm', null))
  await scrubTo(page, 'p-vsm', { type: 'split_decided' })
  await expect(page.getByTestId('role-leaf')).toBeVisible()
  await scrubTo(page, 'p-vsm', { type: 'conflict_raised' })
  await expect(page.getByTestId('unit-u-quiz')).not.toHaveAttribute('data-enter', 'grow')
})

test('the environment strip: the unit\'s output files open in their app, and outbound actions show their answer', async ({ page }) => {
  await finished(page, 'p-vsm', '/at/u-notes')
  const env = page.getByTestId('vsm-env')
  await expect(env.getByTestId('env-file')).toHaveText(['output/notes.md'])
  await expect(env.getByTestId('env-action')).toHaveCount(1)
  await expect(env.getByTestId('env-action')).toContainText('WebFetch')
  await expect(env.getByTestId('env-action')).toContainText('www.aqa.org.uk')
  await expect(env.getByTestId('env-action')).toHaveAttribute('data-status', 'approved')
  await env.getByTestId('env-file').getByRole('button').first().click()
  const calls = await (await w(page)).evaluate((s) => (s.source as unknown as { fileCalls: { kind: string; path: string; unitId?: string | null }[] }).fileCalls)
  expect(calls.at(-1)).toMatchObject({ path: 'output/notes.md' })

  // While Notes waits for the permission, the root's strip shows it waiting on you.
  await scrubTo(page, 'p-vsm', { type: 'approval_requested', approval_id: 'ap-fetch' })
  await page.getByTestId('crumb-u-root').click()
  await expect(page.getByTestId('vsm-env').getByTestId('env-action')).toHaveAttribute('data-status', 'pending')
  await expect(page.getByTestId('vsm-env').getByTestId('env-action')).toContainText('waiting on you')
  await expect(page.getByTestId('vsm-env').getByTestId('env-file')).toHaveCount(0)
})
