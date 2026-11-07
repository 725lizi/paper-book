// 应用外壳：顶部导航、全局健康检查与 Read/Chat/Touch 三个页面的路由布局。
import { useCallback, useEffect, useRef, useState } from 'react'
import { NavLink, Navigate, Route, Routes } from 'react-router-dom'
import Chat from './pages/Chat.jsx'
import Read from './pages/Read.jsx'
import Touch from './pages/Touch.jsx'
import { API_BASE_URL, getHealth } from './api/client.js'

const NAV_ITEMS = [
  { to: '/read', label: '阅读 Read' },
  { to: '/chat', label: '对话 Chat' },
  { to: '/touch', label: '触控 Touch' },
]

const HEALTH_TEXT = {
  checking: '检查中…',
  ok: '后端已连接',
  down: '后端未连接',
}

export default function App() {
  const [health, setHealth] = useState({
    state: 'checking',
    detail: '正在检查后端服务…',
  })
  const healthControllerRef = useRef(null)

  const checkHealth = useCallback(async () => {
    healthControllerRef.current?.abort()
    const controller = new AbortController()
    healthControllerRef.current = controller
    setHealth({ state: 'checking', detail: '正在检查后端服务…' })

    try {
      const data = await getHealth({ signal: controller.signal })
      setHealth({
        state: 'ok',
        detail: `后端已连接（status: ${data.status}）`,
      })
    } catch (error) {
      if (error?.name === 'AbortError') return
      setHealth({
        state: 'down',
        detail: error?.message || '无法连接后端服务。',
      })
    }
  }, [])

  useEffect(() => {
    checkHealth()
    return () => healthControllerRef.current?.abort()
  }, [checkHealth])

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            📖
          </span>
          <div>
            <p className="brand-kicker">纸书智伴</p>
            <h1>绘本伴读小站</h1>
          </div>
        </div>

        <nav className="nav" aria-label="主导航">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) =>
                `nav-link${isActive ? ' is-active' : ''}`
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>

        <button
          type="button"
          className={`status-pill status-${health.state}`}
          onClick={checkHealth}
          title={`${health.detail} 点击重新检查。`}
        >
          <span className="status-dot" aria-hidden="true" />
          <span>{HEALTH_TEXT[health.state]}</span>
          <span className="status-retry">
            {health.state === 'checking' ? '' : '重试'}
          </span>
        </button>
      </header>

      {health.state === 'down' && (
        <div className="backend-banner" role="status">
          <strong>后端暂时连不上。</strong>
          <span>{health.detail}</span>
          <span>
            请确认后端已在 8010 端口启动；如果改过地址，请检查 frontend/.env 的
            VITE_API_BASE_URL 和 vite.config.js 的代理目标。
          </span>
          <button type="button" className="btn btn-small" onClick={checkHealth}>
            重新检查
          </button>
        </div>
      )}

      <main className="page">
        <Routes>
          <Route path="/" element={<Navigate to="/read" replace />} />
          <Route path="/read" element={<Read />} />
          <Route path="/chat" element={<Chat />} />
          <Route path="/touch" element={<Touch />} />
          <Route path="*" element={<Navigate to="/read" replace />} />
        </Routes>
      </main>

      <footer className="footer">
        <span>纸书智伴 · 纸质绘本多模态智能伴读</span>
        <span className="footer-api">
          接口：{API_BASE_URL || 'Vite 代理（/api、/health）'}
        </span>
      </footer>
    </div>
  )
}
