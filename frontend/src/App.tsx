import { lazy, Suspense } from 'react'
import { HashRouter, Navigate, Route, Routes } from 'react-router-dom'

import { AppShell } from './components/AppShell'
import { RouteErrorBoundary } from './components/ErrorBoundary'
import { ConnectorsPage } from './pages/ConnectorsPage'
import { EditorPage } from './pages/EditorPage'
import { JobsPage } from './pages/JobsPage'
import { KnowledgePage } from './pages/KnowledgePage'
import { ModelsPage } from './pages/ModelsPage'
import { SettingsPage } from './pages/SettingsPage'
import { SummaryLibraryPage } from './pages/SummaryLibraryPage'
import { WorkbenchPage } from './pages/WorkbenchPage'

// 富文本编辑器（TipTap）只在打开总结稿时才需要，单独切一个包，
// 不要让它的体积压在首屏上
const SummaryEditorPage = lazy(() =>
  import('./pages/SummaryEditorPage').then((module) => ({ default: module.SummaryEditorPage })),
)

export default function App() {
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
