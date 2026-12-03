import { defineConfig } from "@playwright/test"
export default defineConfig({
  testDir: "tests",
  timeout: 90000,
  expect: { timeout: 30000 },
  workers: 1,
  use: {
    baseURL: process.env.PHARMARADAR_URL || "http://127.0.0.1:8643",
    channel: process.env.PHARMARADAR_BROWSER || undefined,
    viewport: { width: 1440, height: 900 },
  },
})
