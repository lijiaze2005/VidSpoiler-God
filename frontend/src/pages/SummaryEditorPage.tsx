import Highlight from '@tiptap/extension-highlight'
import { TableKit } from '@tiptap/extension-table'
import TextAlign from '@tiptap/extension-text-align'
import { Color, FontSize, TextStyle } from '@tiptap/extension-text-style'
import { EditorContent, useEditor } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import {
  ArrowLeft,
  Bold,
  Code,
  FileDown,
  Highlighter,
  Italic,
  Link2,
  List,
  ListOrdered,
  LoaderCircle,
  Minus,
  Quote,
  Redo2,
  RefreshCw,
  Save,
  Strikethrough,
  Table2,
  Underline as UnderlineIcon,
  Undo2,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { SummaryOptionsPanel } from '../components/SummaryOptionsPanel'
import { ExportPreviewModal } from '../components/ExportPreviewModal'
import { api } from '../lib/api'
import { agentQualitySummary, summaryAgentLabel } from '../lib/agentDisplay'
import { copyText } from '../lib/clipboard'
import {
  defaultSummaryOptions,
  describeSummaryOptions,
  useSummaryCatalog,
} from '../lib/summaryCatalog'
import type {
  AgentMemoryItem,
  DocumentSummaryVersion,
  SummaryAgentMode,
  SummaryDetail,
  SummaryOptions,
} from '../types'

// 总结稿编辑页：TipTap 富文本，工具栏向 Word 靠拢（字体、字号、颜色、对齐、表格）。
// 正文以 HTML 为准保存，导出 Word / PDF 都走同一份内容。

const FONT_SIZES = ['12px', '14px', '16px', '18px', '20px', '24px', '28px']
const COLORS = ['#1F2329', '#E60000', '#FF7D00', '#00B42A', '#0B5FFF', '#7B61FF', '#86909C']

function ToolbarButton({
  label,
  active,
  disabled,
  onClick,
  children,
}: {
  label: string
  active?: boolean
  disabled?: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      className={active ? 'editor-tool active' : 'editor-tool'}
      title={label}
      aria-label={label}
      aria-pressed={active}
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </button>
  )
}

/** 版本下拉里的时间：同一天之内也能分出先后 */
const versionTimeFormatter = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
})

export function SummaryEditorPage() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const { catalog } = useSummaryCatalog()
  const [summary, setSummary] = useState<SummaryDetail | null>(null)
  const [title, setTitle] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  // 改名是独立的一次保存：和正文保存分开，避免「点了保存却没生效」
  const [savingTitle, setSavingTitle] = useState(false)
  const titleSavingRef = useRef(false)
  const [dirty, setDirty] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [regenOptions, setRegenOptions] = useState<SummaryOptions | null>(null)
  const [regenAgentMode, setRegenAgentMode] = useState<SummaryAgentMode>('standard')
  const [regenerating, setRegenerating] = useState(false)
  const [memories, setMemories] = useState<AgentMemoryItem[]>([])
  const [memoryBusy, setMemoryBusy] = useState('')
  // 同一条文案的全部成稿：多于一份时标题旁边给一个版本下拉
  const [versions, setVersions] = useState<DocumentSummaryVersion[]>([])
  // 导出前先看预览：用编辑器里的当前内容，未保存的改动也会带进去
  const [exportOpen, setExportOpen] = useState(false)

  /** 导出前先把改动落盘：预览和下载的必须是同一份内容 */
  async function openExportPreview() {
    if (!summary) return
    setError('')
    try {
      if (dirty) await save()
      setExportOpen(true)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存失败，请稍后重试')
    }
  }
  const loadedId = useRef('')

  const editor = useEditor({
    extensions: [
      StarterKit.configure({ link: { openOnClick: false, autolink: false } }),
      TextStyle,
      Color,
      FontSize,
      Highlight.configure({ multicolor: true }),
      TextAlign.configure({ types: ['heading', 'paragraph'] }),
      TableKit.configure({ table: { resizable: false } }),
    ],
    content: '',
    onUpdate: () => setDirty(true),
  })

  useEffect(() => {
    let cancelled = false
    api
      .summary(id)
      .then((value) => {
        if (cancelled) return
        setSummary(value)
        setTitle(value.title)
        setRegenOptions(value.options)
        setRegenAgentMode(value.agent_mode ?? 'standard')
        setLoading(false)
        api
          .memories({ document_id: value.document_id })
          .then((items) => {
            if (!cancelled) setMemories(items)
          })
          .catch(() => undefined)
        // 这条文案的其它稿子：拿不到也不影响正文
        api
          .documentSummaries(value.document_id)
          .then((items) => {
            if (!cancelled) setVersions(items)
          })
          .catch(() => undefined)
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setError(reason instanceof Error ? reason.message : '读取总结文档失败')
        setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [id])

  useEffect(() => {
    if (!editor || !summary || loadedId.current === summary.id) return
    editor.commands.setContent(summary.content_html || '<p></p>')
    // 载入的内容不算改动
    setDirty(false)
    loadedId.current = summary.id
  }, [editor, summary])

  const save = useCallback(async () => {
    if (!editor || !summary) return
    setSaving(true)
    setError('')
    try {
      const updated = await api.saveSummaryContent(summary.id, editor.getHTML())
      setSummary(updated)
      setDirty(false)
      setMessage('已保存')
      window.setTimeout(() => setMessage(''), 2000)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }, [editor, summary])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault()
        void save()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [save])

  /** 切到这条文案的其它稿子；有没保存的改动先问一句，别默默丢掉。 */
  function switchVersion(nextId: string) {
    if (!summary || nextId === summary.id) return
    if (dirty && !window.confirm('切换版本会丢掉还没保存的改动，继续？')) return
    navigate(`/summaries/${nextId}`)
  }

  const saveTitle = async () => {
    if (!summary || titleSavingRef.current) return
    const next = title.trim()
    if (!next) {
      setTitle(summary.title)
      setError('总结稿名称不能为空')
      return
    }
    if (next === summary.title) {
      setTitle(next)
      return
    }
    titleSavingRef.current = true
    setSavingTitle(true)
    setError('')
    try {
      const updated = await api.renameSummary(summary.id, next)
      setSummary(updated)
      setTitle(updated.title)
      setMessage('名称已更新')
      window.setTimeout(() => setMessage(''), 2000)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '改名称失败')
      // 失败就退回已保存的名字，输入框里不留一个「看起来改成了」的假象
      setTitle(summary.title)
    } finally {
      titleSavingRef.current = false
      setSavingTitle(false)
    }
  }

  /** 顶部「保存」同时管正文和名称：两处改动都落盘，按钮才不会看起来没反应。 */
  async function saveAll() {
    await saveTitle()
    if (dirty) await save()
  }

  const regenerate = async () => {
    if (!summary || !regenOptions) return
    setRegenerating(true)
    setError('')
    try {
      await api.regenerateSummary(summary.id, regenOptions, regenAgentMode)
      setMessage('已按新选项加入任务队列，完成后会在「总结文档」里多出一份新稿')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '重新生成失败')
    } finally {
      setRegenerating(false)
    }
  }

  /** 覆盖式合并前留的上一版：恢复它，当前正文被替换（这份旧稿随后从「可恢复」里移除）。 */
  async function restorePrevious() {
    if (!summary || !editor) return
    if (!window.confirm('恢复覆盖前的上一版？当前正文会被替换。')) return
    setSaving(true)
    setError('')
    try {
      const value = await api.restoreSummary(summary.id)
      setSummary(value)
      setTitle(value.title)
      editor.commands.setContent(value.content_html || '<p></p>')
      setDirty(false)
      setMessage('已恢复上一版')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '恢复失败，请稍后再试')
    } finally {
      setSaving(false)
    }
  }

  async function confirmMemoryItem(item: AgentMemoryItem) {
    setMemoryBusy(item.id)
    setError('')
    try {
      const updated = await api.confirmMemory(item.id)
      setMemories((current) =>
        current.map((row) => (row.id === updated.id ? updated : row)),
      )
      setMessage('已记住这条偏好，下次 Agent 任务会按需使用')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '确认记忆失败')
    } finally {
      setMemoryBusy('')
    }
  }

  async function deleteMemoryItem(item: AgentMemoryItem) {
    setMemoryBusy(item.id)
    setError('')
    try {
      await api.deleteMemory(item.id)
      setMemories((current) => current.filter((row) => row.id !== item.id))
      setMessage('已删除这条记忆')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '删除记忆失败')
    } finally {
      setMemoryBusy('')
    }
  }

  const plainText = useMemo(() => editor?.getText() ?? summary?.content_markdown ?? '', [editor, summary])

  if (loading) {
    return (
      <section className="page">
        <p className="batch-preflight pending">
          <LoaderCircle className="spin" size={15} /> 正在读取总结文档…
        </p>
      </section>
    )
  }

  if (!summary) {
    return (
      <section className="page">
        <p className="batch-preflight issues" role="alert">{error || '总结文档不存在'}</p>
        <button className="secondary-button" type="button" onClick={() => navigate('/summaries')}>
          <ArrowLeft size={16} /> 返回总结文档
        </button>
      </section>
    )
  }

  // 旧后端（或还没重启的本机服务）不会返回 sources：兜成空数组，页面照常打开
  const sources = summary.sources ?? []
  const titleDirty = title.trim() !== summary.title

  return (
    <section className="page summary-editor">
      <header className="page-head">
        <div className="summary-editor-title">
          <button className="text-button" type="button" onClick={() => navigate('/summaries')}>
            <ArrowLeft size={16} /> 总结文档
          </button>
          <input
            className="summary-title-input"
            value={title}
            maxLength={300}
            disabled={savingTitle}
            onChange={(event) => setTitle(event.target.value)}
            onBlur={() => void saveTitle()}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault()
                void saveTitle()
              }
              if (event.key === 'Escape') {
                setTitle(summary.title)
                event.currentTarget.blur()
              }
            }}
            aria-label="总结文档标题"
            title="按 Enter 保存名称；按 Esc 放弃修改"
          />
          {savingTitle && <span className="title-saving">正在保存名称…</span>}
          {/* 重新生成会在同一条文案下多留一份稿子：这里给出切换入口 */}
          {summary.source_count <= 1 && versions.length > 1 && (
            <label className="summary-version-switch">
              <span className="sr-only">切换总结稿版本</span>
              <select value={summary.id} onChange={(event) => switchVersion(event.target.value)}>
                {versions.map((item, index) => (
                  <option key={item.id} value={item.id}>
                    {index === 0 ? '最新稿' : '早先的稿'} · {versionTimeFormatter.format(new Date(item.created_at))}
                  </option>
                ))}
              </select>
            </label>
          )}
          <span className="page-sub">
            {sources.length > 1
              ? `由 ${sources.length} 条视频合并 · `
              : `来源：${summary.document_title} · `}
            {describeSummaryOptions(summary.options, catalog)}
          </span>
          <span className={`agent-inline-badge ${summary.agent_mode === 'smart' ? 'smart' : ''}`}>
            {summaryAgentLabel(summary.agent_mode)}
          </span>
        </div>
        <div className="summary-editor-actions">
          {(dirty || titleDirty) && <span className="dirty-hint">有未保存的改动</span>}
          <button
            className="secondary-button"
            type="button"
            onClick={() => void saveAll()}
            disabled={saving || savingTitle || (!dirty && !titleDirty)}
          >
            {saving ? <LoaderCircle className="spin" size={16} /> : <Save size={16} />} 保存
          </button>
          <button className="secondary-button" type="button" onClick={() => void openExportPreview()}>
            <FileDown size={16} /> 导出
          </button>
          {summary.has_previous_version && (
            <button
              className="secondary-button"
              type="button"
              disabled={saving}
              title="恢复覆盖式合并前自动保存的那一版"
              onClick={() => void restorePrevious()}
            >
              <RefreshCw size={16} /> 恢复上一版
            </button>
          )}
          <button
            className="secondary-button"
            type="button"
            onClick={async () => {
              const ok = await copyText(plainText)
              setMessage(ok ? '已复制全文' : '复制失败，请手动选择正文复制')
            }}
          >
            <Code size={16} /> 复制全文
          </button>
        </div>
      </header>

      {message && <p className="batch-preflight valid">{message}</p>}
      {error && (
        <p className="batch-preflight issues" role="alert">
          {error}
        </p>
      )}

      <div className="summary-editor-body">
        <div className="editor-shell">
          {editor && (
            <div className="editor-toolbar" role="toolbar" aria-label="格式工具栏">
              <ToolbarButton label="撤销" onClick={() => editor.chain().focus().undo().run()}>
                <Undo2 size={16} />
              </ToolbarButton>
              <ToolbarButton label="重做" onClick={() => editor.chain().focus().redo().run()}>
                <Redo2 size={16} />
              </ToolbarButton>
              <span className="editor-tool-divider" />
              {[1, 2, 3].map((level) => (
                <ToolbarButton
                  key={level}
                  label={`标题 ${level}`}
                  active={editor.isActive('heading', { level })}
                  onClick={() => editor.chain().focus().toggleHeading({ level: level as 1 | 2 | 3 }).run()}
                >
                  {`H${level}`}
                </ToolbarButton>
              ))}
              <ToolbarButton label="正文" onClick={() => editor.chain().focus().setParagraph().run()}>
                正文
              </ToolbarButton>
              <span className="editor-tool-divider" />
              <ToolbarButton label="加粗" active={editor.isActive('bold')} onClick={() => editor.chain().focus().toggleBold().run()}>
                <Bold size={16} />
              </ToolbarButton>
              <ToolbarButton label="斜体" active={editor.isActive('italic')} onClick={() => editor.chain().focus().toggleItalic().run()}>
                <Italic size={16} />
              </ToolbarButton>
              <ToolbarButton label="下划线" active={editor.isActive('underline')} onClick={() => editor.chain().focus().toggleUnderline().run()}>
                <UnderlineIcon size={16} />
              </ToolbarButton>
              <ToolbarButton label="删除线" active={editor.isActive('strike')} onClick={() => editor.chain().focus().toggleStrike().run()}>
                <Strikethrough size={16} />
              </ToolbarButton>
              <ToolbarButton
                label="高亮"
                active={editor.isActive('highlight')}
                onClick={() => editor.chain().focus().toggleHighlight({ color: '#FFF1B8' }).run()}
              >
                <Highlighter size={16} />
              </ToolbarButton>
              <span className="editor-tool-divider" />
              <select
                className="editor-select"
                aria-label="字号"
                value=""
                onChange={(event) => {
                  const size = event.target.value
                  if (size) editor.chain().focus().setFontSize(size).run()
                  else editor.chain().focus().unsetFontSize().run()
                }}
              >
                <option value="">字号</option>
                {FONT_SIZES.map((size) => (
                  <option key={size} value={size}>
                    {size.replace('px', '')}
                  </option>
                ))}
              </select>
              <div className="editor-colors" role="group" aria-label="文字颜色">
                {COLORS.map((color) => (
                  <button
                    key={color}
                    type="button"
                    className="editor-color"
                    style={{ background: color }}
                    title={`文字颜色 ${color}`}
                    aria-label={`文字颜色 ${color}`}
                    onClick={() => editor.chain().focus().setColor(color).run()}
                  />
                ))}
              </div>
              <span className="editor-tool-divider" />
              <ToolbarButton label="左对齐" active={editor.isActive({ textAlign: 'left' })} onClick={() => editor.chain().focus().setTextAlign('left').run()}>
                左
              </ToolbarButton>
              <ToolbarButton label="居中" active={editor.isActive({ textAlign: 'center' })} onClick={() => editor.chain().focus().setTextAlign('center').run()}>
                中
              </ToolbarButton>
              <ToolbarButton label="右对齐" active={editor.isActive({ textAlign: 'right' })} onClick={() => editor.chain().focus().setTextAlign('right').run()}>
                右
              </ToolbarButton>
              <span className="editor-tool-divider" />
              <ToolbarButton label="无序列表" active={editor.isActive('bulletList')} onClick={() => editor.chain().focus().toggleBulletList().run()}>
                <List size={16} />
              </ToolbarButton>
              <ToolbarButton label="有序列表" active={editor.isActive('orderedList')} onClick={() => editor.chain().focus().toggleOrderedList().run()}>
                <ListOrdered size={16} />
              </ToolbarButton>
              <ToolbarButton label="引用" active={editor.isActive('blockquote')} onClick={() => editor.chain().focus().toggleBlockquote().run()}>
                <Quote size={16} />
              </ToolbarButton>
              <ToolbarButton label="代码块" active={editor.isActive('codeBlock')} onClick={() => editor.chain().focus().toggleCodeBlock().run()}>
                <Code size={16} />
              </ToolbarButton>
              <ToolbarButton label="分割线" onClick={() => editor.chain().focus().setHorizontalRule().run()}>
                <Minus size={16} />
              </ToolbarButton>
              <ToolbarButton
                label="链接"
                active={editor.isActive('link')}
                onClick={() => {
                  const href = window.prompt('链接地址（留空则移除链接）', editor.getAttributes('link').href ?? '')
                  if (href === null) return
                  if (!href) {
                    editor.chain().focus().unsetLink().run()
                    return
                  }
                  editor.chain().focus().setLink({ href }).run()
                }}
              >
                <Link2 size={16} />
              </ToolbarButton>
              <span className="editor-tool-divider" />
              <ToolbarButton
                label="插入表格"
                onClick={() => editor.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()}
              >
                <Table2 size={16} />
              </ToolbarButton>
              <ToolbarButton label="增加列" disabled={!editor.isActive('table')} onClick={() => editor.chain().focus().addColumnAfter().run()}>
                加列
              </ToolbarButton>
              <ToolbarButton label="增加行" disabled={!editor.isActive('table')} onClick={() => editor.chain().focus().addRowAfter().run()}>
                加行
              </ToolbarButton>
              <ToolbarButton label="删除表格" disabled={!editor.isActive('table')} onClick={() => editor.chain().focus().deleteTable().run()}>
                删表
              </ToolbarButton>
              <span className="editor-tool-divider" />
              <ToolbarButton label="清除格式" onClick={() => editor.chain().focus().unsetAllMarks().clearNodes().run()}>
                清格式
              </ToolbarButton>
            </div>
          )}
          <EditorContent editor={editor} className="editor-content" />
        </div>

        <aside className="summary-inspector">
          {summary.agent_mode === 'smart' && (
            <section className="inspector-section agent-inspector">
              <h2>智能处理说明</h2>
              <p className="agent-quality-line">
                {agentQualitySummary(summary.quality_report)}
              </p>
              {summary.quality_report?.fallback_used && (
                <p className="agent-fallback-note">
                  这次没有顺利完成自动处理，已改用基础生成方式，总结仍会正常产出。
                </p>
              )}
              {(summary.agent_trace ?? []).length > 0 && (
                <details className="agent-trace" open>
                  <summary>这次智能处理做了什么（{(summary.agent_trace ?? []).length} 步）</summary>
                  <ol>
                    {(summary.agent_trace ?? []).map((step) => (
                      <li key={`${step.index}-${step.action}`}>
                        <span>{step.label}</span>
                        <p>{step.detail}</p>
                        {step.reason && <small>理由：{step.reason}</small>}
                      </li>
                    ))}
                  </ol>
                </details>
              )}
              {(summary.quality_report?.issues ?? []).length > 0 && (
                <div className="agent-quality-issues">
                  <strong>核对时发现的问题</strong>
                  <ul>
                    {(summary.quality_report?.issues ?? []).map((item) => (
                      <li key={item}>{item}</li>
                    ))}
                  </ul>
                </div>
              )}
              {(summary.quality_report?.memory_used ?? []).length > 0 && (
                <div className="agent-memory-used compact">
                  <strong>这次参考了你确认过的记忆</strong>
                  <div>
                    {(summary.quality_report?.memory_used ?? []).map((item) => (
                      <span className="agent-chip" key={item}>{item}</span>
                    ))}
                  </div>
                </div>
              )}
            </section>
          )}

          {memories.length > 0 && (
            <section className="inspector-section agent-memory-panel">
              <h2>Agent 记住的偏好</h2>
              <p className="inspector-hint">
                这些是 Agent 从任务里整理出的偏好或提醒。你确认后才会在后续任务中使用。
              </p>
              <ul className="agent-memory-list">
                {memories.slice(0, 8).map((item) => (
                  <li key={item.id} className={`agent-memory-item ${item.status}`}>
                    <span className="agent-memory-kind">
                      {item.kind === 'risk' ? '风险' : item.kind === 'preference' ? '偏好' : item.kind}
                    </span>
                    <p>{item.content}</p>
                    <div>
                      {item.status === 'candidate' ? (
                        <button
                          className="text-button"
                          type="button"
                          disabled={memoryBusy === item.id}
                          onClick={() => void confirmMemoryItem(item)}
                        >
                          确认记住
                        </button>
                      ) : (
                        <span className="agent-memory-active">已记住</span>
                      )}
                      <button
                        className="text-button danger"
                        type="button"
                        disabled={memoryBusy === item.id}
                        onClick={() => void deleteMemoryItem(item)}
                      >
                        删除
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section className="inspector-section">
            <h2>总结信息</h2>
            <div className="inspector-block">
              <span>生成信息</span>
              <strong>{summary.model ?? '未知模型'}</strong>
              <small>
                {summary.chunk_count > 1 ? `${summary.chunk_count} 段汇总` : '一次成文'} ·{' '}
                {Math.round(summary.duration_seconds)} 秒 ·{' '}
                {summary.prompt_tokens + summary.completion_tokens} tokens
              </small>
            </div>
            <div className="inspector-block">
              <span>来源</span>
              <strong>{summary.document_title}</strong>
              <small>
                {sources.length > 1 && `等 ${sources.length} 条视频 · `}
                <Link
                  to={`/documents/${summary.document_id}`}
                  state={{ from: `/summaries/${summary.id}`, label: '总结稿' }}
                >
                  查看原始文案
                </Link>
              </small>
            </div>
            {sources.length > 1 && (
              <details className="summary-sources">
                <summary>素材视频（{sources.length} 条）</summary>
                <ul>
                  {sources.map((source) => (
                    <li key={source.document_id}>
                      <Link
                        to={`/documents/${source.document_id}`}
                        state={{ from: `/summaries/${summary.id}`, label: '总结稿' }}
                      >
                        {source.title}
                      </Link>
                      <span>
                        {source.duration_seconds
                          ? `${Math.max(1, Math.round(source.duration_seconds / 60))} 分钟`
                          : '时长未知'}
                        {source.word_count ? ` · ${source.word_count} 字` : ''}
                      </span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </section>

          <section className="inspector-section">
            <h2>文档形式</h2>
            <div className="agent-mode-panel compact">
              <div className="agent-mode-options" role="radiogroup" aria-label="重新生成方式">
                <button
                  type="button"
                  role="radio"
                  aria-checked={regenAgentMode === 'standard'}
                  className={regenAgentMode === 'standard' ? 'agent-mode-option active' : 'agent-mode-option'}
                  onClick={() => setRegenAgentMode('standard')}
                  disabled={regenerating}
                >
                  <strong>标准生成</strong>
                  <small>按固定要求写作</small>
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={regenAgentMode === 'smart'}
                  className={regenAgentMode === 'smart' ? 'agent-mode-option active' : 'agent-mode-option'}
                  onClick={() => setRegenAgentMode('smart')}
                  disabled={regenerating}
                >
                  <strong>智能 Agent</strong>
                  <small>自动查找依据并核对</small>
                </button>
              </div>
            </div>
            <SummaryOptionsPanel
              value={regenOptions ?? defaultSummaryOptions(catalog)}
              onChange={setRegenOptions}
              catalog={catalog}
              defaultOpen={false}
              variant="editor"
            />
            <button
              className="secondary-button"
              type="button"
              onClick={() => void regenerate()}
              disabled={regenerating}
            >
              {regenerating ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />} 换这套选项重新生成
            </button>
          </section>
        </aside>
      </div>
      {exportOpen && editor && (
        <ExportPreviewModal
          title={title || summary.title}
          subtitle={`来源：${summary.document_title}`}
          previewUrl={api.summaryPreviewUrl(summary.id)}
          exports={[
            { label: '下载 Word', url: api.summaryExportUrl(summary.id, 'docx') },
            { label: '下载 PDF', url: api.summaryExportUrl(summary.id, 'pdf') },
          ]}
          onClose={() => setExportOpen(false)}
        />
      )}
    </section>
  )
}
