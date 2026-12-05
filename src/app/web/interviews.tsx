import { useState } from 'react'
import type { Schema } from './client'
import { read } from './client'
import { Drawer, EditDrawer, Loading, localTime, optional, useRead } from './jobs'
import { toInstant } from './process'

type Meeting = Schema['Interview']
type Parent = Pick<Schema['JobSummary'], 'id' | 'version' | 'name' | 'archived_at'>
type Group = Schema['InterviewPage']['group']
type Mode = 'new' | 'edit' | 'complete' | 'cancel' | 'details'

const groupNames: Record<Group, string> = {
  upcoming: '待进行', unscheduled: '时间未定', overdue: '已过期未完成', history: '历史',
}
const execution = { SCHEDULED: '已安排', COMPLETED: '已完成', CANCELLED: '已取消' }
const outcomes = { PENDING: '待定', PASSED: '通过', FAILED: '未通过' }

function localInput(value?: string | null) {
  if (!value) return ''
  const instant = new Date(value)
  return new Date(instant.getTime() - instant.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}

function ResultFields({ item }: { item?: Meeting }) {
  return <>
    <label>面试结果<select name="result" defaultValue={item?.result ?? 'PENDING'}>
      {Object.entries(outcomes).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
    </select></label>
    <label>实际面试问题<textarea name="questions" rows={4} maxLength={10000} defaultValue={item?.questions ?? ''} /></label>
    <label>面试复盘<textarea name="review" rows={4} maxLength={10000} defaultValue={item?.review ?? ''} /></label>
  </>
}

export function MeetingDrawer({ mode, item, parent, close, saved }: {
  mode: Mode, item?: Meeting, parent?: Parent, close: () => void, saved: (id: number) => void,
}) {
  const [historical, setHistorical] = useState(false)
  const [query, setQuery] = useState('')
  const choices = useRead<Schema['JobPage']>(mode === 'new' && !parent ? '/jobs?q=' + encodeURIComponent(query) : null)
  const titles = { new: '新增面试', edit: '编辑面试', complete: '完成面试', cancel: '取消面试', details: '面试详情' }
  if (mode === 'details' && item) return <Drawer title={titles.details} close={close}>
    <div className="detail meeting-details">
      <p>第 {item.round} 轮 · {execution[item.execution]}{item.result ? ' · ' + outcomes[item.result] : ''}</p>
      <p>{item.actual_at ? localTime(item.actual_at) : item.scheduled_at ? localTime(item.scheduled_at) : '时间未定'}</p>
      <h2>实际面试问题</h2><p className="plaintext">{item.questions ?? '—'}</p>
      <h2>面试复盘</h2><p className="plaintext">{item.review ?? '—'}</p>
    </div>
  </Drawer>
  const planning = mode === 'new' || (mode === 'edit' && item?.execution === 'SCHEDULED')
  const finishing = mode === 'complete' || mode === 'new' && historical
  const reviewing = finishing || mode === 'edit' && item?.execution === 'COMPLETED'
  return <EditDrawer title={titles[mode]} endpoint={item ? '/interviews/' + item.id : '/interviews'}
    version={item?.version} reload={item ? () => read<Meeting>('/interviews/' + item.id) : undefined}
    close={close} onSaved={record => { close(); saved(record.resource_id) }}
    toBody={form => {
      if (mode === 'cancel') return { action: 'cancel' }
      const scheduled = optional(form, 'scheduled_at')
      const schedule = planning ? { round: Number(form.get('round')),
        scheduled_at: item && scheduled === localInput(item.scheduled_at) ? item.scheduled_at : toInstant(scheduled) } : {}
      const result = reviewing ? { result: optional(form, 'result'), questions: optional(form, 'questions'),
        review: optional(form, 'review') } : {}
      const actual = finishing ? { actual_at: toInstant(optional(form, 'actual_at')) } : {}
      if (!item) {
        const selected = parent ?? choices.value?.items.find(job => String(job.id) === form.get('job_id'))
        return { ...schedule, ...actual, ...result, job_id: selected?.id, expected_job_version: selected?.version,
          execution: historical ? 'COMPLETED' : 'SCHEDULED' }
      }
      return { ...schedule, ...actual, ...result, action: finishing ? 'complete' : undefined }
    }}
    fields={<>
      {parent ? <p className="secondary-text">{parent.name}</p> : !item && <>
        <label>搜索岗位<input value={query} onChange={event => setQuery(event.target.value)} /></label>
        {choices.error && <Loading error={choices.error} retry={choices.retry} />}
        <label>关联岗位<select name="job_id" required>
          <option value="">选择有效岗位</option>{choices.value?.items.map(item => <option value={item.id} key={item.id}>
            {item.name} · {item.company_name}
          </option>)}
        </select></label>
      </>}
      {mode === 'cancel' && <label className="check"><input type="checkbox" required />确认取消并保留原安排</label>}
      {planning && <>
        <label>轮次<input type="number" name="round" min="1" max="999" required defaultValue={item?.round ?? 1} /></label>
        <label>安排时间<input type="datetime-local" name="scheduled_at" defaultValue={localInput(item?.scheduled_at)} /></label>
      </>}
      {mode === 'new' && <label className="check"><input type="checkbox" checked={historical}
        onChange={event => setHistorical(event.target.checked)} />登记已完成的历史面试</label>}
      {finishing && <label>实际发生时间<input type="datetime-local" name="actual_at" required /></label>}
      {reviewing && <ResultFields item={item} />}
    </>}
  />
}

function MeetingRow({ item, title, archived, choose }: {
  item: Meeting, title?: string, archived?: boolean, choose: (mode: Mode, item: Meeting) => void,
}) {
  const time = item.actual_at ?? item.scheduled_at
  return <article className="meeting-row">
    <div>
      {title && <a href={'/jobs/' + item.job_id + '?origin=interviews'}>{title}</a>}
      <strong>第 {item.round} 轮 · {execution[item.execution]}</strong>
      <span>{time ? localTime(time) : '时间未定'}{item.result ? ' · ' + outcomes[item.result] : ''}</span>
    </div>
    <div className="actions">
      <button onClick={() => choose('details', item)}>查看详情</button>
      {!archived && item.execution !== 'CANCELLED' && <button onClick={() => choose('edit', item)}>
        {item.execution === 'COMPLETED' ? '编辑复盘' : '改期'}
      </button>}
      {!archived && item.execution === 'SCHEDULED' && <>
        <button onClick={() => choose('complete', item)}>完成</button>
        <button onClick={() => choose('cancel', item)}>取消安排</button>
      </>}
    </div>
  </article>
}

export function JobMeetings({ job, refresh }: { job: Parent, refresh: () => void }) {
  const data = useRead<Meeting[]>('/jobs/' + job.id + '/interviews')
  const [dialog, setDialog] = useState<{ item?: Meeting, mode: Mode }>()
  return <section className="panel detail">
    <div className="section-heading"><h2>关联面试</h2>
      {!job.archived_at && <button onClick={() => setDialog({ mode: 'new' })}>新增面试</button>}
    </div>
    {!data.value ? <Loading error={data.error} retry={data.retry} /> : data.value.length ?
      data.value.map(item => <MeetingRow key={item.id} item={item} archived={!!job.archived_at}
        choose={(mode, item) => setDialog({ mode, item })} />) : <p className="secondary-text">暂无关联面试</p>}
    {dialog && <MeetingDrawer {...dialog} parent={job} close={() => setDialog(undefined)} saved={() => {
      data.retry()
      refresh()
    }} />}
  </section>
}

function MeetingGroup({ group, filter, asOf, choose }: {
  group: Group, filter: string, asOf: string, choose: (mode: Mode, item: Meeting) => void,
}) {
  const [page, setPage] = useState(1)
  const rows = useRead<Schema['InterviewPage']>('/interviews?group=' + group + '&page=' + page +
    '&as_of=' + encodeURIComponent(asOf) + (filter ? '&job_id=' + filter : ''))
  return <section className="panel detail" aria-label={groupNames[group]}>
    <h2>{groupNames[group]}{rows.value ? ' · ' + rows.value.total : ''}</h2>
    {!rows.value ? <Loading error={rows.error} retry={rows.retry} /> : <>
      {rows.value.items.length ? rows.value.items.map(item => <MeetingRow key={item.id} item={item}
        title={item.job_name + ' · ' + item.company_name} choose={choose} />) : <p className="secondary-text">暂无记录</p>}
      {rows.value.total > 20 && <div className="actions">
        <button disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</button>
        <button disabled={page * 20 >= rows.value.total} onClick={() => setPage(page + 1)}>下一页</button>
      </div>}
    </>}
  </section>
}

export function Interviews() {
  const [filter, setFilter] = useState('')
  const [jobQuery, setJobQuery] = useState('')
  const jobs = useRead<Schema['JobPage']>('/jobs?q=' + encodeURIComponent(jobQuery))
  const [asOf, setAsOf] = useState(() => new Date().toISOString())
  const [dialog, setDialog] = useState<{ item?: Meeting, mode: Mode }>()
  const selection = new URLSearchParams(location.search).get('interview')
  const selected = useRead<Meeting>(selection && /^\d+$/.test(selection) ? '/interviews/' + selection : null)
  const [selectedDismissed, setSelectedDismissed] = useState(false)
  return <>
    <header className="page-heading"><h1>面试记录</h1><button className="primary" onClick={() => setDialog({ mode: 'new' })}>新增面试</button></header>
    <form className="panel filters" onSubmit={event => {
      event.preventDefault()
      setFilter(String(new FormData(event.currentTarget).get('job_id') ?? ''))
    }}>
      <label>搜索岗位<input value={jobQuery} onChange={event => setJobQuery(event.target.value)} /></label>
      <label>岗位<select name="job_id"><option value="">全部岗位</option>
        {jobs.value?.items.map(job => <option key={job.id} value={job.id}>{job.name} · {job.company_name}</option>)}
      </select></label>
      <div className="actions"><button>筛选岗位</button></div>
    </form>
    {selection && selected.error && <Loading error={selected.error} retry={selected.retry} />}
    {selection && !selectedDismissed && selected.value && 'id' in selected.value && !dialog &&
      <MeetingDrawer mode="details" item={selected.value} close={() => setSelectedDismissed(true)} saved={() => undefined} />}
    <div className="details-grid interviews-grid">{(Object.keys(groupNames) as Group[]).map(group =>
      <MeetingGroup group={group} filter={filter} asOf={asOf} key={group + asOf + filter}
        choose={(mode, item) => setDialog({ mode, item })} />)}
    </div>
    {dialog && <MeetingDrawer {...dialog} close={() => setDialog(undefined)} saved={() => setAsOf(new Date().toISOString())} />}
  </>
}
