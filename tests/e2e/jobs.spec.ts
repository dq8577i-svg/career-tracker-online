import { expect, test } from './fixtures'
import { randomUUID } from 'node:crypto'

test('shows the exact duplicate list and permits a confirmed create', async ({ page, request }) => {
  const first = await request.post('/api/v1/jobs', {
    data: { name: '待确认岗位', new_company: { name: '待确认公司' } },
    headers: { 'Idempotency-Key': randomUUID() },
  })
  expect(first.status()).toBe(201)
  await page.goto('/jobs')
  await page.getByRole('button', { name: '新增岗位' }).click()
  const drawer = page.getByRole('dialog')
  await drawer.getByRole('textbox', { name: '岗位名称' }).fill('待确认岗位')
  await drawer.getByRole('textbox', { name: '公司名称' }).fill('待确认公司')
  await drawer.getByRole('button', { name: /待确认公司/ }).click()
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(drawer.getByRole('region', { name: '本次疑似重复匹配' })).toContainText('待确认岗位')
  await drawer.getByRole('button', { name: '仍然录入' }).click()
  await expect(page.getByRole('heading', { name: '待确认岗位' })).toBeVisible()
})

test('cancels, rechecks changed matches, and keeps the draft and retry key', async ({ page, request }) => {
  const key = () => ({ 'Idempotency-Key': randomUUID() })
  const original = await request.post('/api/v1/jobs', {
    data: { name: '重复回归岗位', new_company: { name: '重复回归公司' } }, headers: key(),
  })
  expect(original.status()).toBe(201)
  const { resource_id: originalId } = await original.json()
  const { company_id: companyId } = await (await request.get('/api/v1/jobs/' + originalId)).json()
  const list = async () => (await (await request.get('/api/v1/jobs?q=' + encodeURIComponent('重复回归岗位'))).json()).total

  await page.goto('/jobs')
  await page.getByRole('button', { name: '新增岗位' }).click()
  const drawer = page.getByRole('dialog')
  const region = drawer.getByRole('region', { name: '本次疑似重复匹配' })
  await drawer.getByRole('textbox', { name: '岗位名称' }).fill('重复回归岗位')
  await drawer.getByRole('textbox', { name: '公司名称' }).fill('重复回归公司')
  await drawer.getByRole('button', { name: /重复回归公司/ }).click()
  await drawer.getByRole('textbox', { name: '城市', exact: true }).fill('上海')
  const save = drawer.getByRole('button', { name: '保存', exact: true })
  const confirmation = drawer.getByRole('button', { name: '仍然录入' })
  await save.click()
  await expect(region.getByRole('link')).toHaveCount(1)
  await expect(region).toContainText('已有岗位')
  await expect(region).toContainText('本次录入')
  await drawer.getByRole('button', { name: '返回编辑' }).click()
  await expect(region).toHaveCount(0)
  expect(await list()).toBe(1)

  await save.click()
  await expect(region.getByRole('link')).toHaveCount(1)
  await drawer.getByRole('button', { name: '返回编辑' }).click()
  await drawer.getByText('来源与个人备注（选填）').click()
  await drawer.getByRole('textbox', { name: '个人备注' }).fill('编辑后保留的文本')
  await expect(region).toHaveCount(0)
  await save.click()
  await expect(region.getByRole('link')).toHaveCount(1)

  const draft = { name: '重复回归岗位', company_id: companyId, city: '北京' }
  const secondPrompt = await request.post('/api/v1/jobs', { data: draft, headers: key() })
  expect(secondPrompt.status()).toBe(409)
  const token = (await secondPrompt.json()).duplicate_confirmation.token
  const inserted = await request.post('/api/v1/jobs', {
    data: { ...draft, confirm_possible_duplicate: true, duplicate_confirmation_token: token }, headers: key(),
  })
  expect(inserted.status()).toBe(201)
  await confirmation.click()
  await expect(region.getByRole('link')).toHaveCount(2)
  await expect(drawer.getByRole('alert')).toContainText('已变化')

  const endpoint = '**/api/v1/jobs'
  const confirmKeys: (string | undefined)[] = []
  await page.route(endpoint, async route => {
    if (route.request().method() !== 'POST') return route.continue()
    confirmKeys.push(route.request().headers()['idempotency-key'])
    if (confirmKeys.length === 1) await route.abort()
    else if (confirmKeys.length === 2) {
      expect((await route.fetch()).status()).toBe(201)
      await route.abort()
    }
    else await route.continue()
  })
  await confirmation.click()
  await expect(drawer.getByRole('alert')).toContainText('无法连接本地服务')
  await expect(region).toContainText('上海')
  await confirmation.click()
  await expect(drawer.getByRole('alert')).toContainText('无法连接本地服务')
  expect(await list()).toBe(3)
  await confirmation.click()
  await expect(page.getByRole('heading', { name: '重复回归岗位' })).toBeVisible()
  await expect(page.getByText('编辑后保留的文本', { exact: true })).toBeVisible()
  expect(confirmKeys).toHaveLength(3)
  expect(confirmKeys[0]).toBeTruthy()
  expect(confirmKeys[0]).toBe(confirmKeys[1])
  expect(confirmKeys[0]).toBe(confirmKeys[2])
  expect(await list()).toBe(3)
})

test('creates, reopens, searches, archives, and restores a real job', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto('/jobs')
  await page.getByRole('button', { name: '新增岗位' }).click()
  const drawer = page.getByRole('dialog')
  await drawer.getByLabel('岗位名称', { exact: true }).fill('合成验收岗位')
  await drawer.getByLabel('公司名称', { exact: true }).fill('合成验收公司')
  await drawer.getByLabel('城市', { exact: true }).fill('上海')
  await drawer.getByLabel('原始 JD', { exact: true }).fill('第一行\n第二行')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page).toHaveURL(/\/jobs\/\d+$/)
  await expect(page.getByRole('heading', { name: '合成验收岗位' })).toBeVisible()
  await page.reload()
  await expect(page.getByText('第一行 第二行')).toBeVisible()
  await expect(page.getByText('合成验收公司', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: '返回岗位机会' }).click()
  await page.getByLabel('关键词').fill('合成验收公司')
  await page.getByRole('button', { name: '筛选', exact: true }).click()
  await expect(page.getByRole('link', { name: '合成验收岗位' })).toBeVisible()
  await page.getByRole('link', { name: '合成验收岗位' }).click()
  await expect(page.getByRole('heading', { name: '合成验收岗位' })).toBeVisible()
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)
  expect(overflow).toBe(false)

  await page.getByRole('button', { name: '归档岗位' }).click()
  await page.getByRole('button', { name: '确认归档' }).click()
  await expect(page.getByRole('button', { name: '恢复岗位' })).toBeVisible()
  await page.getByRole('button', { name: '恢复岗位' }).click()
  await page.getByRole('button', { name: '确认恢复' }).click()
  await expect(page.getByRole('button', { name: '归档岗位' })).toBeVisible()
  await page.getByRole('link', { name: '返回岗位机会' }).click()
  await expect(page.getByLabel('关键词')).toHaveValue('合成验收公司')
})

test('keeps the edit draft and compares current data after a stale save', async ({ page, request }) => {
  const created = await request.post('/api/v1/jobs', {
    data: { name: '合成冲突岗位', city: '上海', new_company: { name: '合成冲突公司' } },
    headers: { 'Idempotency-Key': randomUUID() },
  })
  expect(created.status()).toBe(201)
  const { resource_id: id } = await created.json()
  await page.goto('/jobs/' + id)
  await page.getByRole('button', { name: '编辑岗位' }).click()
  const drawer = page.getByRole('dialog')
  await drawer.getByLabel('城市', { exact: true }).fill('广州')
  const edited = await request.patch('/api/v1/jobs/' + id, {
    data: { city: '北京', salary_raw: '新薪资' },
    headers: { 'Idempotency-Key': randomUUID(), 'X-Expected-Version': '1' },
  })
  expect(edited.status()).toBe(200)
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(drawer.getByRole('alert')).toContainText('记录已有更新')
  await expect(drawer.getByLabel('城市', { exact: true })).toHaveValue('广州')
  await drawer.getByRole('button', { name: '读取最新版本' }).click()
  await expect(drawer.getByRole('status')).toContainText('北京')
  await drawer.getByRole('button', { name: '确认保存' }).click()
  await expect(page.getByText('广州', { exact: true })).toBeVisible()
  await expect(page.getByText('新薪资', { exact: true })).toBeVisible()
})

test('does not submit untouched structured salary when confirming a stale city edit', async ({ page, request }) => {
  const base = { type: 'fixed', currency: 'CNY', period: 'month' }
  const created = await request.post('/api/v1/jobs', {
    data: { name: '合成薪资冲突岗位', city: '上海', new_company: { name: '合成薪资冲突公司' },
      salary: { ...base, min: '1000000', max: '1000000' } },
    headers: { 'Idempotency-Key': randomUUID() },
  })
  expect(created.status()).toBe(201)
  const { resource_id: id } = await created.json()
  await page.goto('/jobs/' + id)
  await page.getByRole('button', { name: '编辑岗位' }).click()
  const drawer = page.getByRole('dialog')
  await drawer.getByLabel('城市', { exact: true }).fill('杭州')
  const edited = await request.patch('/api/v1/jobs/' + id, {
    data: { salary: { ...base, min: '3000000', max: '3000000' } },
    headers: { 'Idempotency-Key': randomUUID(), 'X-Expected-Version': '1' },
  })
  expect(edited.status()).toBe(200)
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(drawer.getByRole('alert')).toContainText('记录已有更新')
  await drawer.getByRole('button', { name: '读取最新版本' }).click()
  const patch = page.waitForRequest(req => req.method() === 'PATCH')
  await drawer.getByRole('button', { name: '确认保存' }).click()
  expect((await patch).postDataJSON()).toEqual({ city: '杭州' })
  await expect(page.getByText('杭州', { exact: true })).toBeVisible()
  const job = await (await request.get('/api/v1/jobs/' + id)).json()
  expect(job.salary).toMatchObject({ min: '3000000', max: '3000000' })
})
