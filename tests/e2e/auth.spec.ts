import { expect, test } from '@playwright/test'

test('signs in, saves, refreshes, and shows isolated data after switching account', async ({ page }) => {
  await page.goto('/jobs')
  const login = async (username: string) => {
    await page.getByRole('heading', { name: '登录工作台' }).waitFor()
    await page.getByLabel('用户名').fill(username)
    await page.getByLabel('密码', { exact: true }).fill('synthetic suite phrase')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await expect(page.getByRole('button', { name: '退出登录' })).toBeVisible()
  }
  await login('test-owner')
  await page.getByRole('button', { name: '新增岗位' }).click()
  const drawer = page.getByRole('dialog')
  await drawer.getByLabel('岗位名称', { exact: true }).fill('账号切换测试岗位')
  await drawer.getByLabel('公司名称', { exact: true }).fill('账号切换测试公司')
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByRole('heading', { name: '账号切换测试岗位' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: '账号切换测试岗位' })).toBeVisible()
  await page.getByRole('button', { name: '退出登录' }).click()
  await login('test-other')
  await page.goto('/jobs')
  await expect(page.getByRole('heading', { name: '岗位机会' })).toBeVisible()
  await expect(page.getByText('账号切换测试岗位')).toHaveCount(0)
})
