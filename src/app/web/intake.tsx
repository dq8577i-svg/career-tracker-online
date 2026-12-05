import { useEffect, useRef, useState } from 'react'
import type { Schema } from './client'
import { apiFetch, errorMessage } from './client'

const fieldLabels = {
  name: '岗位名称', company_name: '公司名称', city: '城市',
  source: '来源', source_url: '来源链接', salary_raw: '薪资原文', jd: '原始 JD',
}

type Preview = Schema['IntakePreview']
type Salary = Schema['Salary']

export function IntakeControls({ onCompany, onSalary }: {
  onCompany: (name: string) => boolean, onSalary: (value: Schema['IntakeSalary'] | null) => void
}) {
  const [smart, setSmart] = useState(true)
  const [source, setSource] = useState('')
  const [preview, setPreview] = useState<Preview>()
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [expanded, setExpanded] = useState(true)
  const pending = useRef<AbortController | null>(null)
  useEffect(() => () => pending.current?.abort(), [])

  async function parse(form: HTMLFormElement | null) {
    if (!form || !source.trim() || busy) return
    pending.current?.abort()
    const current = new AbortController()
    pending.current = current
    setBusy(true)
    setNotice('')
    try {
      const response = await apiFetch('/job-intake/preview', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: source }), signal: current.signal,
      })
      if (!response.ok) throw new Error('parse')
      const result: Preview = await response.json()
      if (current.signal.aborted) return
      let filled = 0
      for (const [field, entry] of Object.entries(result.fields)) {
        if (field === 'company_name') {
          if (onCompany(entry.value)) filled++
          continue
        }
        const input = form.elements.namedItem(field)
        if ((input instanceof HTMLInputElement || input instanceof HTMLTextAreaElement) && !input.value) {
          if (input.maxLength >= 0 && entry.value.length > input.maxLength) continue
          input.value = entry.value
          filled++
          if (field === 'salary_raw') onSalary(result.salary)
        }
      }
      setPreview(result)
      setExpanded(false)
      setNotice(filled ? `已填充 ${filled} 个空字段，保存前请核对。` : '暂无可自动填充的空字段，可继续手动编辑。')
      form.dispatchEvent(new Event('input', { bubbles: true }))
    } catch {
      if (!current.signal.aborted) setNotice('识别暂不可用，请重试或继续手动填写。')
    } finally {
      if (pending.current === current) setBusy(false)
    }
  }

  return <section className="intake-area">
    <div className="actions" aria-label="录入方式">
      <button type="button" aria-pressed={smart} onClick={() => setSmart(true)}>智能录入</button>
      <button type="button" aria-pressed={!smart} onClick={() => {
        pending.current?.abort()
        setBusy(false)
        setSmart(false)
      }}>手动录入</button>
    </div>
    <div hidden={!smart}>
      <div className="intake-input">
        <label hidden={!expanded}>粘贴招聘信息<textarea name="paste_source" rows={4} maxLength={50000} value={source}
          placeholder="岗位名称、公司、地点、薪资和岗位职责" onChange={event => {
            pending.current?.abort()
            setSource(event.target.value)
            setPreview(undefined)
            setNotice('')
            setBusy(false)
          }} /></label>
        {!expanded && <p className="intake-excerpt secondary-text">{source.replace(/\s+/g, ' ').slice(0, 110)}
          {source.length > 110 ? '…' : ''}</p>}
        <div className="intake-actions actions">
          {!expanded && <button type="button" onClick={() => setExpanded(true)}>展开原文</button>}
          <button className="primary" type="button" disabled={busy || !source.trim()}
            onClick={event => parse(event.currentTarget.form)}>{busy ? '正在识别…' : preview ? '重新识别' : '一键识别'}</button>
        </div>
      </div>
      <p className="secondary-text" role="status">{notice}</p>
      {preview?.disputed.includes('salary_raw') && <p className="secondary-text">薪资未能可靠识别，请核对原招聘信息后手动填写。</p>}
      {!!preview?.company_candidates?.length && <div className="intake-candidates">
        <p>招聘者所属公司候选，请核对实际用人单位。</p>
        {preview.company_candidates.map(candidate => <button key={candidate.start} type="button" onClick={event => {
          const accepted = onCompany(candidate.value)
          setNotice(accepted ? '已采用候选公司，请核对关联。' : '公司栏已有内容，可清空后采用候选。')
          if (accepted) event.currentTarget.form?.dispatchEvent(new Event('input', { bubbles: true }))
        }}>采用 {candidate.value}</button>)}
      </div>}
      {preview && <details>
        <summary>核对识别来源{preview.disputed.length ? '及歧义' : ''}</summary>
        <dl>{Object.entries(preview.fields).map(([field, candidate]) =>
          <div key={field}><dt>{Reflect.get(fieldLabels, field)}</dt>
            <dd className="plaintext">{Array.from(source).slice(candidate.start, Math.min(candidate.start + 110, candidate.end)).join('')}
              {candidate.end - candidate.start > 110 ? '…' : ''}</dd></div>)}</dl>
        {!!preview.disputed.length && <p>请手动核对 {preview.disputed.map(field => Reflect.get(fieldLabels, field)).join('、')}</p>}
      </details>}
    </div>
    {source && <label className="check"><input type="checkbox" name="keep_source" />保存本次导入全文，全文随本机备份保留</label>}
  </section>
}

const currencies: NonNullable<Salary['currency']>[] = ['CNY', 'USD', 'HKD', 'EUR', 'GBP', 'JPY']
const periods = { hour: '按时', day: '按日', month: '按月', year: '按年' }
const types = { range: '范围', fixed: '固定', lower: '下限', upper: '上限', negotiable: '面议', mixed: '底薪加浮动', unknown: '未知' }

function toMajor(value: string | null | undefined, currency: Salary['currency']) {
  if (!value) return ''
  if (currency === 'JPY') return value
  return value.padStart(3, '0').slice(0, -2) + '.' + value.padStart(3, '0').slice(-2)
}

function toMinor(value: string, currency: Salary['currency']) {
  if (!value) return null
  const places = currency === 'JPY' ? 0 : 2
  const [whole, fraction = ''] = value.split('.')
  if (!/^\d+$/.test(whole) || !/^\d*$/.test(fraction) || fraction.length > places || value.split('.').length > 2) {
    throw new Error('请输入符合该币种精度的非负金额')
  }
  return (BigInt(whole) * 10n ** BigInt(places) + BigInt(fraction.padEnd(places, '0') || '0')).toString()
}

export function reviewedSalary(form: FormData): Salary | null {
  const type = String(form.get('salary_type') || '') as Salary['type'] | ''
  if (!type) return null
  const currency = (form.get('salary_currency') || null) as Salary['currency']
  return {
    type, currency, min: toMinor(String(form.get('salary_min') ?? ''), currency),
    max: toMinor(String(form.get('salary_max') ?? ''), currency),
    period: (form.get('salary_period') || null) as Salary['period'],
    months: form.get('salary_months') ? Number(form.get('salary_months')) : null,
  }
}

export function SalaryFields({ current, candidate }: { current?: Salary | null, candidate?: Schema['IntakeSalary'] | null }) {
  const [adopted, setAdopted] = useState(false)
  const [values, setValues] = useState({
    type: current?.type ?? '', currency: current?.currency ?? '', period: current?.period ?? '',
    months: String(current?.months ?? ''), min: toMajor(current?.min, current?.currency),
    max: toMajor(current?.max, current?.currency),
  })
  const change = (name: keyof typeof values, value: string) => setValues(previous => ({ ...previous, [name]: value }))
  return <details className="job-options" open={!!candidate || undefined}>
    <summary>结构化薪资（选填）</summary>
    {candidate && <div className="actions">
      <p>识别候选 {candidate.minimum_major ?? '—'}–{candidate.maximum_major ?? '—'}
        {candidate.months ? ' · ' + candidate.months + '薪' : ''}
        {candidate.currency ? '' : ' · 币种待确认'}{candidate.period ? '' : ' · 周期待核对'}</p>
      <button type="button" disabled={adopted} onClick={event => {
        if (!Object.values(values).some(Boolean)) {
          setValues({ type: candidate.type, currency: candidate.currency ?? '', period: candidate.period ?? '',
            months: String(candidate.months ?? ''), min: candidate.minimum_major ?? '', max: candidate.maximum_major ?? '' })
        }
        setAdopted(true)
        event.currentTarget.form?.dispatchEvent(new Event('input', { bubbles: true }))
      }}>采用空白薪资字段</button>
    </div>}
    <div className="fields-grid">
      <label>薪资类型<select name="salary_type" value={values.type} onChange={e => change('type', e.target.value)}>
        <option value="">仅保留薪资原文</option>{Object.entries(types).map(([k,v]) => <option key={k} value={k}>{v}</option>)}
      </select></label>
      <label>币种<select name="salary_currency" value={values.currency} onChange={e => change('currency', e.target.value)}>
        <option value="">请选择币种</option>{currencies.map(v => <option key={v}>{v}</option>)}
      </select></label>
      <label>最低金额<input name="salary_min" inputMode="decimal" maxLength={21} value={values.min} onChange={e => change('min', e.target.value)} /></label>
      <label>最高金额<input name="salary_max" inputMode="decimal" maxLength={21} value={values.max} onChange={e => change('max', e.target.value)} /></label>
      <label>计薪周期<select name="salary_period" value={values.period} onChange={e => change('period', e.target.value)}>
        <option value="">未知</option>{Object.entries(periods).map(([k,v]) => <option key={k} value={k}>{v}</option>)}
      </select></label>
      <label>薪数<input name="salary_months" type="number" min={1} max={24} value={values.months} onChange={e => change('months', e.target.value)} /></label>
    </div>
  </details>
}

export function salaryLabel(salary: Salary) {
  const amounts = [toMajor(salary.min, salary.currency), toMajor(salary.max, salary.currency)].filter(Boolean)
  return [types[salary.type], [...new Set(amounts)].join('–'), salary.currency,
    salary.period ? periods[salary.period] : null, salary.months ? salary.months + '薪' : null].filter(Boolean).join(' · ')
}
