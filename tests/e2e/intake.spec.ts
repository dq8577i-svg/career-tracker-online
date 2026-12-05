import { expect, test } from './fixtures'
import { randomUUID } from 'node:crypto'

test('locally fills empty fields, reviews salary, and stores consented source', async ({ page }) => {
  await page.goto('/jobs')
  await page.getByRole('button', { name: '新增岗位' }).click()
  const drawer = page.getByRole('dialog')
  const raw = '职位：浏览器智能录入岗位\n公司：浏览器智能录入公司\n地点：上海\n薪资：14-16K·13薪\n岗位职责：验证录入。'
  await drawer.getByLabel('粘贴招聘信息').fill(raw)
  await drawer.getByRole('button', { name: '一键识别' }).click()
  await expect(drawer.getByLabel('岗位名称')).toHaveValue('浏览器智能录入岗位')
  await expect(drawer.getByLabel('公司名称')).toHaveValue('浏览器智能录入公司')
  await drawer.getByLabel('岗位名称').fill('人工核对后的岗位')
  await drawer.getByRole('button', { name: '手动录入' }).click()
  await drawer.getByRole('button', { name: '智能录入' }).click()
  await drawer.getByRole('button', { name: '重新识别' }).click()
  await expect(drawer.getByRole('status')).toContainText('暂无可自动填充')
  await expect(drawer.getByLabel('岗位名称')).toHaveValue('人工核对后的岗位')
  await drawer.getByRole('button', { name: '采用空白薪资字段' }).click()
  await drawer.getByLabel('币种').selectOption('CNY')
  await drawer.getByLabel('计薪周期').selectOption('month')
  await drawer.getByLabel('保存本次导入全文，全文随本机备份保留').check()
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByRole('heading', { name: '人工核对后的岗位' })).toBeVisible()
  await expect(page.getByText(/14000\.00–16000\.00 · CNY/)).toBeVisible()
  await page.getByText('导入全文', { exact: true }).click()
  await expect(page.getByText(/职位：浏览器智能录入岗位/)).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: '人工核对后的岗位' })).toBeVisible()
})

for (const width of [375, 1280]) {
  test('compact intake drawer and parallel comparison at ' + width, async ({ page, request }) => {
    const company = '页面核对公司 ' + width
    await request.post('/api/v1/jobs', {
      headers: { 'Idempotency-Key': randomUUID() },
      data: { name: 'AI产品经理', new_company: { name: company }, city: '上海', salary_raw: '12-18K' },
    })
    await page.setViewportSize({ width, height: 760 })
    await page.goto('/jobs')
    await page.getByRole('button', { name: '新增岗位' }).click()
    const drawer = page.getByRole('dialog')
    const initial = await drawer.boundingBox()
    const text = drawer.getByLabel('粘贴招聘信息')
    await text.fill('AI产品经理\n15-25K\n杭州 · 1-3年\n王女士 · ' + company +
      ' · 招聘专家\n职位描述\n负责产品交付。\n地址：某产业园')
    const parse = drawer.getByRole('button', { name: '一键识别' })
    const textBox = (await text.boundingBox())!
    expect((await parse.boundingBox())!.y - (textBox.y + textBox.height)).toBeGreaterThanOrEqual(11)
    await parse.click()
    await expect(text).toBeHidden()
    await expect(drawer.getByLabel('岗位名称')).toHaveValue('AI产品经理')
    await expect(drawer.getByLabel('公司名称')).toHaveValue('')
    await expect(drawer.getByLabel('原始 JD')).not.toHaveValue(/产业园/)
    await drawer.getByRole('button', { name: '采用 ' + company }).click()
    await drawer.locator('[aria-label="已有公司建议"]').getByRole('button', { name: new RegExp(company) }).click()
    const save = drawer.getByRole('button', { name: '保存', exact: true })
    await save.click()
    const comparison = drawer.getByRole('region', { name: '本次疑似重复匹配' })
    await expect(comparison).toContainText('上海 · 12-18K')
    await expect(comparison).toContainText('杭州 · 15-25K')
    await expect(drawer.getByLabel('岗位名称')).toBeHidden()
    expect(await drawer.boundingBox()).toEqual(initial)
    const footer = (await drawer.locator('footer').boundingBox())!
    const body = (await drawer.locator('.drawer-review').boundingBox())!
    expect(body.y + body.height).toBeLessThanOrEqual(footer.y + 1)
    await drawer.getByRole('button', { name: '返回编辑' }).click()
    await expect(drawer.getByLabel('岗位名称')).toHaveValue('AI产品经理')
    await drawer.getByLabel('岗位名称').fill('数据产品经理')
    await save.click()
    await expect(page.getByRole('heading', { name: '数据产品经理' })).toBeVisible()
  })
}

test('requires a distinct company choice while filling, before saving a different role', async ({ page, request }) => {
  const company = '公司填表验证'
  const original = await request.post('/api/v1/jobs', {
    headers: { 'Idempotency-Key': randomUUID() },
    data: { name: '岗位甲', new_company: { name: company, industry: '软件', website: 'https://example.test' } },
  })
  expect(original.status()).toBe(201)
  await page.goto('/jobs')
  await page.getByRole('button', { name: '新增岗位' }).click()
  const drawer = page.getByRole('dialog')
  await drawer.getByLabel('岗位名称').fill('岗位乙')
  await drawer.getByLabel('公司名称').fill(company)
  await expect(drawer.locator('[aria-label="已有公司建议"]')).toContainText('软件')
  const save = drawer.getByRole('button', { name: '保存', exact: true })
  await save.click()
  await expect(drawer.getByRole('alert')).toContainText('请选择已有公司')
  await drawer.getByRole('checkbox', { name: '我确认新建同名的独立公司' }).check()
  await save.click()
  await expect(page.getByRole('heading', { name: '岗位乙' })).toBeVisible()
})

test('fills the title of a BOSS-style copy without salary and keeps spacing when reopened', async ({ page }) => {
  await page.goto('/jobs')
  await page.getByRole('button', { name: '新增岗位' }).click()
  const drawer = page.getByRole('dialog')
  const source = drawer.getByLabel('粘贴招聘信息')
  const pasted = '产品经理\n杭州 · 3-5年 · 本科\n\n职位描述：\n岗位职责：\n负责产品设计。'
  await source.fill(pasted)
  await drawer.getByRole('button', { name: '一键识别' }).click()
  await expect(drawer.getByLabel('岗位名称')).toHaveValue('产品经理')
  await expect(drawer.getByLabel('城市', { exact: true })).toHaveValue('杭州')
  await expect(drawer.getByRole('textbox', { name: '薪资原文', exact: true })).toHaveValue('')
  await expect(drawer.getByLabel('原始 JD')).toHaveValue(/负责产品设计/)
  await drawer.getByRole('button', { name: '展开原文' }).click()
  await expect(source).toHaveValue(pasted)
  const textBox = (await source.boundingBox())!
  const button = (await drawer.getByRole('button', { name: '重新识别' }).boundingBox())!
  expect(button.y - (textBox.y + textBox.height)).toBeGreaterThanOrEqual(11)
})

test('shows conflicting salary for review and preserves manual entries', async ({ page }) => {
  await page.goto('/jobs')
  await page.getByRole('button', { name: '新增岗位' }).click()
  const drawer = page.getByRole('dialog')
  const title = drawer.getByLabel('岗位名称')
  const salary = drawer.getByRole('textbox', { name: '薪资原文', exact: true })
  const source = drawer.getByLabel('粘贴招聘信息')
  const notice = drawer.getByText('薪资未能可靠识别，请核对原招聘信息后手动填写。')
  await title.fill('人工核对岗位')
  const header = '来源：BOSS\n产品经理\n杭州 · 本科\n职位描述：\n负责示例产品。\n薪资待遇：10-12K'
  await source.fill(header + '\n薪资待遇：18-20K')
  await drawer.getByRole('button', { name: '一键识别' }).click()
  await expect(notice).toBeVisible()
  await expect(salary).toHaveValue('')
  await expect(title).toHaveValue('人工核对岗位')
  await salary.fill('人工确认 15K')
  await drawer.getByRole('button', { name: '展开原文' }).click()
  await source.fill(header)
  await drawer.getByRole('button', { name: '一键识别' }).click()
  await expect(source).toBeHidden()
  await expect(notice).toBeHidden()
  await expect(salary).toHaveValue('人工确认 15K')
  await expect(title).toHaveValue('人工核对岗位')
})
