import {
  Cable,
  Cpu,
  FileText,
  Library,
  ListTodo,
  Plus,
  Settings,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'

import { api } from '../lib/api'
import { leaveOfflineMode } from '../lib/account'
import type { AccountStatus, UpdateState } from '../types'

const navigation = [
  { to: '/', label: '新建项目', icon: Plus },
  { to: '/summaries', label: '总结文档', icon: FileText },
  { to: '/library', label: '文案库', icon: Library },
  { to: '/jobs', label: '任务队列', icon: ListTodo },
  { to: '/models', label: '模型管理', icon: Cpu },
  { to: '/connectors', label: '平台连接', icon: Cable },
  { to: '/settings', label: '设置', icon: Settings },
]

export function AppShell() {
  const navigate = useNavigate()
  const { pathname } = useLocation()
  // 版本号来自 /api/health（最稳的一个接口），更新提示来自 /api/updates
  const [version, setVersion] = useState('')
  const [update, setUpdate] = useState<UpdateState | null>(null)
  const [account, setAccount] = useState<AccountStatus | null>(null)

  // 侧栏底部显示当前账号：登录状态与退出入口都放在显眼处
  useEffect(() => {
    api
      .accountStatus()
      .then(setAccount)
      .catch(() => setAccount(null))
  }, [])

  async function signOut() {
    try {
      await api.accountLogout()
    } catch {
      // 服务端不可达也要让本机退出登录
    }
    leaveOfflineMode()
    window.location.reload()
  }

  function goLogin() {
    leaveOfflineMode()
    window.location.reload()
  }

  // 移动端从长列表切换页面时回到页首，避免新页面从旧滚动位置开始。
  useEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: 'auto' })
  }, [pathname])

  // 固定浅色主题：不再读取/切换主题，直接把根节点钉在 light。
  useEffect(() => {
    document.documentElement.dataset.theme = 'light'
  }, [])

  useEffect(() => {
    let active = true
    api
      .health()
      .then((info) => {
        if (active) setVersion(info.version)
      })
      .catch(() => undefined)
    return () => {
      active = false
    }
  }, [])

  // 版本状态：后端按设置节流，正常打开页面不会每次都打远程。
  useEffect(() => {
    let active = true
    api
      .updates()
      .then((state) => {
        if (active) setUpdate(state)
      })
      .catch(() => undefined)
    return () => {
      active = false
    }
  }, [])

  // 设置页检查/下载/跳过之后同步过来，两处提示始终是同一个来源。
  useEffect(() => {
    const sync = (event: Event) => {
      const detail = (event as CustomEvent<UpdateState>).detail
      if (detail) setUpdate(detail)
    }
    window.addEventListener('vtw:updates', sync)
    return () => window.removeEventListener('vtw:updates', sync)
  }, [])

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">跳到主要内容</a>
      <aside className="sidebar" aria-label="主导航">
        <button className="brand" type="button" onClick={() => navigate('/')} aria-label="返回新建项目">
          <span className="brand-mark"><FileText size={19} strokeWidth={2.1} /></span>
          <span>
            <strong>VidSpoiler</strong>
            {/* 版本号跟着「本地处理」走：它是程序自己的身份信息，不占页脚位置 */}
            <small>本地处理{version ? ` · v${version}` : ''}</small>
          </span>
        </button>


        <nav className="nav-list">
          {navigation.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === '/'}
              aria-label={item.label}
              title={item.label}
              className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}
            >
              <item.icon size={18} />
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="sidebar-account">
            <span className="account-label">账号</span>
            {account?.logged_in ? (
              <>
                <strong>{account.phone}</strong>
                <div className="account-actions">
                  <button className="text-button" type="button" onClick={() => void signOut()}>
                    退出登录
                  </button>
                </div>
              </>
            ) : (
              <>
                <strong>未登录</strong>
                <div className="account-actions">
                  <button className="text-button" type="button" onClick={goLogin}>
                    去登录
                  </button>
                </div>
              </>
            )}
          </div>
          <div className="footer-row">
            <div className="privacy-note">
              <span className="status-dot ready" />
              <span><strong>本地运行</strong><small>内容只存在这台电脑</small></span>
            </div>
          </div>
          {/* 只有真有新版本时才多出这一行提示，平时页脚保持两行结构 */}
          {update?.has_update && update.latest && (
            <button
              className="update-note"
              type="button"
              onClick={() => navigate('/settings')}
              title={`新版本 v${update.latest.version} 已发布，点击到设置页查看`}
            >
              <span className="status-dot ready" aria-hidden="true" />
              新版本 v{update.latest.version}
            </button>
          )}
        </div>
      </aside>
      <main className="main-content" id="main-content">
        <Outlet />
      </main>
    </div>
  )
}
