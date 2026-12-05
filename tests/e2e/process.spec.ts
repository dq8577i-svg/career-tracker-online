import { randomUUID } from 'node:crypto'
import { expect, test } from './fixtures'

test('records actual application in detail and moves the real job on the board', async ({ page, request }) => {
  const result = await request.post('/api/v1/jobs', {
    data: { name: '看板验收岗位', new_company: { name: '合成看板公司' } },
    headers: { 'Idempotency-Key': randomUUID() },
  })
  expect(result.status()).toBe(201)
  const { resource_id: id } = await result.json()
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto('/jobs/' + id)
  await page.getByRole('button', { name: '更新状态 / 记录投递' }).click()
  let drawer = page.getByRole('dialog')
  await drawer.getByLabel('投递渠道').fill('手工记录')
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('已确认实际投递')).toBeVisible()
  await page.getByRole('link', { name: '进度看板' }).click()
  const applied = page.locator('#APPLIED')
  await expect(applied.getByRole('link', { name: '看板验收岗位' })).toBeVisible()
  await applied.getByRole('button', { name: '更新状态' }).click()
  drawer = page.getByRole('dialog')
  await drawer.getByLabel('目标状态').selectOption('OFFER')
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.locator('#OFFER').getByRole('link', { name: '看板验收岗位' })).toBeVisible()
  await expect(applied.getByRole('link', { name: '看板验收岗位' })).toHaveCount(0)
  await page.locator('#OFFER').getByRole('link', { name: '看板验收岗位' }).click()
  await expect(page.getByText('状态变化 · 已投递 → 已获 Offer')).toBeVisible()
  await expect(page.getByRole('link', { name: '返回进度看板' })).toBeVisible()
})
