import { randomUUID } from 'node:crypto'
import { expect, test } from './fixtures'

test('adds a scheduled interview and keeps independent completion and review', async ({ page, request }) => {
  const result = await request.post('/api/v1/jobs', {
    data: { name: '面试验收岗位', new_company: { name: '面试验收公司' } },
    headers: { 'Idempotency-Key': randomUUID() },
  })
  const { resource_id: id } = await result.json()
  await page.goto('/jobs/' + id)
  await page.getByRole('button', { name: '新增面试' }).click()
  await page.getByRole('dialog').getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('第 1 轮 · 已安排')).toBeVisible()
  await page.getByRole('button', { name: '完成', exact: true }).click()
  const drawer = page.getByRole('dialog')
  await drawer.getByLabel('实际发生时间').fill('2026-01-01T10:00')
  await drawer.getByLabel('面试结果').selectOption('PASSED')
  await drawer.getByLabel('实际面试问题').fill('第一题\n第二题')
  await drawer.getByLabel('面试复盘').fill('真实复盘内容')
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('第 1 轮 · 已完成')).toBeVisible()
  await expect(page.getByText('已收集', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: '面试记录' }).click()
  const entry = page.getByRole('region', { name: '历史' }).getByRole('article').filter({ hasText: '面试验收岗位' })
  await entry.getByRole('button', { name: '查看详情' }).click()
  await expect(page.getByRole('dialog').getByText('真实复盘内容')).toBeVisible()
})
