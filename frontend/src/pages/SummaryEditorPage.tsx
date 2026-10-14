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
import { useNavigate, useParams } from 'react-router-dom'

import { SummaryOptionsPanel } from '../components/SummaryOptionsPanel'
import { ExportPreviewModal } from '../components/ExportPreviewModal'
import { api } from '../lib/api'
import { copyText } from '../lib/clipboard'
import {
  defaultSummaryOptions,
  describeSummaryOptions,
  useSummaryCatalog,
} from '../lib/summaryCatalog'
import type { DocumentSummaryVersion, SummaryDetail, SummaryOptions } from '../types'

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
  const [dirty, setDirty] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [regenOptions, setRegenOptions] = useState<SummaryOptions | null>(null)
  const [regenerating, setRegenerating] = useState(false)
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
        setLoading(false)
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
    if (!summary || title.trim() === summary.title) return
    try {
      const updated = await api.renameSummary(summary.id, title.trim())
      setSummary(updated)
      setMessage('标题已更新')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '改标题失败')
    }
  }

  const regenerate = async () => {
    if (!summary || !regenOptions) return
    setRegenerating(true)
    setError('')
    try {
      await api.regenerateSummary(summary.id, regenOptions)
      setMessage('已按新选项加入任务队列，完成后会在「总结文档」里多出一份新稿')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '重新生成失败')
    } finally {
      setRegenerating(false)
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
            onChange={(event) => setTitle(event.target.value)}
            onBlur={() => void saveTitle()}
            aria-label="总结文档标题"
          />
          {/* 重新生成会在同一条文案下多留一份稿子：这里给出切换入口 */}
          {versions.length > 1 && (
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
            来源：{summary.document_title} · {describeSummaryOptions(summary.options, catalog)}
          </span>
        </div>
        <div className="summary-editor-actions">
          {dirty && <span className="dirty-hint">有未保存的改动</span>}
          <button className="secondary-button" type="button" onClick={() => void save()} disabled={saving || !dirty}>
            {saving ? <LoaderCircle className="spin" size={16} /> : <Save size={16} />} 保存
          </button>
          <button className="secondary-button" type="button" onClick={() => void openExportPreview()}>
            <FileDown size={16} /> 导出
          </button>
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
              <a href={`#/documents/${summary.document_id}`}>查看原始文案</a>
            </small>
          </div>
          <SummaryOptionsPanel
            value={regenOptions ?? defaultSummaryOptions(catalog)}
            onChange={setRegenOptions}
            catalog={catalog}
            defaultOpen={false}
          />
          <button className="secondary-button" type="button" onClick={() => void regenerate()} disabled={regenerating}>
            {regenerating ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />} 换这套选项重新生成
          </button>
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
