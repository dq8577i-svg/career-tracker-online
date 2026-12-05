import { createRoot } from 'react-dom/client'
import { useEffect, useRef, useState } from 'react'
import { apiFetch, ApiError, read, setCsrfToken } from './client'
import { AccountEntry, ProductHome, Settings } from './entry'
import type { Session } from './entry'
import { JobDetail, JobsPage } from './jobs'
import { Pipeline } from './process'
import { Interviews } from './interviews'
import { Dashboard } from './dashboard'
import './styles.css'

const accountEvents = new BroadcastChannel('career-account-events')
const path = location.pathname
const params = new URLSearchParams(location.search)
const isWorkspace = (value: string) => /^\/(?:workspace|jobs(?:\/\d+)?|pipeline|interviews|settings)$/.test(value)

function safeNext(value: string | null) {
  if (!value || !value.startsWith('/') || value.startsWith('//') || /[\\\u0000-\u001f]/.test(value)) return '/workspace'
  try {
    const target = new URL(value, location.origin)
    if (target.origin === location.origin && isWorkspace(target.pathname)) return target.pathname + target.search + target.hash
  } catch {
    return '/workspace'
  }
  return '/workspace'
}

function Workspace({ session, clear, logout }: { session: Session, clear: () => void, logout: () => Promise<void> }) {
  const job = path.match(/^\/jobs\/(\d+)$/)
  const [logoutError, setLogoutError] = useState('')
  async function attemptLogout() {
    try { await logout() } catch { setLogoutError('退出失败，请重试。') }
  }
  return <div className="shell">
    <aside className="sidebar"><a className="brand" href="/">Career Tracker</a>
      <p className="secondary-text">{session.kind === 'DEMO' ? '演示工作台' : '个人工作台'}</p>
      <nav aria-label="主导航">
        <a href="/workspace" aria-current={path === '/workspace' ? 'page' : undefined}>工作台</a>
        <a href="/jobs" aria-current={path.startsWith('/jobs') ? 'page' : undefined}>岗位机会</a>
        <a href="/pipeline" aria-current={path === '/pipeline' ? 'page' : undefined}>进度看板</a>
        <a href="/interviews" aria-current={path === '/interviews' ? 'page' : undefined}>面试记录</a>
        <a href="/settings" aria-current={path === '/settings' ? 'page' : undefined}>个人设置</a>
        {path !== '/settings' && <button type="button" onClick={attemptLogout}>退出登录</button>}
      </nav>
    </aside>
    <main className="workspace">{logoutError && <p role="alert">{logoutError}</p>}{job ? <JobDetail id={Number(job[1])} /> : path === '/jobs' ? <JobsPage /> :
      path === '/pipeline' ? <Pipeline /> : path === '/interviews' ? <Interviews /> :
        path === '/settings' ? <Settings session={session} clear={clear} logout={attemptLogout} /> : <Dashboard />}</main>
  </div>
}

function AccountApp() {
  const [session, setSession] = useState<Session | null>()
  const mode = useRef<Session['kind'] | undefined>(undefined)
  const [unavailable, setUnavailable] = useState(false)
  const next = safeNext(isWorkspace(path) ? path + location.search + location.hash : params.get('next'))

  useEffect(() => {
    const controller = new AbortController()
    function expired() {
      setCsrfToken('')
      setSession(null)
      location.replace('/login?expired=1' + (mode.current === 'DEMO' ? '&mode=demo' : '') + '&next=' + encodeURIComponent(next))
    }
    function restored(event: PageTransitionEvent) {
      if (event.persisted) location.reload()
    }
    function switched() {
      setCsrfToken('')
      setSession(null)
      location.reload()
    }
    window.addEventListener('career-session-ended', expired)
    window.addEventListener('pageshow', restored)
    accountEvents.addEventListener('message', switched)
    read<Session>('/auth/session', controller.signal).then(value => {
      setCsrfToken(value.csrf_token)
      mode.current = value.kind
      setSession(value)
      if (!isWorkspace(path)) location.replace(next)
    }).catch(error => {
      if (controller.signal.aborted) return
      setSession(null)
      if (!(error instanceof ApiError && error.status === 401)) setUnavailable(true)
      else if (isWorkspace(path)) location.replace('/login?next=' + encodeURIComponent(next))
    })
    return () => {
      controller.abort()
      window.removeEventListener('career-session-ended', expired)
      window.removeEventListener('pageshow', restored)
      accountEvents.removeEventListener('message', switched)
    }
  }, [next])

  function clear() {
    setCsrfToken('')
    setSession(null)
    accountEvents.postMessage('changed')
    location.replace('/login')
  }

  async function logout() {
    const response = await apiFetch('/auth/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
    if (!response.ok) throw new Error('logout')
    clear()
  }

  if (unavailable) return <main className="workspace"><p role="alert">无法读取登录状态。</p><button onClick={() => location.reload()}>重试</button></main>
  if (session === undefined || (session && !isWorkspace(path)) || (!session && isWorkspace(path))) {
    return <main className="workspace"><p role="status">正在确认登录状态…</p></main>
  }
  if (session) return <Workspace session={session} clear={clear} logout={logout} />
  return <AccountEntry next={next} setup={path === '/setup'} demo={params.get('mode') === 'demo'} expired={params.has('expired')}
    complete={() => { accountEvents.postMessage('changed'); location.replace(next) }} />
}

createRoot(document.getElementById('root')!).render(path === '/' ? <ProductHome /> : <AccountApp />)
