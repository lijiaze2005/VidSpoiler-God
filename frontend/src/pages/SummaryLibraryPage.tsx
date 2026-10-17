import { FileStack, FileText, Search, Trash2 } from 'lucide-react'
import { useDeferredValue, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { EmptyState } from '../components/EmptyState'
import { LoadingState } from '../components/LoadingState'
import { LoadMore } from '../components/LoadMore'
import { PlatformBadge } from '../components/PlatformBadge'
import { api } from '../lib/api'
import { useSummaryCatalog } from '../lib/summaryCatalog'
import type { SummaryDocument } from '../types'

// 「总结文档」= 所有总结稿，一篇一行。单个视频稿与合并稿放在同一张表里，
// 只用标签区分；重点显示每篇稿子自己的名字（可以在编辑页里改）。

function dateLabel(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date(value))
}

const PAGE_SIZE = 20

export function SummaryLibraryPage() {
  const { catalog } = useSummaryCatalog()
  const [query, setQuery] = useState('')
  const deferredQuery = useDeferredValue(query)
  const [items, setItems] = useState<SummaryDocument[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [removingId, setRemovingId] = useState('')

  useEffect(() => {
    let active = true
    api
      .summaries({ q: deferredQuery.trim() || undefined, limit: PAGE_SIZE })
      .then((page) => {
        if (!active) return
        setItems(page.items)
        setCursor(page.next_cursor)
        setError('')
      })
      .catch((reason: Error) => {
        if (active) setError(reason.message || '读取总结稿失败')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [deferredQuery])

  async function loadMore() {
    if (!cursor || loadingMore) return
    setLoadingMore(true)
    try {
      const page = await api.summaries({
        q: deferredQuery.trim() || undefined,
        limit: PAGE_SIZE,
        cursor,
      })
      setItems((current) => {
        const seen = new Set(current.map((item) => item.id))
        return [...current, ...page.items.filter((item) => !seen.has(item.id))]
      })
      setCursor(page.next_cursor)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '加载更多失败，请稍后再试')
    } finally {
      setLoadingMore(false)
    }
  }

  async function remove(summary: SummaryDocument) {
    if (!window.confirm(`删除总结稿《${summary.title}》？原始文案会保留。`)) return
    setRemovingId(summary.id)
    setError('')
    try {
      await api.deleteSummary(summary.id)
      setItems((current) => current.filter((item) => item.id !== summary.id))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '删除失败，请稍后再试')
    } finally {
      setRemovingId('')
    }
  }

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>总结文档</h1>
          <p>每篇总结稿占一行：单个视频稿和合并稿用标签区分；名字就是稿子自己的名字，点名称进编辑页即可修改。</p>
        </div>
      </header>

      <div className="toolbar">
        <label className="search-box">
          <Search size={17} />
          <span className="sr-only">搜索总结稿名称或正文</span>
          <input
            value={query}
            onChange={(event) => {
              setQuery(event.target.value)
              setLoading(true)
              setError('')
            }}
            placeholder="搜索总结稿名称或正文"
          />
        </label>
      </div>

      {error && <p className="form-message error" role="alert">{error}</p>}

      <section className="panel library-panel">
        {loading ? (
          <LoadingState label="正在读取总结稿…" rows={5} />
        ) : items.length === 0 ? (
          <EmptyState
            icon={FileText}
            title={query ? '没有找到匹配的总结稿' : '还没有总结稿'}
            description={
              query
                ? '换个关键词再试一次。'
                : '到工作台提交视频后，提取完成会自动生成一篇总结稿；单条和整批合并的稿子都会出现在这里。'
            }
            action={!query ? <Link className="primary-button inline" to="/">开始提取</Link> : undefined}
          />
        ) : (
          <>
            <div className="library-table summary-table" role="table" aria-label="总结稿列表">
              <div className="library-head" role="row">
                <span>名称</span>
                <span>类型</span>
                <span>来源</span>
                <span>最近更新</span>
                <span className="sr-only">操作</span>
              </div>
              {items.map((summary) => {
                const merged = summary.source_count > 1
                return (
                  <div className="library-row" key={summary.id} role="row">
                    <Link
                      className="title-cell summary-title-cell"
                      to={`/summaries/${summary.id}`}
                      title="打开总结稿编辑页"
                    >
                      <span className="cover-thumb">
                        {merged ? <FileStack size={15} /> : <FileText size={15} />}
                      </span>
                      <span className="summary-name-block">
                        <strong title={summary.title}>{summary.title}</strong>
                        <small>
                          {catalog?.labels.doc_type[summary.doc_type] ?? summary.doc_type}
                          {summary.agent_mode === 'smart' && ' · 智能 Agent'}
                        </small>
                      </span>
                    </Link>

                    <span>
                      <span className={`origin-badge ${merged ? 'merged' : 'single'}`}>
                        {merged ? `合并稿 · ${summary.source_count} 条` : '单个视频'}
                      </span>
                    </span>

                    <span className="summary-source-cell">
                      {merged ? (
                        <span title={summary.source_title ? `第一条：${summary.source_title}` : undefined}>
                          {summary.source_title
                            ? `《${summary.source_title}》等 ${summary.source_count} 条视频`
                            : `${summary.source_count} 条视频`}
                        </span>
                      ) : (
                        <>
                          <PlatformBadge platform={summary.platform} />
                          <span title={summary.source_title}>{summary.source_title || '原始文案'}</span>
                        </>
                      )}
                    </span>

                    <span className="date-cell">{dateLabel(summary.updated_at)}</span>

                    <span className="row-actions">
                      <Link className="text-button" to={`/summaries/${summary.id}`}>打开</Link>
                      {!merged && (
                        <Link
                          className="text-button"
                          to={`/documents/${summary.document_id}`}
                          state={{ from: '/summaries', label: '总结文档' }}
                          title="看提取出来的原始文案"
                        >
                          看文案
                        </Link>
                      )}
                      <button
                        className="icon-button danger"
                        type="button"
                        onClick={() => void remove(summary)}
                        disabled={removingId === summary.id}
                        aria-label={`删除总结稿《${summary.title}》`}
                        title="删除这篇总结稿（原始文案保留）"
                      >
                        <Trash2 size={15} />
                      </button>
                    </span>
                  </div>
                )
              })}
            </div>
            {cursor && (
              <LoadMore label="加载更多" loading={loadingMore} onLoad={() => void loadMore()} />
            )}
          </>
        )}
      </section>
    </div>
  )
}
