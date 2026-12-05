import { useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { ApiError, errorMessage, read, write } from './client'
import type { Schema } from './client'
import { InitialFields, initialFrom, ProcessPanel } from './process'
import { JobMeetings } from './interviews'
import { ExportDrawer } from './export'
import { IntakeControls, reviewedSalary, SalaryFields, salaryLabel } from './intake'

export const labels: Record<Schema['JobSummary']['status'], string> = {
  SAVED: '已收集', APPLIED: '已投递', INTERVIEWING: '面试中', OFFER: '已获 Offer',
  ACCEPTED: '已接受', REJECTED: '未通过', WITHDRAWN: '已撤回',
}

export function Status({ value }: { value: Schema['JobSummary']['status'] }) {
  return <span className={'tag tag-' + value.toLowerCase()}>{labels[value]}</span>
}

export function useRead<T>(endpoint: string | null) {
  const [value, setValue] = useState<T>()
  const [error, setError] = useState('')
  const [sequence, setSequence] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    setValue(undefined)
    setError('')
    if (endpoint === null) return
    read<T>(endpoint, controller.signal).then(result => {
      if (!controller.signal.aborted) setValue(result)
    }).catch(problem => {
      if (!controller.signal.aborted) setError(errorMessage(problem))
    })
    return () => controller.abort()
  }, [endpoint, sequence])
  return { value, error, retry: () => setSequence(count => count + 1) }
}

export function Loading({ error, retry }: { error: string, retry: () => void }) {
  if (error) return <div className="panel empty" role="alert"><p>{error}</p><button onClick={retry}>重新加载</button></div>
  return <p className="panel empty" role="status">正在读取…</p>
}

export function Drawer({ title, close, children, centered }: { title: string, close: () => void, children: ReactNode, centered?: boolean }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const panel = dialog.current!
    const opener = document.activeElement
    panel.showModal()
    const field = panel.querySelector<HTMLElement>('fieldset input:not([type=checkbox]), fieldset select, fieldset textarea')
    field?.focus()
    return () => {
      panel.close()
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus()
    }
  }, [])
  return <dialog ref={dialog} className={centered ? "drawer centered" : "drawer"} aria-labelledby="drawer-title" onCancel={event => {
    event.preventDefault()
    close()
  }}>
    <header className="drawer-header"><h2 id="drawer-title">{title}</h2><button onClick={close} aria-label="关闭">关闭</button></header>
    {children}
  </dialog>
}

type SaveHandler = (data: FormData) => object

const fieldLabels: Partial<Record<string, string>> = {
  name: '名称', city: '城市', source: '来源', source_job_id: '来源岗位 ID', source_url: '来源链接',
  jd: '原始 JD', salary_raw: '薪资原文', salary: '结构化薪资',
  personal_notes: '个人备注', industry: '行业', website: '网站', notes: '公司备注',
}

export function EditDrawer({ title, endpoint, version, reload, method, fields, toBody, onSaved, close, centered }: {
  title: string, endpoint: string, version?: number, fields: ReactNode, toBody: SaveHandler,
  reload?: () => Promise<{ version: number }>,
  method?: 'POST' | 'PATCH',
  centered?: boolean,
  onSaved: (record: Schema['Mutation']) => void, close: () => void,
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [duplicate, setDuplicate] = useState<Schema['Error']['duplicate']>()
  const [prompt, setPrompt] = useState<Schema['DuplicateConfirmation']>()
  const [dirty, setDirty] = useState(false)
  const [conflict, setConflict] = useState(false)
  const [against, setAgainst] = useState<{ version: number }>()
  const [submittedFields, setSubmittedFields] = useState<string[]>([])
  const [comparison, setComparison] = useState({ name: '', company: '', city: '', salary: '' })
  const promptTitle = useRef<HTMLHeadingElement>(null)
  const formRef = useRef<HTMLFormElement>(null)
  const last = useRef<{ serialized: string, key: string } | undefined>(undefined)
  useEffect(() => {
    if (prompt) promptTitle.current?.focus()
  }, [prompt])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    let draft
    try {
      const form = new FormData(event.currentTarget)
      draft = toBody(form)
      if (!prompt) setComparison({
        name: String(form.get('name') ?? ''),
        company: String(form.get('company_name') ?? form.get('comparison_company') ?? ''),
        city: String(form.get('city') ?? ''), salary: String(form.get('salary_raw') ?? ''),
      })
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : '请检查表单')
      return
    }
    const payload = prompt ? {
      ...draft, confirm_possible_duplicate: true, duplicate_confirmation_token: prompt.token,
    } : draft
    setSubmittedFields(Object.keys(draft))
    const serialized = JSON.stringify(payload)
    if (last.current?.serialized !== serialized) last.current = { serialized, key: crypto.randomUUID() }
    setBusy(true)
    setError('')
    setDuplicate(undefined)
    try {
      onSaved(await write<Schema['Mutation']>(endpoint, method ?? (version === undefined ? 'POST' : 'PATCH'), payload,
        last.current.key, against?.version ?? version))
    } catch (problem) {
      setError(errorMessage(problem))
      if (problem instanceof ApiError) {
        setDuplicate(problem.body.duplicate)
        if (problem.status < 500) setPrompt(problem.body.duplicate_confirmation)
        if (problem.status === 412) {
          setConflict(true)
          setAgainst(undefined)
        }
        if (problem.status < 500) last.current = undefined
      }
    } finally {
      setBusy(false)
    }
  }

  async function getLatest() {
    if (!reload) return
    setBusy(true)
    try {
      setAgainst(await reload())
      setConflict(false)
      setError('')
    } catch (problem) {
      setError(errorMessage(problem))
    } finally {
      setBusy(false)
    }
  }

  return <Drawer title={title} centered={centered} close={() => {
    if (!busy && (!dirty || window.confirm('放弃未保存的修改？'))) close()
  }}>
    <form ref={formRef} className="drawer-form" onSubmit={submit} onKeyDown={event => {
      if (prompt && event.key === 'Enter' && event.target instanceof HTMLInputElement) event.preventDefault()
    }} onInvalidCapture={event => {
      const group = (event.target as HTMLElement).closest('details')
      if (group) group.open = true
    }} onInput={() => {
      setDirty(true)
      if (prompt) {
        setPrompt(undefined)
        setError('')
      }
    }}>
      <fieldset className="drawer-fields" hidden={!!prompt} disabled={busy}>{fields}</fieldset>
      <div className={prompt ? 'drawer-review' : 'drawer-feedback'}>
      {error && <p className="form-error" role="alert">{error}
        {duplicate && <>　<a href={'/jobs/' + duplicate.id}>查看{duplicate.archived ? '已归档' : ''}岗位</a></>}
      </p>}
      {prompt && <section aria-label="本次疑似重复匹配">
        <h3 ref={promptTitle} tabIndex={-1}>{prompt.matches.length ? '核对疑似重复岗位' :
          prompt.company_matches.length ? '确认新建同名公司' : '重新核对本次录入'}</h3>
        {!!prompt.company_matches.length && <div className="comparison-card">
          <h4>数据库中的同名公司</h4><ul>{prompt.company_matches.map(match =>
            <li key={match.id}>{match.name} · #{match.id}{match.industry ? ' · ' + match.industry : ''}
              {match.website ? ' · ' + match.website : ''}</li>)}</ul>
        </div>}
        <div className="comparison-grid">
          <div className="comparison-card">
            <h4>本次录入</h4><strong>{comparison.name}</strong>
            <p>{comparison.company || '公司名称未提供'}</p>
            <p>{comparison.city || '城市未填'} · {comparison.salary || '薪资未填'}</p>
          </div>
          {prompt.matches.map(match => <div className="comparison-card" key={match.id}>
            <h4>已有岗位</h4>
            <a href={'/jobs/' + match.id} target="_blank" rel="noreferrer">{match.name}</a>
            <p>{match.company_name}</p>
            <p>{match.city ?? '城市未填'} · {match.salary_raw ?? '薪资未填'}</p>
            {match.status && <Status value={match.status} />} {match.archived && '已归档'}
            {match.created_at && <p>收集于 {localTime(match.created_at)}</p>}
          </div>)}
        </div>
      </section>}
      {against && <div className="conflict-summary" role="status">
        <p>当前版本 {against.version}。请核对服务器值后再保存。</p>
        <dl>{submittedFields.map(field => {
          const value = Reflect.get(against, field)
          return <div key={field}><dt>{fieldLabels[field] ?? field}</dt>
            <dd>{field === 'salary' && value ? salaryLabel(value) : String(value ?? '—')}</dd></div>
        })}</dl>
      </div>}
      </div>
      <footer>
        {prompt && <button type="button" disabled={busy} onClick={() => {
          setPrompt(undefined)
          setError('')
          last.current = undefined
          requestAnimationFrame(() => formRef.current?.querySelector<HTMLInputElement>('input[name=name]')?.focus())
        }}>返回编辑</button>}
        {conflict && <button type="button" disabled={busy} onClick={getLatest}>读取最新版本</button>}
        <button className="primary" disabled={busy || conflict}>
          {busy ? '处理中…' : prompt ? (prompt.matches.length ? '仍然录入' : '确认并保存') : against ? '确认保存' : '保存'}
        </button>
      </footer>
    </form>
  </Drawer>
}

export function optional(form: FormData, name: string) {
  const value = String(form.get(name) ?? '')
  return value === '' ? null : value
}

function jobBody(form: FormData): Schema['JobEdit'] {
  return {
    name: String(form.get('name')),
    salary: reviewedSalary(form),
    intake_raw_text: form.has('keep_source') ? optional(form, 'paste_source') : optional(form, 'intake_raw_text'),
    city: optional(form, 'city'), source: optional(form, 'source'),
    source_job_id: optional(form, 'source_job_id'), source_url: optional(form, 'source_url'),
    jd: optional(form, 'jd'), salary_raw: optional(form, 'salary_raw'),
    personal_notes: optional(form, 'personal_notes'),
  }
}

function CompanyFields({ company }: { company?: Schema['Company'] }) {
  return <>
    <label>公司名称<input name="company_name" required maxLength={160} defaultValue={company?.name} /></label>
    <label>行业<input name="industry" maxLength={120} defaultValue={company?.industry ?? ''} /></label>
    <label>网站<input type="url" name="website" maxLength={2048} defaultValue={company?.website ?? ''} /></label>
    <label>公司备注<textarea name="notes" maxLength={4000} defaultValue={company?.notes ?? ''} /></label>
  </>
}

function companyBody(form: FormData): Schema['CompanyInput'] {
  return {
    name: String(form.get('company_name')), industry: optional(form, 'industry'),
    website: optional(form, 'website'), notes: optional(form, 'notes'),
  }
}

function CompanyChoice({ query, setQuery }: { query: string, setQuery: (value: string) => void }) {
  const [selected, setSelected] = useState<{ id: number, name: string }>()
  const [creating, setCreating] = useState(false)
  const [debounced, setDebounced] = useState(query)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(query.trim()), 300)
    return () => clearTimeout(timer)
  }, [query])
  const companies = useRead<Schema['Company'][]>(
    query.trim() && query.trim() === debounced && !selected ? '/companies?q=' + encodeURIComponent(debounced) : null,
  )
  const exact = query.trim() === debounced ? (companies.value ?? []).filter(item => item.exact_name_match) : []
  function notify(button: HTMLButtonElement) {
    button.form?.dispatchEvent(new Event('input', { bubbles: true }))
  }
  return <section className="company-choice">
    <label>公司名称<input name="company_name" required maxLength={160} value={query}
      onChange={event => { setCreating(false); setSelected(undefined); setQuery(event.target.value) }} /></label>
    {selected && <div className="actions">
      <input type="hidden" name="company_id" value={selected.id} />
      <span>已关联 {selected.name}</span>
      <button type="button" onClick={event => { setSelected(undefined); notify(event.currentTarget) }}>更换</button>
    </div>}
    {!selected && query.trim() === debounced && !!companies.value?.length && <div className="company-options" aria-label="已有公司建议">
      {companies.value.map(item => <button type="button" key={item.id} onClick={event => {
        setCreating(false); setSelected(item); setQuery(item.name); notify(event.currentTarget)
      }}><strong>{item.name}</strong> <span className="secondary-text">#{item.id} · {item.industry ?? '行业未填'}
        {' · '}{item.job_count ?? 0} 个岗位{item.website && ' · ' + item.website}</span></button>)}
    </div>}
    {!selected && exact.length > 0 && <>
      <label className="check"><input type="checkbox" name="new_company_decision" checked={creating}
        onChange={event => setCreating(event.target.checked)} />我确认新建同名的独立公司</label>
      <input type="hidden" name="company_exact_ids" value={exact.map(item => item.id).join(',')} />
    </>}
    {!selected && !exact.length && query.trim() && <p className="secondary-text">保存时创建公司「{query.trim()}」。</p>}
    {companies.error && <Loading error={companies.error} retry={companies.retry} />}
  </section>
}

export function JobDrawer({ job, close, onSaved }: {
  job?: Schema['JobDetail'], close: () => void, onSaved: (record: Schema['Mutation']) => void
}) {
  const [companyName, setCompanyName] = useState('')
  const latestCompany = useRef('')
  function setCompany(value: string) {
    latestCompany.current = value
    setCompanyName(value)
  }
  const [salaryCandidate, setSalaryCandidate] = useState<Schema['IntakeSalary'] | null>(null)
  const [salaryNeedsReview, setSalaryNeedsReview] = useState(false)
  const [longJd, setLongJd] = useState(false)
  return <EditDrawer title={job ? '编辑岗位' : '新增岗位'} endpoint={job ? '/jobs/' + job.id : '/jobs'}
    version={job?.version} close={close} onSaved={onSaved}
    reload={job ? () => read<Schema['JobDetail']>('/jobs/' + job.id) : undefined}
    toBody={form => {
      const fields = jobBody(form)
      if (job) return changedFields(fields, job)
      const companyId = form.get('company_id')
      const initial = initialFrom(form)
      if (companyId) return { ...fields, initial, company_id: Number(companyId) }
      const exact = String(form.get('company_exact_ids') ?? '')
      if (exact && !form.has('new_company_decision')) throw new Error('请选择已有公司，或确认新建同名独立公司。')
      return { ...fields, initial, new_company: companyBody(form),
        acknowledged_company_ids: exact ? exact.split(',').map(Number) : undefined }
    }}
    fields={<>
      {!job && <IntakeControls onCompany={name => {
        if (latestCompany.current || name.length > 160) return false
        setCompany(name)
        return true
      }} onSalary={setSalaryCandidate} />}
      <label>岗位名称<input required maxLength={200} name="name" defaultValue={job?.name} /></label>
      {job ? <><p className="secondary-text">关联公司　{job.company_name}</p>
        <input type="hidden" name="comparison_company" value={job.company_name} /></> : <CompanyChoice query={companyName} setQuery={setCompany} />}
      <div className="fields-grid">
        <label>城市<input name="city" maxLength={100} defaultValue={job?.city ?? ''} /></label>
        <label>薪资原文<input name="salary_raw" maxLength={160} defaultValue={job?.salary_raw ?? ''}
          onInput={event => {
            setSalaryCandidate(null)
            setSalaryNeedsReview(!!job?.salary && event.currentTarget.value !== (job.salary_raw ?? ''))
          }} /></label>
      </div>
      <label>原始 JD<textarea name="jd" rows={longJd ? 12 : 3} maxLength={50000} defaultValue={job?.jd ?? ''} /></label>
      <button className="jd-toggle" type="button" aria-expanded={longJd} onClick={() => setLongJd(!longJd)}>
        {longJd ? '收起 JD' : '展开编辑 JD'}
      </button>
      <details className="job-options" open={job?.personal_notes ? true : undefined}>
        <summary>来源与个人备注（选填）</summary>
        <label>来源<input name="source" maxLength={100} defaultValue={job?.source ?? ''} /></label>
        <label>来源岗位 ID<input name="source_job_id" maxLength={255} defaultValue={job?.source_job_id ?? ''} /></label>
        <label>来源链接<input type="url" name="source_url" maxLength={2048} defaultValue={job?.source_url ?? ''} /></label>
        <label>个人备注<textarea name="personal_notes" rows={3} maxLength={4000} defaultValue={job?.personal_notes ?? ''} /></label>
      </details>
      {salaryNeedsReview && <p className="secondary-text" role="status">薪资原文已修改，请核对或清除已记录的结构化薪资。</p>}
      <SalaryFields current={job?.salary} candidate={salaryCandidate} />
      {job && <details className="job-options"><summary>导入全文</summary>
        <label>导入全文<textarea name="intake_raw_text" rows={5} maxLength={50000} defaultValue={job.intake_raw_text ?? ''} /></label>
      </details>}
      {!job && <InitialFields />}
    </>}
  />
}

function changedFields<T extends object>(values: T, stored: object) {
  return Object.fromEntries(Object.entries(values).filter(([field, value]) => {
    const previous = Reflect.get(stored, field) ?? null
    if (field === 'salary' && previous && value) {
      return Object.entries(value).some(([key, entry]) => (entry ?? null) !== (Reflect.get(previous, key) ?? null))
    }
    return previous !== (value ?? null)
  }))
}

export function localTime(value: string) {
  return new Intl.DateTimeFormat('sv-SE', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(value))
}

function MissingFilter({ field, label, filters }: {
  field: 'city' | 'source', label: string, filters: URLSearchParams,
}) {
  const [missing, setMissing] = useState(filters.get(field + '_missing') === 'true')
  return <div className="missing-filter">
    <label>{label}<input name={field} maxLength={100} disabled={missing} defaultValue={filters.get(field) ?? ''} /></label>
    <label className="check"><input name={field + '_missing'} value="true" type="checkbox" checked={missing}
      onChange={event => setMissing(event.target.checked)} />未填写{label}</label>
  </div>
}

function CompanyReview({ close }: { close: () => void }) {
  const groups = useRead<Schema['CompanyMatch'][][]>('/companies/duplicates')
  return <Drawer title="同名公司核对" close={close} centered>
    <section className="detail meeting-details">
      {!groups.value ? <Loading error={groups.error} retry={groups.retry} /> : groups.value.length === 0 ?
        <p>暂无规范化同名的公司。</p> : groups.value.map(group => <div className="review-group" key={group[0].id}>
          <h3>{group[0].name}</h3>
          <ul>{group.map(company => <li key={company.id}>
            <a href={'/jobs?q=' + encodeURIComponent(company.name) + '&archive=all'}>
              {company.name} · #{company.id}
            </a>{company.industry ? ' · ' + company.industry : ''}
          </li>)}</ul>
        </div>)}
    </section>
  </Drawer>
}

export function JobsPage() {
  const [query, setQuery] = useState(() => window.location.search.slice(1))
  const [adding, setAdding] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [companyReview, setCompanyReview] = useState(false)
  const [editing, setEditing] = useState<number>()
  const filters = new URLSearchParams(query)
  const data = useRead<Schema['JobPage']>('/jobs?' + query)
  const page = data.value?.page ?? 1

  function navigate(parameters: URLSearchParams) {
    const next = parameters.toString()
    window.history.replaceState(null, '', '/jobs' + (next ? '?' + next : ''))
    setQuery(next)
  }

  function submitFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = new URLSearchParams()
    for (const [field, value] of new FormData(event.currentTarget)) {
      if (typeof value === 'string' && value.trim()) {
        values.set(field, value.trim())
      }
    }
    navigate(values)
  }

  function goPage(number: number) {
    const next = new URLSearchParams(query)
    next.set('page', String(number))
    navigate(next)
  }

  const lastPage = Math.max(1, Math.ceil((data.value?.total ?? 0) / 20))
  useEffect(() => {
    if (data.value && page > lastPage) goPage(lastPage)
  }, [data.value, page, lastPage])

  return <>
    <header className="page-heading"><h1>岗位机会</h1><div className="actions">
      <button type="button" onClick={() => setCompanyReview(true)}>同名公司核对</button>
      <button disabled={!data.value?.total} onClick={() => setExporting(true)}>导出 CSV</button>
      <button className="primary" onClick={() => setAdding(true)}>新增岗位</button>
    </div></header>
    <form className="panel filters" onSubmit={submitFilters} key={query}>
      <label>关键词<input name="q" placeholder="岗位或公司名称" maxLength={200} defaultValue={filters.get('q') ?? ''} /></label>
      <label>状态<select name="status" defaultValue={filters.get('status') ?? ''}>
        <option value="">全部状态</option>
        {Object.entries(labels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></label>
      <MissingFilter field="city" label="城市" filters={filters} />
      <MissingFilter field="source" label="来源" filters={filters} />
      <label>归档范围<select name="archive" defaultValue={filters.get('archive') ?? ''}>
        <option value="">未归档</option><option value="archived">已归档</option><option value="all">全部岗位</option>
      </select></label>
      <label>排序<select name="sort" defaultValue={filters.get('sort') ?? ''}>
        <option value="">最近更新</option><option value="created_desc">最近创建</option><option value="name_asc">岗位名称</option>
      </select></label>
      <div className="actions"><button className="primary">筛选</button><button type="button" onClick={() => navigate(new URLSearchParams())}>重置</button></div>
    </form>
    {!data.value ? <Loading error={data.error} retry={data.retry} /> : <section className="panel results" aria-label="岗位结果">
      {data.value.items.length ? <div className="table-scroll"><table>
        <thead><tr><th>岗位名称</th><th>公司</th><th>城市</th><th>来源</th><th>薪资原文</th><th>状态</th><th>最近更新</th><th>操作</th></tr></thead>
        <tbody>{data.value.items.map(item => <tr key={item.id}>
          <td><a href={'/jobs/' + item.id + (query ? '?from=' + encodeURIComponent(query) : '')}>{item.name}</a></td>
          <td>{item.company_name}</td><td>{item.city ?? '—'}</td><td>{item.source ?? '—'}</td><td>{item.salary_raw ?? '—'}</td>
          <td><Status value={item.status} /> {item.archived_at && <span className="tag">已归档</span>}</td>
          <td>{localTime(item.business_updated_at)}</td>
          <td className="row-actions"><div className="actions">
            {!item.archived_at && <button onClick={() => setEditing(item.id)} aria-label={'编辑 ' + item.name}>编辑</button>}
            <ArchiveAction job={item} onChanged={data.retry} />
          </div></td>
        </tr>)}</tbody>
      </table></div> : <p className="empty">{query ? '没有符合当前筛选的岗位' : '还没有岗位。新增一个岗位开始记录。'}</p>}
      <footer className="pagination"><span>共 {data.value.total} 条 · 第 {page} / {lastPage} 页</span>
        <div className="actions"><button disabled={page <= 1} onClick={() => goPage(page - 1)}>上一页</button>
          <button disabled={page >= lastPage} onClick={() => goPage(page + 1)}>下一页</button></div>
      </footer>
    </section>}
    {adding && <JobDrawer close={() => setAdding(false)} onSaved={result => {
      window.location.assign('/jobs/' + result.resource_id + (query ? '?from=' + encodeURIComponent(query) : ''))
    }} />}
    {editing !== undefined && <LoadEditDrawer id={editing} close={() => setEditing(undefined)} onSaved={data.retry} />}
    {companyReview && <CompanyReview close={() => setCompanyReview(false)} />}
    {exporting && <ExportDrawer query={query} close={() => setExporting(false)} />}
  </>
}

function LoadEditDrawer({ id, close, onSaved }: { id: number, close: () => void, onSaved: () => void }) {
  const data = useRead<Schema['JobDetail']>('/jobs/' + id)
  if (!data.value) return <Drawer title="编辑岗位" close={close}><Loading error={data.error} retry={data.retry} /></Drawer>
  return <JobDrawer job={data.value} close={close} onSaved={() => {
    close()
    onSaved()
  }} />
}

function ArchiveAction({ job, onChanged }: { job: Schema['JobSummary'], onChanged: () => void }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const previous = useRef<{ version: number, key: string } | undefined>(undefined)

  async function changeArchive() {
    const restore = !!job.archived_at
    setBusy(true)
    setError('')
    if (previous.current?.version !== job.version) previous.current = { version: job.version, key: crypto.randomUUID() }
    try {
      await write('/jobs/' + job.id + (restore ? '/restore' : '/archive'), 'POST', {}, previous.current.key, job.version)
      previous.current = undefined
      setConfirming(false)
      onChanged()
    } catch (problem) {
      setError(errorMessage(problem))
      if (problem instanceof ApiError && problem.status < 500) previous.current = undefined
    } finally {
      setBusy(false)
    }
  }

  return <>
    <button disabled={busy} onClick={() => setConfirming(true)}>{job.archived_at ? '恢复岗位' : '归档岗位'}</button>
    {confirming && <Drawer centered title={job.archived_at ? '恢复岗位' : '归档岗位'} close={() => {
      if (!busy) setConfirming(false)
    }}><section className="detail"><p>{job.name}</p>
      {error && <p className="form-error" role="alert">{error} <button onClick={onChanged}>重新读取</button></p>}
      <div className="actions"><button disabled={busy} onClick={() => setConfirming(false)}>取消</button>
        <button className="primary" disabled={busy} onClick={changeArchive}>{job.archived_at ? '确认恢复' : '确认归档'}</button>
      </div></section></Drawer>}
  </>
}

export function JobDetail({ id }: { id: number }) {
  const data = useRead<Schema['JobDetail']>('/jobs/' + id)
  const [editing, setEditing] = useState<'job' | 'company' | null>(null)
  const from = new URLSearchParams(location.search).get('from')
  const origin = new URLSearchParams(location.search).get('origin')
  const back = origin === 'interviews' ? '/interviews' : origin === 'pipeline' ? '/pipeline' + location.hash :
    '/jobs' + (from ? '?' + new URLSearchParams(from).toString() : '')
  const backLabel = origin === 'interviews' ? '返回面试记录' : origin === 'pipeline' ? '返回进度看板' : '返回岗位机会'

  if (!data.value) return <><a href={back}>{backLabel}</a><Loading error={data.error} retry={data.retry} /></>
  const job = data.value

  return <>
    <a href={back}>{backLabel}</a>
    <header className="page-heading"><div><h1>{job.name}</h1><Status value={job.status} />
      {job.archived_at && <span className="tag">已归档</span>}</div>
      <div className="actions">{!job.archived_at && <button className="primary" onClick={() => setEditing('job')}>编辑岗位</button>}
        <ArchiveAction job={job} onChanged={data.retry} /></div></header>
    {job.salary && <p className="secondary-text">{salaryLabel(job.salary)}</p>}
    {job.intake_raw_text && <details className="panel detail"><summary>导入全文</summary><p className="plaintext">{job.intake_raw_text}</p></details>}
    <div className="details-grid">
      <section className="panel detail"><h2>岗位信息</h2>
        <dl><dt>城市</dt><dd>{job.city ?? '—'}</dd><dt>来源</dt><dd>{job.source ?? '—'}</dd>
          <dt>来源岗位 ID</dt><dd>{job.source_job_id ?? '—'}</dd><dt>薪资原文</dt><dd>{job.salary_raw ?? '—'}</dd>
          <dt>最近更新</dt><dd>{localTime(job.business_updated_at)}</dd>
          <dt>来源链接</dt><dd>{job.source_url ? <a href={job.source_url} target="_blank" rel="noreferrer">打开链接</a> : '—'}</dd></dl>
      </section>
      <section className="panel detail"><div className="section-heading"><h2>公司资料</h2>
        {!job.archived_at && <button onClick={() => setEditing('company')}>编辑公司</button>}</div>
        <dl><dt>公司名称</dt><dd>{job.company_name}</dd><dt>行业</dt><dd>{job.company.industry ?? '—'}</dd>
          <dt>网站</dt><dd>{job.company.website ? <a href={job.company.website} target="_blank" rel="noreferrer">打开网站</a> : '—'}</dd>
          <dt>公司备注</dt><dd className="plaintext">{job.company.notes ?? '—'}</dd></dl>
      </section>
      <section className="panel detail"><h2>原始 JD</h2><p className="plaintext">{job.jd ?? '—'}</p></section>
      <section className="panel detail"><h2>个人备注</h2><p className="plaintext">{job.personal_notes ?? '—'}</p></section>
      <ProcessPanel job={job} refresh={data.retry} />
      <JobMeetings job={job} refresh={data.retry} />
    </div>
    {editing === 'job' && <JobDrawer job={job} close={() => setEditing(null)} onSaved={() => { setEditing(null); data.retry() }} />}
    {editing === 'company' && <EditDrawer title="编辑公司" endpoint={'/companies/' + job.company.id}
      version={job.company.version} fields={<CompanyFields company={job.company} />}
      toBody={form => changedFields(companyBody(form), job.company)}
      reload={async () => (await read<Schema['JobDetail']>('/jobs/' + job.id)).company}
      close={() => setEditing(null)} onSaved={() => { setEditing(null); data.retry() }} />}
  </>
}
