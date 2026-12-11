import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./tests",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 45000,
  expect: { timeout: 8000 },
  use: {
    baseURL: "http://127.0.0.1:8915",
    browserName: "chromium",
    headless: true,
    launchOptions: { chromiumSandbox: true },
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
  webServer: [
    {
      command:
        ".venv/bin/python -m scripts.run_local --home .artifacts/browser-workspace --port 8915 --source-port 8916 --crm-port 8917",
      cwd: "..",
      url: "http://127.0.0.1:8915/api/health",
      reuseExistingServer: false,
      timeout: 30000,
    },
    {
      command:
        ".venv/bin/python -m http.server 8919 --bind 127.0.0.1 --directory .artifacts/showcase-site",
      cwd: "..",
      url: "http://127.0.0.1:8919",
      reuseExistingServer: false,
      timeout: 20000,
    },
  ],
});
