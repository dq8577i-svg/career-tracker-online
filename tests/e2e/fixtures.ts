import { expect, test as browserTest } from '@playwright/test'
import type { BrowserContextOptions } from '@playwright/test'

type Login = { storageState: BrowserContextOptions['storageState'], headers: Record<string, string> }

export const test = browserTest.extend<{ authenticated: Login }>({
  authenticated: async ({ playwright, baseURL }, use) => {
    const session = await playwright.request.newContext({ baseURL, extraHTTPHeaders: { Origin: baseURL! } })
    try {
      const login = await session.post('/api/v1/auth/login', { data: { username: 'test-owner', password: 'synthetic suite phrase' } })
      expect(login.status()).toBe(200)
      const auth = await session.get('/api/v1/auth/session')
      await use({ storageState: await session.storageState(), headers: { Origin: baseURL!, 'X-CSRF-Token': (await auth.json()).csrf_token } })
    } finally {
      await session.dispose()
    }
  },
  storageState: async ({ authenticated }, use) => use(authenticated.storageState),
  extraHTTPHeaders: async ({ authenticated }, use) => use(authenticated.headers),
  request: async ({ playwright, baseURL, authenticated }, use) => {
    const request = await playwright.request.newContext({ baseURL, storageState: authenticated.storageState, extraHTTPHeaders: authenticated.headers })
    try { await use(request) } finally { await request.dispose() }
  },
})

export { expect }
