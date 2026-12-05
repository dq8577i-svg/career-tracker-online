import { randomUUID } from 'node:crypto'
import { expect, test } from './fixtures'

test('previews current filters and downloads the same CSV scope', async ({ page, request }) => {
  await request.post('/api/v1/jobs', {
    data: { name: 'CSV验收岗位', new_company: { name: 'CSV验收公司' } },
    headers: { 'Idempotency-Key': randomUUID() },
  })
  await page.goto('/jobs?q=CSV%E9%AA%8C%E6%94%B6')
  await page.getByRole('button', { name: '导出 CSV' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('共 1 条岗位')).toBeVisible()
  const downloaded = page.waitForEvent('download')
  await dialog.getByRole('button', { name: '确认下载' }).click()
  expect((await downloaded).suggestedFilename()).toMatch(/^career-tracker-jobs-\d{8}-\d{6}\.csv$/)
})
