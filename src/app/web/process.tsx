import { useState } from 'react'
import type { FormEvent } from 'react'
import type { Schema } from './client'
import { read } from './client'
import { EditDrawer, labels, Loading, localTime, optional, Status, useRead } from './jobs'

type Stage = Schema['JobSummary']['status']
type Action = 'transitions' | 'application-fact' | 'corrections'
type History = Schema['History']

const allowed: Record<Stage, Stage[]> = {
  SAVED: ['APPLIED', 'WITHDRAWN'],
  APPLIED: ['INTERVIEWING', 'OFFER', 'REJECTED', 'WITHDRAWN'],
  INTERVIEWING: ['OFFER', 'REJECTED', 'WITHDRAWN'],
  OFFER: ['ACCEPTED', 'REJECTED', 'WITHDRAWN'],
  ACCEPTED: [], REJECTED: [], WITHDRAWN: [],
}

function nowInput() {
  const now = new Date()
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000)
  return local.toISOString().slice(0, 16)
}

export function toInstant(value: string | null) {
  return value ? new Date(value).toISOString() : null
}

function timeFact(form: FormData, field: string) {
  const day = optional(form, field + '_date')
  return day ? { date: day } : { timestamp: toInstant(optional(form, field + '_time')) }
}

function TimeFields({ title, field }: { title: string, field: string }) {
  const [precision, setPrecision] = useState('')
  return <div className="fields-grid">
    <label>{title}<select value={precision} onChange={event => setPrecision(event.target.value)}>
      <option value="">未知</option><option value="day">仅日期</option><option value="time">日期和时间</option>
    </select></label>
    {precision === 'day' && <label>{title}日期<input type="date" name={field + '_date'} required /></label>}
    {precision === 'time' && <label>{title}日期和时间<input type="datetime-local" name={field + '_time'} required /></label>}
  </div>
}

function StageOptions({ values }: { values: Stage[] }) {
  return <>{values.map(stage => <option value={stage} key={stage}>{labels[stage]}</option>)}</>
}

export function InitialFields() {
  const [enabled, setEnabled] = useState(false)
  const [applied, setApplied] = useState(false)
  return <section className="initial-fields">
    <label className="check"><input type="checkbox" name="historical" checked={enabled}
      onChange={event => setEnabled(event.target.checked)} />补录已有求职进展</label>
    {enabled && <>
      <label>历史状态<select name="initial_status"><StageOptions values={Object.keys(labels) as Stage[]} /></select></label>
      <TimeFields field="initial_event" title="实际发生时间" />
      <label className="check"><input type="checkbox" name="initial_applied" checked={applied}
        onChange={event => setApplied(event.target.checked)} />确认曾实际投递</label>
      {applied && <>
        <TimeFields field="initial_application" title="实际投递时间" />
        <label>投递渠道<input name="initial_channel" maxLength={100} /></label>
      </>}
      <label>历史依据<textarea name="initial_basis" maxLength={1000} required /></label>
    </>}
  </section>
}

export function initialFrom(form: FormData): Schema['JobCreate']['initial'] {
  if (!form.has('historical')) return undefined
  const confirmed = form.has('initial_applied')
  return {
    status: String(form.get('initial_status')) as Stage, basis: String(form.get('initial_basis')),
    time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    occurred: timeFact(form, 'initial_event'), application_confirmed: confirmed,
    applied: confirmed ? timeFact(form, 'initial_application') : undefined,
    channel: confirmed ? optional(form, 'initial_channel') : undefined,
  }
}

function StateDrawer({ job, action, event, close, onSaved }: {
  job: Schema['JobSummary'], action: Action, event?: History, close: () => void, onSaved: () => void,
}) {
  const [target, setTarget] = useState<Stage>(allowed[job.status][0] ?? job.status)
  const titles: Record<Action, string> = {
    transitions: '更新求职状态', 'application-fact': '补记投递事实', corrections: '纠正最近状态',
  }
  const needsReason = target === 'REJECTED' || target === 'WITHDRAWN'
  const correctionTargets = event?.from_status ? [event.from_status] :
    (Object.keys(labels) as Stage[]).filter(stage => stage !== job.status)
  return <EditDrawer title={titles[action]} endpoint={'/jobs/' + job.id + '/' + action}
    centered method="POST" version={job.version}
    reload={() => read<Schema['JobDetail']>('/jobs/' + job.id)}
    close={close} onSaved={() => { close(); onSaved() }}
    toBody={form => {
      if (action === 'application-fact') return {
        time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        basis: String(form.get('basis')), applied: timeFact(form, 'job_application'),
        channel: optional(form, 'channel'),
      }
      if (action === 'corrections') return {
        event_id: event?.id, target: String(form.get('target')), reason: String(form.get('reason')),
      }
      return {
        time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        target, occurred_at: toInstant(optional(form, 'occurred_at')),
        application_channel: target === 'APPLIED' ? optional(form, 'channel') : undefined,
        reason: optional(form, 'reason') ?? undefined,
      }
    }}
    fields={<>
      <p className="secondary-text">{job.company_name} · {job.name}</p>
      {action === 'transitions' && <>
        <label>目标状态<select value={target} onChange={change => setTarget(change.target.value as Stage)}>
          <StageOptions values={allowed[job.status]} />
        </select></label>
        <label>实际发生时间<input name="occurred_at" type="datetime-local" required defaultValue={nowInput()} /></label>
        {target === 'APPLIED' && <label>投递渠道<input name="channel" maxLength={100} required /></label>}
        <label>{needsReason ? '终止或撤回原因' : '说明'}<textarea name="reason" maxLength={1000} required={needsReason} /></label>
      </>}
      {action === 'application-fact' && <>
        <TimeFields field="job_application" title="实际投递时间" />
        <label>投递渠道<input name="channel" maxLength={100} /></label>
        <label>已知事实依据<textarea name="basis" maxLength={1000} required /></label>
      </>}
      {action === 'corrections' && <>
        <p>原事件 #{event?.id}，纠正后仍可在时间线查看。</p>
        <label>纠正后状态<select name="target"><StageOptions values={correctionTargets} /></select></label>
        <label>纠错原因<textarea name="reason" maxLength={1000} required /></label>
        <label className="check"><input type="checkbox" required />确认保留原事件并追加纠错记录</label>
      </>}
    </>}
  />
}

export function ProcessPanel({ job, refresh }: { job: Schema['JobDetail'], refresh: () => void }) {
  const history = useRead<History[]>('/jobs/' + job.id + '/history')
  const [action, setAction] = useState<Action>()
  const recent = history.value?.[0]
  const canTransition = allowed[job.status].length > 0
  return <>
    <section className="panel detail">
      <div className="section-heading"><h2>求职过程</h2><div className="actions">
        {!job.archived_at && canTransition && <button onClick={() => setAction('transitions')}>
          {job.status === 'SAVED' ? '更新状态 / 记录投递' : '更新状态'}
        </button>}
        {!job.archived_at && job.status !== 'SAVED' && (!job.applied.timestamp && !job.applied.date || !job.application_channel) &&
          <button onClick={() => setAction('application-fact')}>补记投递事实</button>}
      </div></div>
      <dl>
        <dt>投递事实</dt><dd>{job.application_confirmed ? '已确认实际投递' : job.status === 'SAVED' ? '尚未投递' : '未登记'}</dd>
        <dt>实际投递时间</dt><dd>{job.applied.timestamp ? localTime(job.applied.timestamp) : job.applied.date ?? '未知'}</dd>
        <dt>投递渠道</dt><dd>{job.application_channel ?? '未知'}</dd>
      </dl>
    </section>
    <section className="panel detail">
      <div className="section-heading"><h2>状态历史</h2>
        {!job.archived_at && recent && recent.kind !== 'CORRECTION' && <button onClick={() => setAction('corrections')}>纠正最近状态</button>}
      </div>
      {!history.value ? <Loading error={history.error} retry={history.retry} /> : history.value.length === 0 ?
        <p className="secondary-text">暂无历史记录</p> :
        <ol className="timeline">{history.value.map(item => <li key={item.id}>
          <div>{item.kind === 'INITIAL' ? '历史补录' : item.kind === 'CORRECTION' ? '纠错' : '状态变化'}
            {' · '}{item.from_status && labels[item.from_status] + ' → '}{labels[item.to_status]}
            {!item.effective && ' · 已纠正'}</div>
          <div className="secondary-text">实际发生 {item.occurred.timestamp ? localTime(item.occurred.timestamp) : item.occurred.date ?? '未知'} · 记录于 {localTime(item.recorded_at)}</div>
          {item.corrects_id && <small>关联事件 #{item.corrects_id}</small>}
          {item.reason && <p className="plaintext">{item.reason}</p>}
        </li>)}</ol>}
    </section>
    {action && <StateDrawer job={job} action={action} event={recent} close={() => setAction(undefined)} onSaved={() => {
      history.retry()
      refresh()
    }} />}
  </>
}

type Group = Schema['Pipeline']['groups'][number]

function PipelineGroup({ group, update, onEdit }: {
  group: Group, update: (group: Group) => void, onEdit: (job: Schema['JobSummary']) => void,
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function more(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const result = await read<Schema['Pipeline']>('/pipeline?status=' + group.status + '&page=' + (group.page + 1))
      const next = result.groups[0]
      const indexed = new Map([...group.items, ...next.items].map(job => [job.id, job]))
      update({ ...next, items: [...indexed.values()] })
    } catch {
      setError('无法读取更多岗位，请重试')
    } finally {
      setBusy(false)
    }
  }
  return <details className="pipeline-group panel" open>
    <summary><Status value={group.status} /> <span>{group.total}</span></summary>
    <ul className="pipeline-cards">{group.items.map(job => <li key={job.id}>
      <a href={'/jobs/' + job.id + '?origin=pipeline#' + group.status}>{job.name}</a>
      <small>{job.company_name} · {localTime(job.business_updated_at)}</small>
      {allowed[group.status].length > 0 && <button className="compact-action" onClick={() => onEdit(job)}>更新状态</button>}
    </li>)}</ul>
    {group.items.length < group.total && <form onSubmit={more}><button disabled={busy}>加载更多</button></form>}
    {error && <p role="alert">{error}</p>}
  </details>
}

export function Pipeline() {
  const data = useRead<Schema['Pipeline']>('/pipeline')
  const [job, setJob] = useState<Schema['JobSummary']>()
  const [pages, setPages] = useState<Partial<Record<Stage, Group>>>({})
  return <>
    <header className="page-heading"><h1>进度看板</h1></header>
    {!data.value ? <Loading error={data.error} retry={data.retry} /> :
      <section className="pipeline" aria-label="求职状态">
        {data.value.groups.map(first => <div key={first.status} id={first.status}><PipelineGroup
          group={pages[first.status] ?? first}
          update={group => setPages(old => ({ ...old, [group.status]: group }))}
          onEdit={setJob}
        /></div>)}
      </section>}
    {job && <StateDrawer job={job} action="transitions" close={() => setJob(undefined)} onSaved={() => {
      setPages({})
      data.retry()
    }} />}
  </>
}
