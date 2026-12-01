import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import { HashRouter, Navigate, Route, Routes } from 'react-router-dom'

import { api } from './lib/api'
import { clearLegacyOfflineMode, shouldWatchAccount } from './lib/account'
import { AppLoader } from './components/AppLoader'
import { AppShell } from './components/AppShell'
import { RouteErrorBoundary } from './components/ErrorBoundary'
import { ConnectorsPage } from './pages/ConnectorsPage'
import { EditorPage } from './pages/EditorPage'
import { JobsPage } from './pages/JobsPage'
import { KnowledgePage } from './pages/KnowledgePage'
import { LoginPage } from './pages/LoginPage'
import { ModelsPage } from './pages/ModelsPage'
import { SettingsPage } from './pages/SettingsPage'
import { SummaryLibraryPage } from './pages/SummaryLibraryPage'
import { WorkbenchPage } from './pages/WorkbenchPage'
import type { AccountStatus } from './types'

// 富文本编辑器（TipTap）只在打开总结稿时才需要，单独切一个包，
// 不要让它的体积压在首屏上
const SummaryEditorPage = lazy(() =>
  import('./pages/SummaryEditorPage').then((module) => ({ default: module.SummaryEditorPage })),
)

// 进工作台的动画至少显示这么久：本机接口通常几十毫秒就回来了，
// 一闪而过反而像界面卡了一下，看不出是"正在进入"
const ENTER_MIN_MS = 500

// 后台封号不会向本机推送事件，只能由已登录窗口定期向账号服务确认状态。
// 10 秒足够及时，同时不会让 Supabase 的 Auth 请求量失控。
const ACCOUNT_CHECK_MS = 10_000

export default function App() {
  const [account, setAccount] = useState<AccountStatus | null>(null)
  const [enteringWorkbench, setEnteringWorkbench] = useState(false)

  const loadAccount = useCallback(() => {
    // 老版本留下的「离线查看」标记清掉：数据现在按账号分空间，不登录什么都看不到
    clearLegacyOfflineMode()
    return api
      .accountStatus()
      .then(setAccount)
      .catch(() => setAccount(null))
  }, [])

  /** 登录成功后进入工作台：先把账号状态取回来，期间放加载动画 */
  const enterWorkbench = useCallback(() => {
    setEnteringWorkbench(true)
    const startedAt = Date.now()
    return loadAccount().finally(() => {
      const rest = Math.max(0, ENTER_MIN_MS - (Date.now() - startedAt))
      window.setTimeout(() => setEnteringWorkbench(false), rest)
    })
  }, [loadAccount])

  useEffect(() => {
    void loadAccount()
  }, [loadAccount])

  // 登录后持续确认账号状态，识别封号或强制下线；登录页不再后台轮询。
  const accountWatchEnabled = shouldWatchAccount(account)
  useEffect(() => {
    if (!accountWatchEnabled) return
    let active = true
    let checking = false

    const check = async () => {
      if (!active || checking || document.visibilityState === 'hidden') return
      checking = true
      try {
        const next = await api.accountStatus()
        if (active) setAccount(next)
      } catch {
        // 短暂断网不能把用户误踢回登录页；下一次轮询或窗口聚焦时再查。
      } finally {
        checking = false
      }
    }

    const timer = window.setInterval(() => void check(), ACCOUNT_CHECK_MS)
    const onFocus = () => void check()
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible') void check()
    }
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => {
      active = false
      window.clearInterval(timer)
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [accountWatchEnabled])

  if (!account || enteringWorkbench) {
    return (
      <div className="login-screen app-loader-screen">
        <AppLoader label={enteringWorkbench ? '正在进入工作台…' : '正在检查登录状态…'} />
      </div>
    )
  }

  // 必须登录：数据按账号分空间，没登录就没有任何账号的内容可看
  if (!account.logged_in) {
    return <LoginPage onLoggedIn={enterWorkbench} />
  }

  return (
    <HashRouter>
      <RouteErrorBoundary>
        <Routes>
        <Route element={<AppShell />}>
          <Route index element={<WorkbenchPage />} />
          <Route path="summaries" element={<SummaryLibraryPage />} />
          <Route path="knowledge" element={<KnowledgePage />} />
          {/* 文案库并进总结文档了：老链接与书签照旧能用 */}
          <Route path="library" element={<Navigate to="/summaries" replace />} />
          <Route path="jobs" element={<JobsPage />} />
          <Route path="models" element={<ModelsPage />} />
          <Route path="connectors" element={<ConnectorsPage />} />
          <Route path="settings" element={<SettingsPage />} />
        </Route>
        <Route path="documents/:id" element={<EditorPage />} />
        <Route
          path="summaries/:id"
          element={
            <Suspense fallback={<p className="batch-preflight pending">正在加载编辑器…</p>}>
              <SummaryEditorPage />
            </Suspense>
          }
        />
        </Routes>
      </RouteErrorBoundary>
    </HashRouter>
  )
}

