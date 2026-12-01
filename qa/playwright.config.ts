// Author: benoitmarsot

import { defineConfig, devices } from "@playwright/test";

// One id per execution; workers inherit it so every record created in a run shares the prefix.
process.env.QA_RUN_ID ??= new Date().toISOString().replace(/[-:]/g, "").replace(/\..+/, "").replace("T", "-");
const out = "results/latest";

export default defineConfig({
  testDir: "tests",
  outputDir: `${out}/artifacts`,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  // The suites post to a shared ledger and exercise ordered workflows, so run serially.
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [
    ["list"],
    ["json", { outputFile: `${out}/results.json` }],
    ["junit", { outputFile: `${out}/junit.xml` }],
    ["html", { outputFolder: `${out}/html`, open: "never" }],
  ],
  use: {
    baseURL: process.env.QA_WEB_URL ?? "http://localhost:5173",
    // Local Keycloak uses a self-signed certificate; this applies only to the test browser.
    ignoreHTTPSErrors: true,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "off",
  },
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/ },
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1600, height: 1000 } },
      dependencies: ["setup"],
    },
  ],
});
