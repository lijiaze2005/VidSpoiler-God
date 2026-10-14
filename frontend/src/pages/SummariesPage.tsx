import { FileDown, FileText, LoaderCircle, PencilLine, Search, Trash2 } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { EmptyState } from '../components/EmptyState'
import { SummaryExportPreview } from '../components/ExportPreviewModal'
import { LoadMore } from '../components/LoadMore'
import { useSummaryCatalog } from '../lib/summaryCatalog'
import { api } from '../lib/api'
import type { SummaryDocument } from '../types'

// 总结文档库：这个应用的主产出。
// 与文案库同构（搜索 + 筛选 + 游标分页），但每行是总结稿，可直接编辑或导出。

const timeFormatter = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
})

function durationLabel(seconds: number) {
  if (!seconds) return '—'
  if (seconds < 60) return `${Math.round(seconds)} 秒`
  return `${Math.round(seconds / 60)} 分钟`
}

export function SummariesPage() {
  const navigate = useNavigate()
  const { catalog } = useSummaryCatalog()
  const [items, setItems] = useState<SummaryDocument[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [docType, setDocType] = useState('')
  // 搜索词/筛选一变就是一次新请求：用「请求键」推出 loading，
  // 省掉 effect 里那次同步 setState（同步写状态会多一轮级联渲染）
  const requestKey = `${query}\u0000${docType}`
  const [settledKey, setSettledKey] = useState('')
  const [loadingMore, setLoadingMore] = useState(false)
  const loading = loadingMore || settledKey !== requestKey
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState('')
  // 导出前先看一遍：这里存的是要预览的总结稿 id
  const [exportPreviewId, setExportPreviewId] = useState('')

  // 只负责发请求，不碰状态：这样它既能被 effect 用，也能被「加载更多」用
  const fetchPage = useCallback(
    (cursorValue: string | null) =>
      api.summaries({
        q: query || undefined,
        doc_type: docType || undefined,
        limit: 20,
        cursor: cursorValue,
      }),
    [docType, query],
  )

  // 搜索词或筛选项变化时重新从第一页取。
  // 状态只写在 promise 的回调里：effect 体内同步写会多一轮级联渲染。
  useEffect(() => {
    let active = true
    const key = `${query}\u0000${docType}`
    fetchPage(null)
      .then((page) => {
        if (!active) return
        setItems(page.items)
        setCursor(page.next_cursor)
        setError('')
      })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof Error ? reason.message : '读取总结文档失败')
      })
      .finally(() => {
        // 记下「这一轮取完了」：键还是当前这个键时，loading 自然落回 false
        if (active) setSettledKey(key)
      })
    return () => {
      active = false
    }
  }, [fetchPage, query, docType])

  const loadMore = async () => {
    if (!cursor) return
    setLoadingMore(true)
    try {
      const page = await fetchPage(cursor)
      setItems((current) => [...current, ...page.items])
      setCursor(page.next_cursor)
      setError('')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '读取总结文档失败')
    } finally {
      setLoadingMore(false)
    }
  }

  const remove = async (summary: SummaryDocument) => {
    if (!window.confirm(`删除「${summary.title}」？原始文案会保留。`)) return
    setBusyId(summary.id)
    try {
      await api.deleteSummary(summary.id)
      setItems((current) => current.filter((item) => item.id !== summary.id))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '删除失败')
    } finally {
      setBusyId('')
    }
  }

  const docTypeChoices = catalog?.groups.find((group) => group.id === 'doc_type')?.choices ?? []
  const typeLabel = (id: string) =>
    docTypeChoices.find((choice) => choice.id === id)?.label ?? id

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>总结文档</h1>
          <p className="page-sub">
            AI 生成的总结稿都在这里，可以继续编辑，也可以导出 Word / PDF。
          </p>
        </div>
      </header>

      <div className="library-toolbar">
        <label className="search-field">
          <Search size={16} />
          <input
            type="search"
            value={query}
            placeholder="搜索标题或正文"
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <select
          value={docType}
          onChange={(event) => setDocType(event.target.value)}
          aria-label="按文档类型筛选"
        >
          <option value="">全部类型</option>
          {docTypeChoices.map((choice) => (
            <option key={choice.id} value={choice.id}>
              {choice.label}
            </option>
          ))}
        </select>
      </div>

      {error && (
        <p className="batch-preflight issues" role="alert">
          {error}
        </p>
      )}

      {items.length === 0 && !loading ? (
        <EmptyState
          icon={FileText}
          title="还没有总结文档"
          description="到工作台提交一条视频链接或本地文件，提取完成会自动生成总结稿。"
        />
      ) : (
        <ul className="summary-list">
          {items.map((summary) => (
            <li key={summary.id} className="summary-row">
              <button
                className="summary-main"
                type="button"
                title="点击查看编辑"
                onClick={() => navigate(`/summaries/${summary.id}`)}
              >
                <span className="summary-title">{summary.title}</span>
                <span className="summary-meta">
                  <span className="summary-type">{typeLabel(summary.doc_type)}</span>
                  {summary.status === 'failed' && (
                    <span className="summary-failed">生成失败：{summary.error_message}</span>
                  )}
                  {summary.status === 'ready' && (
                    <>
                      <span>{summary.chunk_count > 1 ? `${summary.chunk_count} 段汇总` : '一次成文'}</span>
                      <span>{durationLabel(summary.duration_seconds)}</span>
                      <span>{summary.prompt_tokens + summary.completion_tokens} tokens</span>
                    </>
                  )}
                  <time dateTime={summary.created_at}>
                    {timeFormatter.format(new Date(summary.created_at))}
                  </time>
                  {/* 整行可点，但右边还有 Word/PDF 按钮，容易让人以为只能导出：这里把「点进编辑」说明白 */}
                  <span className="summary-open-hint">
                    <PencilLine size={12} /> 点击查看编辑
                  </span>
                </span>
              </button>
              <div className="summary-actions">
                <button
                  className="text-button"
                  type="button"
                  onClick={() => setExportPreviewId(summary.id)}
                  title="先预览，再下载 Word / PDF"
                >
                  <FileDown size={15} /> 导出
                </button>
                <button
                  className="text-button danger"
                  type="button"
                  onClick={() => void remove(summary)}
                  disabled={busyId === summary.id}
                >
                  {busyId === summary.id ? (
                    <LoaderCircle className="spin" size={15} />
                  ) : (
                    <Trash2 size={15} />
                  )}
                  删除
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      {cursor && (
        <LoadMore
          label="加载更多"
          loading={loading}
          onLoad={() => void loadMore()}
        />
      )}
      {exportPreviewId && (
        <SummaryExportPreview
          key={exportPreviewId}
          summaryId={exportPreviewId}
          onClose={() => setExportPreviewId('')}
        />
      )}
    </section>
  )
}
