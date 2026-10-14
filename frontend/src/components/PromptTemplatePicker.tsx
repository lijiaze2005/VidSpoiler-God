import { Bookmark, BookmarkPlus, LoaderCircle, Pencil, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'

import { api } from '../lib/api'
import { appendBlock, defaultTemplateName, PROMPT_LIMIT, removeBlock, sortTemplates } from '../lib/promptTemplates'
import type { PromptTemplate } from '../types'

// 常用提示词：把「补充要求」里顺手写成的小抄存一份，下次勾一下就能填回来。
// 勾选状态是从输入框内容里读出来的，不是另存一份：你手动改过文字以后，
// 勾选框会跟着变，不会假装自己还选着。

interface Props {
  /** 输入框里的当前内容。 */
  value: string
  onChange: (next: string) => void
  disabled?: boolean
}

export function PromptTemplatePicker({ value, onChange, disabled }: Props) {
  const [templates, setTemplates] = useState<PromptTemplate[]>([])
  const [loaded, setLoaded] = useState(false)
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const [hint, setHint] = useState('')
  const [naming, setNaming] = useState(false)
  const [draftName, setDraftName] = useState('')
  const [renamingId, setRenamingId] = useState<string | null>(null)
  const [renameDraft, setRenameDraft] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let alive = true
    api
      .promptTemplates()
      .then((items) => {
        if (!alive) return
        setTemplates(sortTemplates(items))
        setLoaded(true)
      })
      .catch((reason: unknown) => {
        if (!alive) return
        setError(reason instanceof Error ? reason.message : '读取常用提示词失败')
        setLoaded(true)
      })
    return () => {
      alive = false
    }
  }, [])

  const picked = (template: PromptTemplate) => value.includes(template.content)
  const canSave = !disabled && !busy && value.trim().length > 0

  const tap = (template: PromptTemplate) => {
    if (picked(template)) {
      onChange(removeBlock(value, template.content))
      setHint(`已把「${template.name}」从输入框里拿掉`)
      return
    }
    const next = appendBlock(value, template.content)
    if (next.length > PROMPT_LIMIT) {
      setHint(
        `输入框最多 ${PROMPT_LIMIT} 字，这条「${template.name}」有 ${template.content.length} 字，放不下了`,
      )
      return
    }
    onChange(next)
    setHint('')
    // 记一次使用：下次它就会排到列表最前面；失败也不打断填写
    api
      .usePromptTemplate(template.id)
      .then((updated) =>
        setTemplates((items) => sortTemplates(items.map((item) => (item.id === updated.id ? updated : item)))),
      )
      .catch(() => undefined)
  }

  const savedHint = (saved: PromptTemplate, alreadyThere: boolean) =>
    alreadyThere ? `已更新「${saved.name}」的内容` : `已存为「${saved.name}」，下次勾一下就能填回来`

  const startNaming = () => {
    setDraftName(defaultTemplateName(value))
    setNaming(true)
    setHint('')
  }

  const confirmNaming = () => {
    if (busy) return
    const name = draftName.trim()
    if (!name) {
      setHint('给这条常用提示词起个名字吧')
      return
    }
    setBusy(true)
    api
      .savePromptTemplate({ name, content: value.trim() })
      .then((saved) => {
        const alreadyThere = templates.some((item) => item.id === saved.id)
        setTemplates((items) => {
          const exists = items.some((item) => item.id === saved.id)
          const next = exists ? items.map((item) => (item.id === saved.id ? saved : item)) : [...items, saved]
          return sortTemplates(next)
        })
        setNaming(false)
        setHint(savedHint(saved, alreadyThere))
      })
      .catch((reason: unknown) => setHint(reason instanceof Error ? reason.message : '保存失败'))
      .finally(() => setBusy(false))
  }

  const confirmRename = (template: PromptTemplate) => {
    if (busy) return
    const name = renameDraft.trim()
    if (!name || name === template.name) {
      setRenamingId(null)
      return
    }
    setBusy(true)
    api
      .updatePromptTemplate(template.id, { name })
      .then((saved) => {
        setTemplates((items) => sortTemplates(items.map((item) => (item.id === saved.id ? saved : item))))
        setRenamingId(null)
        setHint('')
      })
      .catch((reason: unknown) => setHint(reason instanceof Error ? reason.message : '改名失败'))
      .finally(() => setBusy(false))
  }

  const drop = (template: PromptTemplate) => {
    if (!window.confirm(`删除常用提示词「${template.name}」？已经填进输入框的内容不会动。`)) return
    api
      .deletePromptTemplate(template.id)
      .then(() => {
        setTemplates((items) => items.filter((item) => item.id !== template.id))
        setHint(`已删除「${template.name}」`)
      })
      .catch((reason: unknown) => setHint(reason instanceof Error ? reason.message : '删除失败'))
  }

  return (
    <div className="prompt-templates">
      <div className="prompt-templates-bar">
        <button
          type="button"
          className={open ? 'prompt-templates-toggle open' : 'prompt-templates-toggle'}
          aria-expanded={open}
          onClick={() => setOpen((current) => !current)}
        >
          <Bookmark size={14} />
          常用提示词
          {templates.length > 0 && <span className="count">{templates.length}</span>}
        </button>
        <button
          type="button"
          className="prompt-templates-save"
          onClick={startNaming}
          disabled={!canSave}
          title={value.trim() ? '把框里的要求存成常用' : '先在框里写点要求，再存成常用'}
        >
          <BookmarkPlus size={14} />
          存为常用
        </button>
      </div>

      {naming && (
        <div className="prompt-templates-naming">
          <input
            value={draftName}
            maxLength={30}
            autoFocus
            placeholder="给这条起个名字，例如：强调许可证"
            onChange={(event) => setDraftName(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') confirmNaming()
              if (event.key === 'Escape') setNaming(false)
            }}
          />
          <button type="button" className="prompt-template-confirm" onClick={confirmNaming} disabled={busy}>
            {busy ? <LoaderCircle className="spin" size={14} /> : null}
            保存
          </button>
          <button type="button" className="prompt-template-action" onClick={() => setNaming(false)}>
            取消
          </button>
        </div>
      )}

      {open && (
        <div className="prompt-template-list">
          {!loaded && (
            <p className="prompt-template-empty">
              <LoaderCircle className="spin" size={14} /> 正在读取…
            </p>
          )}
          {loaded && templates.length === 0 && (
            <p className="prompt-template-empty">
              还没有常用的提示词。在框里写好要求，点「存为常用」，下次勾一下就能填回来。
            </p>
          )}
          {templates.map((template) => {
            const isPicked = picked(template)
            return (
              <div
                key={template.id}
                className={isPicked ? 'prompt-template-row picked' : 'prompt-template-row'}
              >
                <input
                  id={`prompt-template-${template.id}`}
                  type="checkbox"
                  checked={isPicked}
                  disabled={disabled}
                  onChange={() => tap(template)}
                />
                {renamingId === template.id ? (
                  <input
                    className="prompt-template-rename-input"
                    value={renameDraft}
                    maxLength={30}
                    autoFocus
                    onChange={(event) => setRenameDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') confirmRename(template)
                      if (event.key === 'Escape') setRenamingId(null)
                    }}
                  />
                ) : (
                  <label className="prompt-template-body" htmlFor={`prompt-template-${template.id}`}>
                    <span className="prompt-template-name">{template.name}</span>
                    <span className="prompt-template-preview" title={template.content}>
                      {template.content}
                    </span>
                  </label>
                )}
                <span className="prompt-template-uses">
                  {template.use_count > 0 ? `用过 ${template.use_count} 次` : '还没用过'}
                </span>
                {renamingId === template.id ? (
                  <>
                    <button
                      type="button"
                      className="prompt-template-action"
                      onClick={() => confirmRename(template)}
                      disabled={busy}
                    >
                      确定
                    </button>
                    <button
                      type="button"
                      className="prompt-template-action"
                      onClick={() => setRenamingId(null)}
                    >
                      取消
                    </button>
                  </>
                ) : (
                  <>
                    <button
                      type="button"
                      className="prompt-template-action"
                      title="改名"
                      onClick={() => {
                        setRenamingId(template.id)
                        setRenameDraft(template.name)
                      }}
                    >
                      <Pencil size={13} />
                    </button>
                    <button
                      type="button"
                      className="prompt-template-action danger"
                      title="删除"
                      onClick={() => drop(template)}
                    >
                      <Trash2 size={13} />
                    </button>
                  </>
                )}
              </div>
            )
          })}
        </div>
      )}

      {hint && <p className="prompt-template-hint">{hint}</p>}
      {error && (
        <p className="prompt-template-hint error" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}
