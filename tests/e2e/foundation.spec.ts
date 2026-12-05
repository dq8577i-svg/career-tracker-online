import { expect, test } from './fixtures'

test('loads the built React page and reaches health on the same origin', async ({ page }) => {
  const errors: Error[] = []
  page.on('pageerror', error => errors.push(error))
  const dashboard = page.waitForResponse(response => response.url().includes('/api/v1/dashboard'))
  await page.goto('/workspace')
  await expect(page.getByRole('heading', { name: '工作台' })).toBeVisible()
  const response = await dashboard
  expect(new URL(response.url()).origin).toBe(new URL(page.url()).origin)
  expect(response.ok()).toBe(true)
  expect(typeof (await response.json()).total).toBe('number')
  expect(await (await page.request.get('/api/health')).json()).toEqual({ status: 'ok' })
  expect(errors).toEqual([])
})
