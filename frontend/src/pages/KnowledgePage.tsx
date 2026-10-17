import {
  FileStack,
  FileText,
  Link2,
  LoaderCircle,
  MessageCircleQuestion,
  Search,
  ShieldAlert,
  Sparkles,
} from 'lucide-react'
import { useDeferredValue, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { api } from '../lib/api'
import { evidenceKindLabel, evidenceLink } from '../lib/agentDisplay'
import { tokenEstimateLine, tokenUsageLine } from '../lib/tokenUsage'
import type {
  KnowledgeAgentMode,
  KnowledgeAnswer,
  KnowledgePreflight,
  KnowledgeStep,
  KnowledgeTask,
  SummaryDocument,
} from '../types'

const MAX_SUMMARIES = 100

function linkLines(value: string) {
  return value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
}

/** 把 agent 轨迹压成一行：只留动作和检索词，不展示整段理由。 */
function compactTrace(steps: KnowledgeStep[]) {
  const parts: string[] = []
  for (const step of steps) {
    if (step.label === '完成' || step.label === '核对' || step.label === '核对修正') {
      continue
    }
    if (step.label === '检索') {
      const query = step.detail.match(/「([^」]+)」/)
      parts.push(query ? `检索「${query[1]}」` : '检索')
    } else if (step.label === '兜底检索' || step.label === '兜底成稿') {
      parts.push('改用基础方式')
    } else if (step.label === '重新规划') {
      parts.push('重新判断')
    } else if (step.label === 'Agent 中断') {
      parts.push('处理中断')
    } else {
      parts.push(step.label)
    }
  }
  return parts.join(' → ')
}

export function KnowledgePage() {
  const [question, setQuestion] = useState('')
  const [agentMode, setAgentMode] = useState<KnowledgeAgentMode>('deep')
  const [summaries, setSummaries] = useState<SummaryDocument[]>([])
  const [summaryQuery, setSummaryQuery] = useState('')
  const deferredQuery = useDeferredValue(summaryQuery)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [links, setLinks] = useState('')
  const [asking, setAsking] = useState(false)
  const [result, setResult] = useState<KnowledgeAnswer | null>(null)
  const [preflight, setPreflight] = useState<KnowledgePreflight | null>(null)
  const [preflighting, setPreflighting] = useState(false)
  const [task, setTask] = useState<KnowledgeTask | null>(null)
  const [taskId, setTaskId] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [loadingSources, setLoadingSources] = useState(true)

  useEffect(() => {
    let active = true
    api
      .summaries({ limit: MAX_SUMMARIES })
      .then((page) => {
        if (active) setSummaries(page.items)
      })
      .catch((reason: Error) => {
        if (active) setError(reason.message || '读取总结稿失败')
      })
      .finally(() => {
        if (active) setLoadingSources(false)
      })
    return () => {
      active = false
    }
  }, [])

  const keyword = deferredQuery.trim().toLowerCase()
  const visibleSummaries = keyword
    ? summaries.filter(
        (item) =>
          item.title.toLowerCase().includes(keyword) ||
          item.source_title.toLowerCase().includes(keyword),
      )
    : summaries
  const linkCount = linkLines(links).length
  const hasMaterial = selected.size > 0 || linkCount > 0
  const canAsk =
    question.trim().length > 0 && hasMaterial && !asking

  // 提问前粗估 token：防抖后问一次本机服务端，不调用模型。
  useEffect(() => {
    if (!question.trim() || !hasMaterial) {
      return
    }
    if (asking) return
    let active = true
    const timer = window.setTimeout(() => {
      setPreflighting(true)
      void api
        .knowledgePreflight({
          question: question.trim(),
          summary_ids: [...selected],
          links: linkLines(links),
          agent_mode: agentMode,
        })
        .then((value) => {
          if (active) setPreflight(value)
        })
        .catch(() => {
          if (active) setPreflight(null)
        })
        .finally(() => {
          if (active) setPreflighting(false)
        })
    }, 500)
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [agentMode, asking, hasMaterial, links, question, selected])

  // 后台提问任务：轮询到 done/failed 为止，页面只读任务行，不接流。
  useEffect(() => {
    if (!taskId) return
    let active = true
    const poll = async () => {
      try {
        const next = await api.knowledgeTask(taskId)
        if (!active) return
        setTask(next)
        if (next.status === 'done') {
          if (next.result) setResult(next.result)
          else setError('回答完成，但没有拿到结果')
          setAsking(false)
          setTaskId(null)
        } else if (next.status === 'failed') {
          setError(next.error_message || next.message || '提问失败，请稍后再试')
          setAsking(false)
          setTaskId(null)
        }
      } catch (reason) {
        if (!active) return
        setError(reason instanceof Error ? reason.message : '读取提问进度失败')
        setAsking(false)
        setTaskId(null)
      }
    }
    const timer = window.setInterval(() => void poll(), 1000)
    void poll()
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [taskId])

  function toggleSummary(id: string) {
    setSelected((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  async function ask() {
    if (!canAsk) return
    setAsking(true)
    setError('')
    setResult(null)
    setTask(null)
    try {
      const created = await api.createKnowledgeTask({
        question: question.trim(),
        summary_ids: [...selected],
        links: linkLines(links),
        agent_mode: agentMode,
      })
      setTask(created)
      setTaskId(created.id)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '提问失败，请稍后再试')
      setAsking(false)
    }
  }

  const activePreflight = hasMaterial && question.trim() ? preflight : null
  const showPreflighting = preflighting && Boolean(question.trim()) && hasMaterial
  const estimateText = activePreflight
    ? tokenEstimateLine(
        activePreflight.estimated_low_tokens,
        activePreflight.estimated_high_tokens,
      )
    : ''
  const liveUsage = task
    ? tokenUsageLine(task.prompt_tokens ?? 0, task.completion_tokens ?? 0)
    : ''
  const liveTrace = task && task.steps.length > 0 ? compactTrace(task.steps) : ''

  return (
    <div className="page knowledge-page">
      <header className="page-header">
        <div>
          <h1>知识询问</h1>
          <p>
            用自然语言提问，只在你选定的总结稿和视频文案里找答案。素材是唯一依据；
            与通用知识冲突时会在答案里标注，并以素材为准。
          </p>
        </div>
      </header>

      <div className="knowledge-grid">
        <main className="knowledge-main">
          <section className="panel knowledge-ask">
            <div className="agent-mode-panel knowledge-agent-mode">
              <div className="agent-mode-head">
                <div>
                  <strong>问答方式</strong>
                  <small>同一个问题，可以选择更快回答或查得更深。</small>
                </div>
              </div>
              <div className="agent-mode-options" role="radiogroup" aria-label="知识问答方式">
                <button
                  type="button"
                  role="radio"
                  aria-checked={agentMode === 'quick'}
                  className={agentMode === 'quick' ? 'agent-mode-option active' : 'agent-mode-option'}
                  onClick={() => setAgentMode('quick')}
                  disabled={asking}
                >
                  <strong>快速问答</strong>
                  <small>只查文字内容，回答更快。</small>
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={agentMode === 'deep'}
                  className={agentMode === 'deep' ? 'agent-mode-option active' : 'agent-mode-option'}
                  onClick={() => setAgentMode('deep')}
                  disabled={asking}
                >
                  <span className="agent-mode-option-title">深研 Agent</span>
                  <small>查视频原话和画面文字，对比多个来源，并参考你确认过的记忆；依据不够时会直接说明。</small>
                </button>
              </div>
              {agentMode === 'deep' && (
                <p className="agent-mode-note">
                  你只需要提问，不需要手动选择检索范围。
                </p>
              )}
            </div>
            <label className="knowledge-question-label" htmlFor="knowledge-question">
              你的问题
            </label>
            <textarea
              id="knowledge-question"
              rows={4}
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              onKeyDown={(event) => {
                if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
                  event.preventDefault()
                  void ask()
                }
              }}
              placeholder="例如：这几期视频对「AI 产品经理需要什么能力」分别怎么说？有没有互相矛盾的地方？"
            />
            <div className="knowledge-ask-foot">
              <span>
                已选 {selected.size} 篇总结稿
                {linkCount > 0 && ` · ${linkCount} 条链接`}
              </span>
              <button
                className="primary-button"
                type="button"
                disabled={!canAsk}
                onClick={() => void ask()}
              >
                {asking ? (
                  <LoaderCircle className="spin" size={16} />
                ) : (
                  <Sparkles size={16} />
                )}
                {asking ? '正在查找与核对…' : '开始提问'}
              </button>
            </div>
            {showPreflighting ? (
              <p className="knowledge-estimate">正在估算 token…</p>
            ) : estimateText ? (
              <p className="knowledge-estimate">
                {estimateText}
                {activePreflight?.note && <span>{activePreflight.note}</span>}
              </p>
            ) : null}
            <p className="knowledge-shortcut">Ctrl / Cmd + Enter 也可以提交</p>
          </section>

          {error && (
            <p className="form-message error" role="alert">
              {error}
            </p>
          )}

          {asking && (
            <section className="panel knowledge-thinking" role="status">
              <LoaderCircle className="spin" size={18} />
              <div>
                <strong>{task?.message || '正在查找回答依据'}</strong>
                <p>
                  {liveTrace ||
                    '它会根据问题继续查视频、读原文或核对，直到能回答或确认依据不足。'}
                </p>
                {task && (
                  <div className="knowledge-live-progress">
                    <div
                      className="progress-track"
                      role="progressbar"
                      aria-label="提问进度"
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={task.progress}
                    >
                      <span style={{ width: `${task.progress}%` }} />
                    </div>
                    <span>{task.progress}%</span>
                  </div>
                )}
                {liveUsage && <p className="knowledge-live-usage">{liveUsage}</p>}
              </div>
            </section>
          )}

          {result && (
            <section className="panel knowledge-answer-panel">
              <p className="knowledge-trace" aria-label="回答处理过程">
                <span className="knowledge-trace-label">处理过程</span>
                {compactTrace(result.steps)}
                <span className={`agent-inline-badge ${result.agent_mode === 'deep' ? 'smart' : ''}`}>
                  {result.agent_mode === 'deep' ? '深研' : '快速'}
                </span>
              </p>

              <article
                className="knowledge-answer"
                dangerouslySetInnerHTML={{ __html: result.answer_html }}
              />

              {(result.fallback_notes ?? []).length > 0 && (
                <div className="agent-fallback" role="note">
                  <ShieldAlert size={16} />
                  <div>
                    <strong>Agent 走过降级路径</strong>
                    <ul>
                      {(result.fallback_notes ?? []).map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              )}

              {(result.memory_used ?? []).length > 0 && (
                <div className="agent-memory-used">
                  <strong>本次使用的记忆</strong>
                  <div>
                    {(result.memory_used ?? []).map((item) => (
                      <span className="agent-chip" key={item}>{item}</span>
                    ))}
                  </div>
                </div>
              )}

              {(result.evidence ?? []).length > 0 && (
                <div className="agent-evidence-map">
                  <div className="agent-evidence-head">
                    <h2>证据地图</h2>
                    <small>
                      {result.evidence.length} 条片段 · Agent 实际读过或检索到的依据
                    </small>
                  </div>
                  <div className="agent-evidence-grid">
                    {(result.evidence ?? []).slice(0, 12).map((item) => (
                      <Link
                        className="agent-evidence-card"
                        key={item.id}
                        to={evidenceLink(item)}
                        state={{ from: '/knowledge', label: '知识询问' }}
                      >
                        <span className="agent-evidence-meta">
                          <span className={`origin-badge ${item.kind === 'frame_ocr' ? 'merged' : 'single'}`}>
                            {evidenceKindLabel(item.kind)}
                          </span>
                          {item.timecode && <span>{item.timecode}</span>}
                          <span>{Math.round((item.confidence ?? 0) * 100)}%</span>
                        </span>
                        <strong>{item.title}</strong>
                        <p>{item.text.slice(0, 220)}</p>
                      </Link>
                    ))}
                  </div>
                </div>
              )}

              {result.conflicts.length > 0 && (
                <div className="knowledge-conflicts" role="note">
                  <div className="knowledge-conflict-head">
                    <ShieldAlert size={16} />
                    <strong>与来源不一致（以素材为准）</strong>
                  </div>
                  <ul>
                    {result.conflicts.map((item) => (
                      <li key={item}>{item}</li>
                    ))}
                  </ul>
                </div>
              )}

              {result.review_note && (
                <p className="knowledge-review-note">核对说明：{result.review_note}</p>
              )}

              <div className="knowledge-references">
                <div className="knowledge-references-head">
                  <h2>依据</h2>
                  <small>
                    {result.sources.length} 条素材 · 引用 {result.citations.length} 处 ·{' '}
                    {Math.round(result.duration_seconds)} 秒 ·{' '}
                    {result.prompt_tokens + result.completion_tokens} tokens ·{' '}
                    {result.rounds > 1 ? `${result.rounds} 轮检索` : '单轮检索'}
                  </small>
                </div>
                <ul>
                  {result.sources.map((source) => (
                    <li key={source.id}>
                      <span className="knowledge-source-id">[{source.id}]</span>
                      <Link
                        to={
                          source.kind === 'summary'
                            ? `/summaries/${source.ref}`
                            : `/documents/${source.ref}`
                        }
                        state={{ from: '/knowledge', label: '知识询问' }}
                      >
                        {source.title}
                      </Link>
                      <span className={`origin-badge ${source.kind === 'summary' ? 'merged' : 'single'}`}>
                        {source.kind === 'summary' ? '总结稿' : '视频文案'}
                      </span>
                    </li>
                  ))}
                </ul>
                {result.citations.length > 0 && (
                  <p className="knowledge-citation-line">
                    引用：
                    {result.citations.map((item) => (
                      <span key={`${item.source_id}-${item.timecode ?? ''}`}>
                        [{item.source_id}
                        {item.timecode ? ` · ${item.timecode}` : ''}]
                      </span>
                    ))}
                  </p>
                )}
              </div>
            </section>
          )}

          {!result && !asking && !error && (
            <section className="panel knowledge-empty">
              <MessageCircleQuestion size={22} />
              <div>
                <strong>先选素材，再提问</strong>
                <p>
                  右侧可以多选总结稿，也可以粘贴已经提取过文案的视频链接。提问后 Agent
                  会自己决定搜什么、读哪一段，证据不够时继续找，够了才作答。
                </p>
              </div>
            </section>
          )}
        </main>

        <aside className="knowledge-side">
          <section className="panel knowledge-source-panel">
            <div className="knowledge-source-head">
              <h2>提问范围</h2>
              <span>{selected.size} 已选</span>
            </div>
            <p className="knowledge-hint">
              至少选一篇总结稿，或填一条已经提取过文案的视频链接；多选会放在一起对照。
            </p>

            <label className="search-box">
              <Search size={16} />
              <span className="sr-only">搜索总结稿</span>
              <input
                value={summaryQuery}
                onChange={(event) => setSummaryQuery(event.target.value)}
                placeholder="搜索总结稿名称或来源"
              />
            </label>

            <div className="knowledge-source-tools">
              <button
                className="text-button"
                type="button"
                onClick={() =>
                  setSelected(new Set(visibleSummaries.map((item) => item.id)))
                }
                disabled={visibleSummaries.length === 0}
              >
                全选当前列表
              </button>
              <button
                className="text-button"
                type="button"
                onClick={() => setSelected(new Set())}
                disabled={selected.size === 0}
              >
                清空
              </button>
            </div>

            <div className="knowledge-source-list">
              {loadingSources ? (
                <p className="knowledge-list-note">
                  <LoaderCircle className="spin" size={14} /> 正在读取总结稿…
                </p>
              ) : visibleSummaries.length === 0 ? (
                <p className="knowledge-list-note">
                  {summaryQuery.trim() ? '没有匹配的总结稿。' : '还没有总结稿，可以在下方填视频链接。'}
                </p>
              ) : (
                visibleSummaries.map((item) => {
                  const checked = selected.has(item.id)
                  const merged = item.source_count > 1
                  return (
                    <label
                      className={`knowledge-source-item${checked ? ' active' : ''}`}
                      key={item.id}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleSummary(item.id)}
                      />
                      <span className="knowledge-source-main">
                        <strong title={item.title}>{item.title}</strong>
                        <small>
                          {merged ? `合并稿 · ${item.source_count} 条` : '单个视频'}
                          {item.source_title ? ` · ${item.source_title}` : ''}
                        </small>
                      </span>
                      {merged ? <FileStack size={14} /> : <FileText size={14} />}
                    </label>
                  )
                })
              )}
            </div>

            <div className="knowledge-link-field">
              <label htmlFor="knowledge-links">
                <Link2 size={14} /> 视频链接
              </label>
              <textarea
                id="knowledge-links"
                rows={4}
                value={links}
                onChange={(event) => setLinks(event.target.value)}
                placeholder={'每行一条，例如：\nhttps://www.bilibili.com/video/BV...'}
              />
              <small>链接需要先在工作台提取过文案；没提取的会提示你先去提取。</small>
            </div>
          </section>
        </aside>
      </div>
    </div>
  )
}
