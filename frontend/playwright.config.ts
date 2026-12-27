import { defineConfig, devices } from "@playwright/test";

/** Offline E2E: local API (fake model, throwaway store) + Vite, on ports separate from `make dev`. */
const API = "http://127.0.0.1:8100";
const WEB = "http://127.0.0.1:5180";
const store = "../.localdata/e2e";

export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  globalSetup: "./e2e/global-setup.ts",
  use: { baseURL: WEB, trace: "retain-on-failure", ...devices["Desktop Chrome"] },
  webServer: [
    {
      command:
        `rm -rf ${store} && cd .. && DD_ENV=local DD_MODEL_MODE=fake DD_STORAGE=local DD_LOCAL_DIR=.localdata/e2e ` +
        `DD_ALLOWED_ORIGIN=${WEB} DD_LOCAL_API_BASE=${API} PYTHONPATH=backend:. ` +
        `uv run uvicorn api.handler:local_app --factory --host 127.0.0.1 --port 8100 --no-access-log`,
      url: `${API}/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `VITE_AUTH_MODE=local VITE_API_BASE=${API} npx vite --host 127.0.0.1 --port 5180 --strictPort`,
      url: WEB,
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
