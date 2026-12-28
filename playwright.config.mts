import { defineConfig, devices } from '@playwright/test'
import { account, urls } from './tests/e2e/stack'

const token = 'e2e-content-token-not-for-production'
const site = (url: string, api: string) => ({
  command: 'node apps/web/dist/server/entry.mjs',
  url: `${url}/healthz`,
  env: { HOST: '127.0.0.1', PORT: new URL(url).port, ENVIRONMENT: 'production', SITE_URL: url, API_URL: api, API_CONTENT_TOKEN: token },
})

// Needs `pnpm build` first: the tests run the same files that are deployed. See tests/README.md.
export default defineConfig({
  testDir: 'tests/e2e',
  outputDir: 'reports/private/e2e',
  forbidOnly: !!process.env.CI,
  // One account and one daily AI quota, so the editor tests take turns.
  workers: 1,
  reporter: process.env.CI ? [['github'], ['list']] : 'list',
  use: {
    ...devices['Desktop Chrome'],
    locale: 'id-ID',
    timezoneId: 'Asia/Makassar',
    trace: 'retain-on-failure',
    launchOptions: { executablePath: process.env.CHROMIUM_PATH || undefined },
  },
  webServer: [
    {
      command: 'tests/e2e/server.sh',
      url: `${urls.api}/readyz`,
      timeout: 120_000,
      env: {
        ENVIRONMENT: 'test',
        DATABASE_URL: process.env.E2E_DATABASE_URL ?? '',
        API_PORT: new URL(urls.api).port,
        API_CONTENT_TOKEN: token,
        SITE_URL: urls.site,
        ADMIN_SESSION_SECRET: 'e2e-session-secret-not-for-production',
        ADMIN_COOKIE_SECURE: 'false',
        ADMIN_ALLOWED_ORIGINS: JSON.stringify([urls.api]),
        CORS_ALLOWED_ORIGINS: '[]',
        MEDIA_ALLOWED_HOSTS: '["res.cloudinary.com"]',
        MCP_ENABLED: 'false',
        AI_ENABLED: 'true',
        GEMINI_MODEL: 'e2e-model',
        GEMINI_API_KEY: 'e2e-key-never-sent',
        E2E_USERNAME: account.username,
        E2E_PASSWORD: account.password,
      },
    },
    site(urls.site, urls.api),
    // The same site with nothing behind it.
    site(urls.siteWithoutApi, 'http://127.0.0.1:9'),
  ],
})
