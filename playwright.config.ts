import { defineConfig, devices } from '@playwright/test'

const baseURL = process.env.CAREER_TEST_URL
if (!baseURL || !/^http:\/\/127\.0\.0\.1:\d+$/.test(baseURL)) {
  throw new Error('Run scripts/test-browser.ps1 to start an isolated local instance')
}

export default defineConfig({
  testDir: './tests/e2e',
  forbidOnly: true,
  use: { ...devices['Desktop Chrome'], baseURL, trace: 'off' },
})
