import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import { HashRouter, Route, Routes } from 'react-router-dom'

import { api } from './lib/api'
import { isOfflineMode } from './lib/account'
import { AppShell } from './components/AppShell'
import { ConnectorsPage } from './pages/ConnectorsPage'
import { EditorPage } from './pages/EditorPage'
import { JobsPage } from './pages/JobsPage'
import { LibraryPage } from './pages/LibraryPage'
import { LoginPage } from './pages/LoginPage'
import { ModelsPage } from './pages/ModelsPage'
import { SettingsPage } from './pages/SettingsPage'
import { SummariesPage } from './pages/SummariesPage'
import { WorkbenchPage } from './pages/WorkbenchPage'
import type { AccountStatus } from './types'

// 富文本编辑器（TipTap）只在打开总结稿时才需要，单独切一个包，
// 不要让它的体积压在首屏上
const SummaryEditorPage = lazy(() =>
  import('./pages/SummaryEditorPage').then((module) => ({ default: module.SummaryEditorPage })),
)

export default function App() {
  const [account, setAccount] = useState<AccountStatus | null>(null)
  const offline = isOfflineMode()

  const loadAccount = useCallback(() => {
    api
      .accountStatus()
      .then(setAccount)
      .catch(() => setAccount(null))
  }, [])

  useEffect(() => {
    loadAccount()
  }, [loadAccount])

  if (!account) {
    return (
      <div className="login-screen">
        <p className="batch-preflight pending">正在检查登录状态…</p>
      </div>
    )
  }

  // 必须登录才能干活；未登录时只留一个「看本机已有内容」的读口子
  if (!account.logged_in && !offline) {
    return <LoginPage account={account} onLoggedIn={loadAccount} />
  }

  return (
    <HashRouter>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<WorkbenchPage />} />
          <Route path="summaries" element={<SummariesPage />} />
          <Route path="library" element={<LibraryPage />} />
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
    </HashRouter>
  )
}

