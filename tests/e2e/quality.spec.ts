import { randomUUID } from 'node:crypto'
import { expect, test } from './fixtures'

for (const width of [375, 768, 1024, 1280, 1440]) {
  test('five normal routes and keyboard navigation at ' + width, async ({ page, request }) => {
    const title = '响应式岗位 ' + width + ' · 企业知识库与检索增强生成方向产品负责人'
    const result = await request.post('/api/v1/jobs', {
      data: {
        name: title, jd: '<b>合成文字</b>', personal_notes: '一段备注',
        new_company: { name: '响应式夹具 ' + width },
      },
      headers: { 'Idempotency-Key': randomUUID() },
    })
    expect(result.status()).toBe(201)
    const { resource_id: job } = await result.json()
    await page.setViewportSize({ width, height: 950 })
    async function route(path: string, name: string) {
      const response = await page.goto(path)
      expect(response?.status()).toBe(200)
      expect(response?.headers()['content-security-policy']).toContain("frame-ancestors 'none'")
      await expect(page.getByRole('heading', { name, exact: true })).toBeVisible()
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    }
    await route('/workspace', '工作台')
    await expect(page.getByRole('navigation', { name: '主导航' }).getByRole('link')).toHaveText([
      '工作台', '岗位机会', '进度看板', '面试记录', '个人设置',
    ])
    await route('/jobs', '岗位机会')
    const add = page.getByRole('button', { name: '新增岗位' })
    await add.focus()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('dialog').getByRole('textbox', { name: '粘贴招聘信息' })).toBeFocused()
    await page.getByRole('dialog').getByRole('button', { name: '手动录入' }).click()
    await page.keyboard.press('Tab')
    await expect(page.getByRole('dialog').getByRole('textbox', { name: '岗位名称' })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(add).toBeFocused()
    await route('/jobs/' + job, title)
    await expect(page.getByText('<b>合成文字</b>', { exact: true })).toBeVisible()
    await expect(page.locator('main b')).toHaveCount(0)
    await route('/pipeline', '进度看板')
    await expect(page.locator('.pipeline-group')).toHaveCount(7)
    const board = await page.locator('.pipeline').evaluate(list => {
      const columns = [...list.querySelectorAll<HTMLElement>(':scope > div')]
      const links = [...list.querySelectorAll<HTMLElement>('.pipeline-cards a')]
      return {
        visibleColumns: columns.filter(column => column.offsetTop === columns[0].offsetTop).length,
        overflow: list.scrollWidth > list.clientWidth,
        clipped: links.some(link => link.scrollWidth > link.clientWidth || link.scrollHeight > link.clientHeight),
      }
    })
    expect(board).toEqual({ visibleColumns: width >= 1280 ? 7 : width >= 768 ? 3 : 1, overflow: false, clipped: false })
    await page.locator('#SAVED summary').focus()
    await page.keyboard.press('Space')
    await expect(page.locator('#SAVED details')).not.toHaveAttribute('open', '')
    await page.keyboard.press('Space')
    await expect(page.locator('#SAVED details')).toHaveAttribute('open', '')
    await route('/interviews', '面试记录')
    await page.getByRole('button', { name: '新增面试' }).click()
    await expect(page.getByRole('dialog').getByRole('spinbutton', { name: '轮次' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await route('/settings', '个人设置')
  })
}
