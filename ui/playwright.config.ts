import { defineConfig, devices } from '@playwright/test'

// E2E_PORT lets several checkouts run the mock e2e at once.
const PORT = Number(process.env.E2E_PORT ?? 5287)

/**
 * Smoke test on the recorded fixtures. It runs against a production build served by `vite preview`
 * (tests open it with `?source=mock`), not the dev server: no on-demand compiling or dependency
 * re-optimisation reloading the page mid-test, so timing can't make it flaky.
 */
export default defineConfig({
  testDir: 'e2e',
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: true,
  workers: process.env.CI ? 2 : 3,
  reporter: [['list']],
  use: { baseURL: `http://127.0.0.1:${PORT}`, trace: 'retain-on-failure' },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } }],
  webServer: {
    command: `npm run build && npx vite preview --port ${PORT} --strictPort --host 127.0.0.1`,
    url: `http://127.0.0.1:${PORT}`,
    reuseExistingServer: false,
    timeout: 180_000,
  },
})
