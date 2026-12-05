import { useEffect, useState } from 'react'
import type { Schema } from './client'
import { apiFetch, ApiError, errorMessage } from './client'
import { Drawer } from './jobs'

const fields = {
  q: '关键词', status: '状态', city: '城市', city_missing: '未填写城市', source: '来源',
  source_missing: '未填写来源', archive: '归档范围', sort: '排序',
}

async function exportRequest(action: string, body: unknown, signal?: AbortSignal) {
  const response = await apiFetch('/jobs-export/' + action, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
  })
  if (!response.ok) throw new ApiError(response.status, await response.json())
  return response
}

export function ExportDrawer({ query, close }: { query: string, close: () => void }) {
  const [preview, setPreview] = useState<Schema['ExportPreview']>()
  const [error, setError] = useState('')
  const [step, setStep] = useState(0)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [done, setDone] = useState(false)
  const entries = [...new URLSearchParams(query)].filter(([key]) => Object.hasOwn(fields, key))

  useEffect(() => {
    const controller = new AbortController()
    const applied = [...new URLSearchParams(query)].filter(([key]) => Object.hasOwn(fields, key))
    const filters = Object.fromEntries(applied.map(([key, value]) => [key, key.endsWith('_missing') ? value === 'true' : value]))
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
    exportRequest('preview?time_zone=' + encodeURIComponent(zone), filters, controller.signal)
      .then(response => response.json()).then(value => { if (!controller.signal.aborted) setPreview(value) })
      .catch(problem => { if (!controller.signal.aborted) setError(errorMessage(problem)) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [query, step])

  async function download() {
    if (!preview?.total || busy || done) return
    setBusy(true)
    setError('')
    try {
      const result = await exportRequest('download', { token: preview.token })
      const name = /filename="(career-tracker-jobs-\d{8}-\d{6}\.csv)"/.exec(result.headers.get('Content-Disposition') ?? '')?.[1]
      const link = document.createElement('a')
      const url = URL.createObjectURL(await result.blob())
      link.href = url
      link.download = name ?? 'career-tracker-jobs.csv'
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      setDone(true)
    } catch (problem) {
      setError(errorMessage(problem))
      if (problem instanceof ApiError && (problem.status === 409 || problem.status === 410)) setPreview(undefined)
    } finally {
      setBusy(false)
    }
  }

  return <Drawer title="导出岗位 CSV" close={() => { if (!busy) close() }}>
    <section className="detail meeting-details">
      <p>范围为当前筛选的全部结果，包含其他页。</p>
      <ul>{entries.map(([key, value]) => <li key={key}>{Reflect.get(fields, key)} {key.endsWith('_missing') ? '' : value}</li>)}</ul>
      {loading && <p role="status">正在读取预览…</p>}
      {preview && <>
        <p>共 {preview.total} 条岗位</p>
        <p>字段顺序为 {preview.columns.join('、')}。</p>
      </>}
      {error && <p role="alert" className="form-error">{error}</p>}
      {done && <p role="status">已发起下载</p>}
      <div className="actions">
        {!loading && !preview && <button onClick={() => {
          setError('')
          setLoading(true)
          setStep(value => value + 1)
        }}>重新预览</button>}
        <button className="primary" disabled={!preview?.total || busy || done} onClick={download}>确认下载</button>
      </div>
    </section>
  </Drawer>
}
