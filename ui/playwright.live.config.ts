import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { defineConfig, devices } from '@playwright/test'

/**
 * End to end against the real backend with the FakeRunner: `sutra --fake` serves ui/dist and the API.
 * Run with `npm run e2e:live` (builds the UI first). Each run gets a fresh SUTRA_HOME and workspace root.
 *
 * SUTRA_FAKE_CMD overrides the server command; it must listen on SUTRA_E2E_PORT (default 8399).
 */
const PORT = Number(process.env.SUTRA_E2E_PORT ?? 8399)
const root = mkdtempSync(join(tmpdir(), 'sutra-e2e-'))
process.env.SUTRA_E2E_WORKSPACES = join(root, 'work')

export default defineConfig({
  testDir: 'e2e-live',
  timeout: 180_000,
  expect: { timeout: 20_000 },
  workers: 1,
  reporter: [['list']],
  use: { baseURL: `http://127.0.0.1:${PORT}`, trace: 'retain-on-failure', viewport: { width: 1440, height: 900 } },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } }],
  webServer: {
    command: process.env.SUTRA_FAKE_CMD ?? `uv run sutra --fake --no-browser --skip-check --port ${PORT}`,
    cwd: '..',
    url: `http://127.0.0.1:${PORT}/api/health`,
    env: { SUTRA_HOME: join(root, 'home'), PYTHONUTF8: '1' },
    reuseExistingServer: false,
    timeout: 120_000,
    stdout: 'pipe',
    stderr: 'pipe',
  },
})
