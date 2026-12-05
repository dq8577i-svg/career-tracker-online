import { useState } from 'react'
import type { Schema } from './client'
import { JobDrawer, labels, Loading, localTime, Status, useRead } from './jobs'

export function Dashboard() {
  const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone
  const data = useRead<Schema['Dashboard']>('/dashboard?time_zone=' + encodeURIComponent(timeZone))
  const [adding, setAdding] = useState(false)
  const view = data.value
  const accepted = view?.distribution.find(group => group.status === 'ACCEPTED')?.total
  return <>
    <header className="page-heading"><div><h1>工作台</h1>
      {view && <p className="secondary-text" role="status">已更新于 {localTime(view.snapshot_at)}</p>}
    </div><button className="primary" onClick={() => setAdding(true)}>新增岗位</button></header>
    {!view ? <Loading error={data.error} retry={data.retry} /> : <>
      <div className="metric-grid">
        {[
          ['岗位总数', view.total, '/jobs'], ['累计已投递', view.applied], ['当前面试中', view.interviewing, '/jobs?status=INTERVIEWING'],
          ['待处理 Offer', view.offers, '/jobs?status=OFFER'], ['已接受', accepted, '/jobs?status=ACCEPTED'],
          ['已完成面试', view.completed_interviews],
        ].map(([name, value, href]) => <div className="panel metric" key={name}>
          <span>{typeof href === 'string' ? <a href={href}>{name}</a> : name}</span><strong>{value}</strong>
        </div>)}
      </div>
      <div className="details-grid dashboard-grid">
        <section className="panel detail"><h2>当前状态分布</h2><ul className="distribution">
          {view.distribution.map(group => <li key={group.status}>
            <a href={'/jobs?status=' + group.status}>{labels[group.status]}</a>
            <meter data-status={group.status.toLowerCase()} max={Math.max(1, view.total)} value={group.total} aria-label={labels[group.status]} />
            <span>{group.total}</span>
          </li>)}
        </ul></section>
        <section className="panel detail"><h2>近期面试</h2>
          {view.upcoming.length ? view.upcoming.map(item => <div className="dashboard-row" key={item.id}>
            <a href={'/interviews?interview=' + item.id}>{item.job_name} · 第 {item.round} 轮</a>
            <span>{item.company_name} · {localTime(item.scheduled_at)}</span>
          </div>) : <p className="empty">近期没有已确定时间的面试</p>}
        </section>
        <section className="panel detail dashboard-recent"><h2>最近更新</h2>
          {view.recent.length ? <div className="dashboard-recent-list">{view.recent.map(item => <div className="dashboard-row" key={item.id}>
            <div><a href={'/jobs/' + item.id}>{item.name}</a> <Status value={item.status} /></div>
            <span>{item.company_name} · {localTime(item.business_updated_at)}</span>
          </div>)}</div> : <p className="empty">还没有岗位记录</p>}
        </section>
      </div>
    </>}
    {adding && <JobDrawer close={() => setAdding(false)} onSaved={result => location.assign('/jobs/' + result.resource_id)} />}
  </>
}
