import { defineConfig, devices } from '@playwright/test';

/**
 * Browser tests for the built widget, on a plain HTML page, against the real
 * local API.
 *
 * These are not a second copy of the jsdom suite. jsdom cannot tell you
 * whether a shadow root actually isolates styles, whether a fixed-position
 * panel fits a 320px viewport, or whether a real CORS preflight succeeds.
 * Those are the only things tested here.
 *
 * What has to be running
 * ----------------------
 *   1. The API, with the widget boundary configured and an answer provider
 *      that composes answers:
 *
 *        AURA_ANSWER_PROVIDER=extractive \
 *          .venv/Scripts/python.exe -m uvicorn app.main:app \
 *          --app-dir apps/api --port 8001
 *
 *   2. `scripts/widget_demo.py --setup --api-port 8001`, which registers the
 *      demo widget and writes `examples/demo.html` with its id.
 *
 * The static server is started by Playwright. Its port is fixed at 4173
 * because that origin is in the widget's registered allowlist -- a different
 * port is a different origin and is refused, which is the origin check doing
 * its job rather than a broken test.
 */
export default defineConfig({
  testDir: './e2e',
  // The suite drives one shared backend and one shared demo widget; running
  // files in parallel makes the rate-limit assertions race each other.
  workers: 1,
  fullyParallel: false,
  // A real answer is a real retrieval plus a real embedding call.
  timeout: 60_000,
  expect: { timeout: 15_000 },
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:4173',
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: {
    command: 'node e2e/static-server.mjs',
    port: 4173,
    reuseExistingServer: true,
    stdout: 'ignore',
  },
});
