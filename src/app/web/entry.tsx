import { useEffect, useState } from 'react'
import type { CSSProperties, FormEvent, ReactNode } from 'react'
import { apiFetch, read } from './client'
import './entry.css'

export type Session = { username: string, display_name: string | null, kind: 'PERSONAL' | 'DEMO', csrf_token: string }
type Availability = { setup_available: boolean, demo_available: boolean }
const metrics = [['活动岗位', 30], ['面试中', 5], ['已获 Offer', 3]] as const
const distribution = [['已收集',8,'#9aaca4'],['已投递',7,'#7b9fba'],['面试中',5,'#cba352'],['已获 Offer',3,'#438477'],['已接受',1,'#61956d'],['未通过',4,'#bb7677'],['已撤回',2,'#b5b9b5']] as const
const features = [['快速收集','粘贴招聘信息，自动提取可识别的字段。'],['清晰追踪','在看板上掌握每个岗位的当前进展。'],['持续复盘','保存面试安排、结果和个人复盘。'],['可靠保存','退出后重新登录，已保存的记录仍然可查。']]

export function Entrance({ children, home = false }: { children: ReactNode, home?: boolean }) {
  return <div className="product-entry"><header className="top wrap"><a className="brand" href="/"><span aria-hidden="true">▤</span>Career Tracker</a>
    <nav aria-label="产品导航">{home && <a href="#features" id="feature-link">产品功能</a>}
      <a className="button outline" href={home ? '/login' : '/'}>{home ? '登录' : '返回首页'}</a></nav></header>
    <main className="wrap">{children}</main><footer className="wrap bottom">Career Tracker · 个人求职管理工作台</footer></div>
}

function useAvailability() {
  const [value, setValue] = useState<Availability>()
  const [failed, setFailed] = useState(false)
  const [attempt, retry] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    read<Availability>('/auth/availability', controller.signal).then(setValue).catch(() => {
      if (!controller.signal.aborted) setFailed(true)
    })
    return () => controller.abort()
  }, [attempt])
  return { value, failed, retry: () => { setFailed(false); retry(count => count + 1) } }
}

export function ProductHome() {
  const availability = useAvailability()
  return <Entrance home><section className="hero"><h1>每一次职业机会，都值得认真记录。</h1>
    <p>从发现岗位到面试复盘，将分散的招聘信息整理成清晰、可追踪的求职进程。</p>
    <div className="actions">{availability.value?.demo_available ? <a className="button" href="/login?mode=demo">进入演示体验</a> :
      <button className="button" type="button" disabled={!availability.failed && !availability.value} onClick={availability.retry}>
        {availability.failed ? '重试演示入口' : availability.value ? '演示暂未开放' : '检查演示入口…'}</button>}
      <a className="button outline" href="/workspace">个人工作台</a></div></section>
    <figure className="board" aria-label="求职工作台预览"><figcaption className="board-top"><strong>Career Tracker / 工作台</strong><span>合成数据预览</span></figcaption>
      <div className="board-grid"><aside className="board-nav" aria-hidden="true">{['求职概览','岗位机会','进度看板','面试记录'].map(label => <span key={label}>{label}</span>)}</aside>
        <div className="board-main"><h2>求职概览</h2><div className="metrics">{metrics.map(([label, count]) => <div key={label}>{label}<strong>{count}</strong></div>)}</div>
          <p className="progress-label">求职进度</p><div className="progress" role="img" aria-label={distribution.map(([label,count]) => `${label} ${count}`).join('，')}>
            {distribution.map(([label,count,color]) => <span key={label} title={`${label} ${count}`} style={{ '--share': count, '--color': color } as CSSProperties} />)}</div>
          <p className="progress-label">近期面试</p><ul className="meetings"><li>AI 产品经理<span>一面</span></li><li>FDE 工程师<span>技术面</span></li><li>AI 应用工程师<span>终面</span></li></ul></div></div></figure>
    <section id="features" className="features" aria-label="产品功能">{features.map(([title, text]) => <article key={title}><h2>{title}</h2><p>{text}</p></article>)}</section>
  </Entrance>
}

function Secret({ label, name, newPassword = false, toggle = false }: { label: string, name: string, newPassword?: boolean, toggle?: boolean }) {
  const [visible, setVisible] = useState(false)
  const input = <input id={name} name={name} type={visible ? 'text' : 'password'} required maxLength={128}
    minLength={newPassword ? 12 : undefined} autoComplete={newPassword ? 'new-password' : 'current-password'} />
  return <div className="field"><label htmlFor={name}>{label}</label>{toggle ? <div className="password-row">{input}
    <button type="button" className="button outline" aria-label={(visible ? '隐藏' : '显示') + label} aria-pressed={visible} onClick={() => setVisible(!visible)}>{visible ? '隐藏' : '显示'}</button>
  </div> : input}</div>
}

function useAuthSubmit() {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>, endpoint: string, success: () => void, mode?: string) {
    event.preventDefault()
    const form = event.currentTarget
    const data = Object.fromEntries(new FormData(form))
    if (data.repeat !== undefined && data.repeat !== (data.new_password ?? data.password)) {
      setError('两次输入的密码不一致。')
      return
    }
    delete data.repeat
    if (mode) data.mode = mode
    setBusy(true)
    setError('')
    try {
      const response = await apiFetch(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })
      if (response.ok) success()
      else {
        const body = await response.json()
        setError(response.status === 429 && response.headers.get('Retry-After') ? `${body.message}，${response.headers.get('Retry-After')} 秒后可重试。` : body.message)
      }
    } catch {
      setError('无法连接本地服务，请重试。')
    } finally {
      for (const input of form.querySelectorAll<HTMLInputElement>('input')) {
        if (!['username', 'display_name'].includes(input.name)) input.value = ''
      }
      setBusy(false)
      requestAnimationFrame(() => form.querySelector<HTMLElement>('[role=alert]:not(:empty)')?.focus())
    }
  }
  return { error, busy, submit }
}

export function AccountEntry({ next, setup, demo, expired, complete }: { next: string, setup?: boolean, demo?: boolean, expired?: boolean, complete: () => void }) {
  const availability = useAvailability()
  const { error, busy, submit } = useAuthSubmit()
  if (setup && availability.value && !availability.value.setup_available) {
    return <Entrance><section className="card settings"><h1>工作台已初始化</h1><a href="/login">返回登录</a></section></Entrance>
  }
  const title = setup ? '创建个人账户' : '登录工作台'
  return <Entrance><section className="auth-grid"><aside className="context"><h2>{setup ? '准备你的工作台' : demo ? '体验独立演示空间' : '继续你的求职计划'}</h2>
    <p>{setup ? '账户创建后，使用新账户登录空白工作台。' : demo ? '演示记录为合成数据，改动留在你的演示账户。' : '账号下的岗位、面试与历史记录归你管理。'}</p></aside>
    <div className="auth-panel"><h1>{title}</h1><p className="lede">{setup ? '使用本机签发的一次性初始化凭证。' : demo ? '请输入获发的演示账户凭证，无需创建个人账户。' : '使用个人账户登录。'}</p>
      <form className="stack" onSubmit={event => submit(event, setup ? '/auth/setup' : '/auth/login', setup ? () => location.replace('/login') : complete, setup ? undefined : demo ? 'DEMO' : 'PERSONAL')}>
        {setup && <Secret label="初始化凭证" name="bootstrap_token" />}
        <label className="field">用户名<input required name="username" autoComplete="username" maxLength={setup ? 32 : 80} /></label>
        {setup && <label className="field">显示名称（选填）<input name="display_name" maxLength={80} /></label>}
        <Secret label="密码" name="password" newPassword={setup} toggle />
        {setup && <><Secret label="重复密码" name="repeat" newPassword /><p className="muted">密码使用 12–128 个字符，初始化凭证 15 分钟内有效。</p></>}
        <p className="notice" role="alert" tabIndex={-1}>{error || (expired ? '登录已过期，请重新登录。' : '')}</p>
        <button disabled={busy || (setup && !availability.value?.setup_available)} className="button">{busy ? '处理中…' : setup ? '创建账户' : '登录'}</button>
      </form>
      <div className="links">{setup || demo ? <a href={'/login?next=' + encodeURIComponent(next)}>返回个人登录</a> : <>
        {availability.value?.setup_available && <a href="/setup">本机首次使用</a>}
        {availability.value?.demo_available && <a href="/login?mode=demo">使用演示账户</a>}
      </>}</div>{availability.failed && <button className="button outline" onClick={availability.retry}>重试读取实例状态</button>}
    </div></section></Entrance>
}

export function Settings({ session, clear, logout }: { session: Session, clear: () => void, logout: () => Promise<void> }) {
  const { error, busy, submit } = useAuthSubmit()
  return <div className="product-entry"><section className="settings"><div className="settings-head"><div><h1>个人设置</h1><p className="lede">管理账户安全与工作台数据。</p></div><span className="mode">{session.kind === 'DEMO' ? '演示工作台' : '个人工作台'}</span></div>
    <div className="settings-grid"><article className="card"><h2>账号信息</h2><dl><dt>显示名称</dt><dd>{session.display_name || '未设置'}</dd><dt>用户名</dt><dd>{session.username}</dd></dl></article>
      <article className="card"><h2>账户安全</h2>{session.kind === 'PERSONAL' ? <form className="stack" onSubmit={event => submit(event, '/auth/password', clear)}>
        <Secret label="当前密码" name="current_password" /><Secret label="新密码" name="new_password" newPassword toggle /><Secret label="重复新密码" name="repeat" newPassword />
        <p className="muted">修改密码后，所有设备需重新登录。</p><p className="notice" role="alert" tabIndex={-1}>{error}</p><button className="button" disabled={busy}>修改密码</button>
      </form> : <p>演示账户的密码由维护者管理。</p>}</article>
      <article className="card"><h2>数据管理</h2><p>在岗位机会导出当前账户的 CSV，也可从岗位详情清除导入原文。</p><div className="links"><a href="/jobs">前往岗位机会</a><a href="/jobs?archive=archived">查看归档岗位</a></div></article>
      <article className="card"><h2>当前会话</h2><button type="button" className="button outline" onClick={logout}>退出登录</button></article></div>
  </section></div>
}
