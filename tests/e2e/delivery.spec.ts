import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { expect, test } from './fixtures'

const python = resolve('.venv', 'Scripts', 'python.exe')

function maintain(...args: string[]) {
  return JSON.parse(execFileSync(python, ['-m', 'src.modules.maintenance', ...args], {
    encoding: 'utf8', timeout: 15000, windowsHide: true,
  }))
}

test('full browser job lifecycle, export, and isolated recovery', async ({ page, request, baseURL }) => {
  test.setTimeout(90000)
  const offOrigin: string[] = []
  page.on('request', req => {
    if (new URL(req.url()).origin !== baseURL) offOrigin.push(req.url())
  })

  await page.goto('/workspace')
  await page.getByRole('button', { name: '新增岗位' }).click()
  const drawer = page.getByRole('dialog')
  await drawer.getByRole('textbox', { name: '岗位名称' }).fill('贯通验收产品岗位')
  await drawer.getByRole('textbox', { name: '公司名称' }).fill('贯通验收公司')
  await drawer.getByRole('textbox', { name: '原始 JD' }).fill('合成岗位原文')
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByRole('heading', { name: '贯通验收产品岗位' })).toBeVisible()
  const id = Number(new URL(page.url()).pathname.split('/').at(-1))

  await page.getByRole('button', { name: '更新状态 / 记录投递' }).click()
  await drawer.getByLabel('投递渠道').fill('个人记录')
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('已确认实际投递')).toBeVisible()
  await page.getByRole('button', { name: '更新状态', exact: true }).click()
  await drawer.getByLabel('目标状态').selectOption('INTERVIEWING')
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('状态变化 · 已投递 → 面试中')).toBeVisible()

  await page.getByRole('button', { name: '新增面试' }).click()
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('第 1 轮 · 已安排')).toBeVisible()
  await page.getByRole('button', { name: '完成', exact: true }).click()
  await drawer.getByLabel('实际发生时间').fill('2026-01-01T10:00')
  await drawer.getByLabel('面试结果').selectOption('PASSED')
  await drawer.getByLabel('实际面试问题').fill('如何验证 SQLite 事务？')
  await drawer.getByLabel('面试复盘').fill('复盘：先核对事务边界。')
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('第 1 轮 · 已完成')).toBeVisible()
  await page.getByRole('button', { name: '更新状态', exact: true }).click()
  await drawer.getByLabel('目标状态').selectOption('OFFER')
  await drawer.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('状态变化 · 面试中 → 已获 Offer')).toBeVisible()

  await page.getByRole('link', { name: '工作台' }).click()
  await expect(page.getByRole('heading', { name: '近期面试' })).toBeVisible()
  const dashboard = await request.get('/api/v1/dashboard?time_zone=Asia%2FShanghai')
  expect(dashboard.ok()).toBe(true)
  const metrics = await dashboard.json()
  expect(metrics.offers).toBeGreaterThanOrEqual(1)
  expect(metrics.applied).toBeGreaterThanOrEqual(1)
  expect(metrics.completed_interviews).toBeGreaterThanOrEqual(1)
  await page.goto('/jobs?q=' + encodeURIComponent('贯通验收产品岗位'))
  await page.getByRole('button', { name: '导出 CSV' }).click()
  await expect(drawer.getByText('共 1 条岗位')).toBeVisible()
  const download = page.waitForEvent('download')
  await drawer.getByRole('button', { name: '确认下载' }).click()
  const path = await (await download).path()
  const csv = readFileSync(path!, 'utf8')
  expect(csv).toContain('贯通验收产品岗位')
  expect(csv).toContain('已获 Offer')
  expect(csv).not.toContain('合成岗位原文')

  const activeData = process.env.CAREER_TEST_DATA
  expect(activeData).toBeTruthy()
  const equipment = mkdtempSync(join(tmpdir(), 'career-e2e-restore-'))
  const backed = maintain('backup', '--isolated', '--data-dir', activeData!, '--output', join(equipment, 'backup'))
  const restoredData = join(equipment, 'restored')
  const manifest = join(equipment, 'backup', backed.manifest)
  const restored = maintain('restore-isolated', '--manifest', manifest, '--target', restoredData, '--confirm')
  expect(restored.status).toBe('ok')
  expect(restored.sha256).toBe(backed.sha256)
  const statements = [
    "SELECT job.status, job.application_confirmed, company.name, job.jd FROM job JOIN company ON company.id=job.company_id WHERE job.id=?",
    "SELECT to_status FROM status_history WHERE job_id=? ORDER BY id",
    "SELECT execution,result,review FROM interview WHERE job_id=?",
  ]
  const inspect = [
    'import json, sqlite3, sys',
    'con = sqlite3.connect(sys.argv[1])',
    'print(json.dumps([con.execute(sql, (int(sys.argv[2]),)).fetchall() for sql in json.loads(sys.argv[3])]))',
  ].join('\n')
  const recovered = JSON.parse(execFileSync(python, ['-c', inspect, join(restoredData, 'career.sqlite3'), String(id), JSON.stringify(statements)], {
    encoding: 'utf8', timeout: 5000, windowsHide: true,
  }))
  expect(recovered).toEqual([
    [['OFFER', 1, '贯通验收公司', '合成岗位原文']],
    [['APPLIED'], ['INTERVIEWING'], ['OFFER']],
    [['COMPLETED', 'PASSED', '复盘：先核对事务边界。']],
  ])
  expect(offOrigin).toEqual([])
})

test('distinguishes a dashboard read failure from a legitimate zero', async ({ page }) => {
  await page.route('**/api/v1/dashboard?*', route => route.abort())
  await page.goto('/workspace')
  await expect(page.getByRole('alert')).toContainText('无法连接本地服务')
  await expect(page.getByText('累计已投递')).toHaveCount(0)
  await page.unroute('**/api/v1/dashboard?*')
  await page.getByRole('button', { name: '重新加载' }).click()
  await expect(page.getByText('累计已投递')).toBeVisible()
})
