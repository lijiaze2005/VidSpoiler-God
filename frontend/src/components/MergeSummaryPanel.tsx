import { Check, FileStack, Layers, LoaderCircle, Search, X } from 'lucide-react'
import { useEffect, useDeferredValue, useState } from 'react'

import { api } from '../lib/api'
import type { MergeChoice } from '../lib/mergeSummary'
import { useModalDismiss } from '../lib/useModalDismiss'
import type { SummaryDocument } from '../types'

const dateFormatter = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric',
  day: 'numeric',
})

interface Props {
  /** 批量模式才有「分别 / 合并」二选一；单条模式只在用户主动并入时出现。 */
  batchMode: boolean
  value: MergeChoice
  onChange: (next: MergeChoice) => void
  disabled?: boolean
}

export function MergeSummaryPanel({ batchMode, value, onChange, disabled }: Props) {
  const [pickerOpen, setPickerOpen] = useState(false)
  useModalDismiss(pickerOpen, () => setPickerOpen(false))

  const merged = batchMode ? value.mode === 'merge' : value.target !== null

  return (
    <>
      <div className="merge-panel">
        <div className="option-group-head">
          <span>总结方式</span>
          <small>
            {batchMode
              ? '（多条视频可以各出一份，也可以合成一篇）'
              : '（可以把这条视频并进之前的总结）'}
          </small>
        </div>

        {batchMode ? (
          <div className="merge-mode-switch" role="radiogroup" aria-label="总结方式">
            <button
              type="button"
              role="radio"
              aria-checked={value.mode === 'separate'}
              className={value.mode === 'separate' ? 'merge-mode-option active' : 'merge-mode-option'}
              disabled={disabled}
              onClick={() => onChange({ ...value, mode: 'separate', target: null })}
            >
              <span className="merge-mode-icon"><Layers size={17} /></span>
              <strong>分别总结</strong>
              <small>每条视频各生成一份总结稿</small>
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={value.mode === 'merge'}
              className={value.mode === 'merge' ? 'merge-mode-option active' : 'merge-mode-option'}
              disabled={disabled}
              onClick={() => onChange({ ...value, mode: 'merge' })}
            >
              <span className="merge-mode-icon"><FileStack size={17} /></span>
              <strong>合并成一篇</strong>
              <small>整批素材写成一份完整长文</small>
            </button>
          </div>
        ) : null}

        {merged && (
          <div className="merge-detail">
            <label className="merge-title-field">
              <span>总结稿名称</span>
              <input
                type="text"
                maxLength={300}
                value={value.title}
                disabled={disabled}
                placeholder={
                  value.target
                    ? value.output === 'overwrite'
                      ? `留空则保留《${value.target.title}》的名称`
                      : '留空则用原稿名 +「合并」'
                    : '留空则按第一条视频自动命名'
                }
                onChange={(event) => onChange({ ...value, title: event.target.value })}
              />
            </label>

            {value.target ? (
              <div className="merge-target">
                <div className="merge-target-main">
                  <strong title={value.target.title}>{value.target.title}</strong>
                  <span>
                    {value.target.source_count > 1
                      ? `已合并 ${value.target.source_count} 条视频`
                      : '单篇总结'}
                    {' · '}
                    {dateFormatter.format(new Date(value.target.updated_at))}
                  </span>
                </div>
                <button
                  className="text-button"
                  type="button"
                  disabled={disabled}
                  onClick={() => setPickerOpen(true)}
                >
                  换一份
                </button>
                <button
                  className="icon-button"
                  type="button"
                  aria-label="不并入已有总结"
                  title="不并入已有总结"
                  disabled={disabled}
                  onClick={() =>
                    onChange({ ...value, target: null, output: 'new', mode: batchMode ? 'merge' : 'separate' })
                  }
                >
                  <X size={15} />
                </button>
              </div>
            ) : (
              <button
                className="merge-pick-button"
                type="button"
                disabled={disabled}
                onClick={() => setPickerOpen(true)}
              >
                <FileStack size={15} />
                加入之前的总结，继续合并
              </button>
            )}

            {value.target && (
              <div className="merge-output" role="radiogroup" aria-label="输出方式">
                <label className={value.output === 'new' ? 'merge-output-option active' : 'merge-output-option'}>
                  <input
                    type="radio"
                    name="merge-output"
                    checked={value.output === 'new'}
                    disabled={disabled}
                    onChange={() => onChange({ ...value, output: 'new' })}
                  />
                  <span className="merge-radio" aria-hidden="true">
                    {value.output === 'new' && <Check size={11} strokeWidth={3.4} />}
                  </span>
                  <span>
                    <strong>生成新的总结稿</strong>
                    <small>原稿保持不动，多出一份合并后的稿子</small>
                  </span>
                </label>
                <label className={value.output === 'overwrite' ? 'merge-output-option active' : 'merge-output-option'}>
                  <input
                    type="radio"
                    name="merge-output"
                    checked={value.output === 'overwrite'}
                    disabled={disabled}
                    onChange={() => onChange({ ...value, output: 'overwrite' })}
                  />
                  <span className="merge-radio" aria-hidden="true">
                    {value.output === 'overwrite' && <Check size={11} strokeWidth={3.4} />}
                  </span>
                  <span>
                    <strong>覆盖之前的总结</strong>
                    <small>用合并后的内容替换原稿；覆盖前会自动留一版可恢复</small>
                  </span>
                </label>
              </div>
            )}

            {value.target && value.output === 'overwrite' && (
              <p className="merge-warning">
                覆盖会改写《{value.target.title}》的正文。你手工改过的内容会先存成上一版，生成后可以在编辑页点「恢复上一版」找回。
              </p>
            )}
          </div>
        )}

        {!batchMode && !merged && (
          <button
            className="merge-pick-button subtle"
            type="button"
            disabled={disabled}
            onClick={() => {
              onChange({ ...value, mode: 'merge' })
              setPickerOpen(true)
            }}
          >
            <FileStack size={15} />
            并进之前的总结（可选）
          </button>
        )}
      </div>

      {pickerOpen && (
        <SummaryPickerModal
          selectedId={value.target?.id ?? ''}
          onClose={() => setPickerOpen(false)}
          onPick={(item) => {
            onChange({ ...value, target: item, mode: 'merge' })
            setPickerOpen(false)
          }}
        />
      )}
    </>
  )
}

function SummaryPickerModal({
  selectedId,
  onClose,
  onPick,
}: {
  selectedId: string
  onClose: () => void
  onPick: (item: SummaryDocument) => void
}) {
  const [query, setQuery] = useState('')
  const deferredQuery = useDeferredValue(query)
  const [items, setItems] = useState<SummaryDocument[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    const timer = window.setTimeout(() => {
      setLoading(true)
      api
        .summaries({ q: deferredQuery.trim() || undefined, limit: 20 })
        .then((page) => {
          if (!active) return
          setItems(page.items.filter((item) => item.status === 'ready'))
          setError('')
        })
        .catch((reason: Error) => active && setError(reason.message))
        .finally(() => active && setLoading(false))
    }, 250)
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [deferredQuery])

  return (
    <div className="modal-overlay" onClick={onClose} role="presentation">
      <section
        className="modal-dialog summary-picker"
        role="dialog"
        aria-modal="true"
        aria-label="选择要并入的总结稿"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="modal-head">
          <div className="modal-title">
            <FileStack size={18} />
            <strong>加入之前的总结</strong>
          </div>
          <button className="icon-button" type="button" onClick={onClose} aria-label="关闭">
            <X size={17} />
          </button>
        </header>
        <div className="modal-body">
          <label className="search-box">
            <Search size={17} />
            <span className="sr-only">搜索总结稿</span>
            <input
              autoFocus
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜索总结稿标题"
            />
          </label>
          {error && <p className="form-message error" role="alert">{error}</p>}
          {loading ? (
            <p className="batch-preflight pending"><LoaderCircle className="spin" size={15} /> 正在读取…</p>
          ) : items.length === 0 ? (
            <p className="summary-picker-empty">
              {query.trim() ? '没有匹配的总结稿，换个关键词试试。' : '还没有可并入的总结稿。'}
            </p>
          ) : (
            <ul className="summary-picker-list">
              {items.map((item) => (
                <li key={item.id}>
                  <button
                    className={item.id === selectedId ? 'summary-picker-item active' : 'summary-picker-item'}
                    type="button"
                    onClick={() => onPick(item)}
                  >
                    <strong title={item.title}>{item.title}</strong>
                    <span>
                      {item.source_count > 1 ? `${item.source_count} 条视频` : '单篇'}
                      {' · '}
                      {dateFormatter.format(new Date(item.updated_at))}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>
    </div>
  )
}
