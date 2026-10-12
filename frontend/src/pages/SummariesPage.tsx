import { FileDown, FileText, LoaderCircle, Printer, Search, Trash2 } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { EmptyState } from '../components/EmptyState'
import { LoadMore } from '../components/LoadMore'
import { useSummaryCatalog } from '../components/SummaryOptionsPanel'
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
  const [loading, setLoading] = useState(false)
  const [query, setQuery] = useState('')
  const [docType, setDocType] = useState('')
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState('')

  const load = useCallback(
    async (reset: boolean) => {
      setLoading(true)
      setError('')
      try {
        const page = await api.summaries({
          q: query || undefined,
          doc_type: docType || undefined,
          limit: 20,
          cursor: reset ? null : cursor,
        })
        setItems((current) => (reset ? page.items : [...current, ...page.items]))
        setCursor(page.next_cursor)
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : '读取总结文档失败')
      } finally {
        setLoading(false)
      }
    },
    [cursor, docType, query],
  )

  useEffect(() => {
    // 搜索词或筛选项变化时重新从第一页取
    void load(true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, docType])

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
                </span>
              </button>
              <div className="summary-actions">
                <a
                  className="text-button"
                  href={api.summaryExportUrl(summary.id, 'docx')}
                  title="导出 Word"
                >
                  <FileDown size={15} /> Word
                </a>
                <a
                  className="text-button"
                  href={api.summaryExportUrl(summary.id, 'pdf')}
                  title="导出 PDF"
                >
                  <Printer size={15} /> PDF
                </a>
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

      {cursor && <LoadMore label="加载更多" loading={loading} onLoad={() => void load(false)} />}
    </section>
  )
}
