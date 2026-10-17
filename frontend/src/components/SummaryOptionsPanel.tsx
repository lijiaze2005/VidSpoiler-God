import { AlertTriangle, Check, LoaderCircle, Sparkles } from 'lucide-react'
import { useState } from 'react'

import type { SummaryOptionCatalog, SummaryOptionGroup, SummaryOptions } from '../types'
import { PromptTemplatePicker } from './PromptTemplatePicker'

// 总结要求面板：用户只勾选项，不写提示词。
// 选项清单由后端下发（/api/summary-options），前端不硬编码取值，
// 以后管理员能在后台增删选项时，这里不用改。
// 2026-10 改版：去掉折叠，文档类型直接铺成大卡片；详细程度默认「逐段详尽」。

interface Props {
  value: SummaryOptions
  onChange: (next: SummaryOptions) => void
  catalog: SummaryOptionCatalog | null
  error?: string
  /** 预估文案，例如「预计约 8 分钟 · 约 3.4 万 token（解析出时长后会更新）」。 */
  estimate?: string | null
  disabled?: boolean
  defaultOpen?: boolean
  /** 用户在输入框里填了链接：标题轻轻脉动一下，提醒这里可以选文档形式。 */
  attention?: boolean
  /** 工作台是「先选好再生成」；编辑页是「改完再重新生成」，两处文案不一样。 */
  variant?: 'workbench' | 'editor'
}

export function SummaryOptionsPanel({
  value,
  onChange,
  catalog,
  error,
  estimate,
  disabled,
  attention,
  variant = 'workbench',
}: Props) {
  // 用户在面板里动过一次就不再脉动了：提醒一次就够，别一直晃
  const [picked, setPicked] = useState(false)

  if (!catalog) {
    return (
      <div className="summary-options-panel muted">
        {error ? (
          <p className="batch-preflight issues" role="alert">
            <AlertTriangle size={15} /> {error}
          </p>
        ) : (
          <p className="batch-preflight pending">
            <LoaderCircle className="spin" size={15} /> 正在读取总结选项…
          </p>
        )}
      </div>
    )
  }

  /** 用户主动改选项：记下"已经看过了"，让标题的脉动提醒停下来 */
  const commit = (next: SummaryOptions) => {
    setPicked(true)
    onChange(next)
  }

  const toggle = (group: SummaryOptionGroup, id: string) => {
    if (group.id === 'sections') {
      const sections = value.sections.includes(id)
        ? value.sections.filter((item) => item !== id)
        : [...value.sections, id]
      commit({
        ...value,
        // 一个章节都不留就回落成默认骨架，免得生成一篇空文档
        sections: sections.length ? sections : defaultSections,
      })
      return
    }
    if (group.id === 'extras') {
      commit({
        ...value,
        extras: value.extras.includes(id)
          ? value.extras.filter((item) => item !== id)
          : [...value.extras, id],
      })
      return
    }
    if (group.id === 'elements') {
      commit({
        ...value,
        elements: value.elements.includes(id)
          ? value.elements.filter((item) => item !== id)
          : [...value.elements, id],
      })
      return
    }
    commit({ ...value, [group.id]: id })
  }

  const isActive = (group: SummaryOptionGroup, id: string) => {
    if (group.kind === 'multi') {
      const current =
        group.id === 'sections'
          ? value.sections
          : group.id === 'elements'
            ? value.elements
            : value.extras
      return current.includes(id)
    }
    const singles = value as unknown as Record<string, string>
    return singles[group.id] === id
  }

  const detailGroup = catalog.groups.find((g) => g.id === 'detail')
  const restGroups = catalog.groups.filter((g) => g.id !== 'detail')
  const defaultSections =
    catalog.groups.find((g) => g.id === 'sections')?.default ?? []

  return (
    <div className="summary-panel">
      {/* 工作台区域：文档形式选择。文档类型交给模型判断，这里只剩章节/呈现/详细程度这些 */}
      {variant === 'workbench' && (
        <div className={`sp-banner${attention && !picked ? ' sp-banner-attention' : ''}`}>
          <span className="sp-banner-tag">工作台区域</span>
          <strong>选择文档形式</strong>
        </div>
      )}

      {detailGroup && (
        <div className="option-group">
          <div className="option-group-head">
            <span>{detailGroup.label}</span>
            <small>（默认最详尽）</small>
          </div>
          <div className="detail-switch" role="group" aria-label={detailGroup.label}>
            {detailGroup.choices.map((choice) => {
              const active = isActive(detailGroup, choice.id)
              return (
                <button
                  key={choice.id}
                  type="button"
                  className={active ? 'detail-opt active' : 'detail-opt'}
                  aria-pressed={active}
                  title={choice.hint || undefined}
                  onClick={() => toggle(detailGroup, choice.id)}
                  disabled={disabled}
                >
                  {active && (
                    <span className="option-check" aria-hidden="true">
                      <Check size={13} strokeWidth={3.2} />
                    </span>
                  )}
                  <strong>{choice.label}</strong>
                  {choice.hint && <small>{choice.hint}</small>}
                </button>
              )
            })}
          </div>
          {value.detail !== 'deep' && (
            <p className="detail-warning" role="alert">
              <AlertTriangle size={14} />
              已选简略档：可能遗漏细节，长视频建议用「逐段详尽」。
            </p>
          )}
        </div>
      )}

      {restGroups.map((group) => (
        <div className="option-group" key={group.id}>
          <div className="option-group-head">
            <span>{group.label}</span>
            {group.kind === 'multi' && <small>（可多选）</small>}
          </div>
          {group.nested_off.length > 0 ? (
            /* 两级选择（时间戳）：先「显示 / 不显示」，开了之后再挑具体档位 */
            <div className="option-nested">
              <label className="option-switch">
                <input
                  type="checkbox"
                  checked={!group.nested_off.includes(
                    (value as unknown as Record<string, string>)[group.id],
                  )}
                  disabled={disabled}
                  onChange={(event) =>
                    toggle(
                      group,
                      event.target.checked
                        ? (group.choices.find(
                            (choice) => !group.nested_off.includes(choice.id),
                          )?.id ?? group.nested_off[0])
                        : group.nested_off[0],
                    )
                  }
                />
                <span className="toggle" aria-hidden="true" />
                <strong>
                  {group.nested_off.includes(
                    (value as unknown as Record<string, string>)[group.id],
                  )
                    ? '不显示'
                    : '显示'}
                </strong>
              </label>
              {!group.nested_off.includes(
                (value as unknown as Record<string, string>)[group.id],
              ) && (
                <div className="option-chips" role="group" aria-label={group.label}>
                  {group.choices
                    .filter((choice) => !group.nested_off.includes(choice.id))
                    .map((choice) => {
                      const active = isActive(group, choice.id)
                      return (
                        <button
                          key={choice.id}
                          type="button"
                          className={active ? 'option-chip active' : 'option-chip'}
                          aria-pressed={active}
                          title={choice.hint || undefined}
                          onClick={() => toggle(group, choice.id)}
                          disabled={disabled}
                        >
                          {active && (
                            <Check size={13} strokeWidth={3.2} aria-hidden="true" />
                          )}
                          {choice.label}
                        </button>
                      )
                    })}
                </div>
              )}
            </div>
          ) : (
            <div className="option-chips" role="group" aria-label={group.label}>
              {group.choices.map((choice) => {
                const active = isActive(group, choice.id)
                return (
                  <button
                    key={choice.id}
                    type="button"
                    className={active ? 'option-chip active' : 'option-chip'}
                    aria-pressed={active}
                    title={choice.hint || undefined}
                    onClick={() => toggle(group, choice.id)}
                    disabled={disabled}
                  >
                    {active && <Check size={13} strokeWidth={3.2} aria-hidden="true" />}
                    {choice.label}
                  </button>
                )
              })}
            </div>
          )}
        </div>
      ))}

      <div className="option-group">
        <div className="option-group-head">
          <span>补充要求</span>
          <small className="option-group-note">（可选：用一句话指导模型，最多 500 字；不会推翻上面的章节结构）</small>
        </div>
        <textarea
          className="summary-custom-prompt"
          value={value.custom_prompt}
          maxLength={500}
          rows={2}
          placeholder="例如：重点讲清楚许可证怎么选；把提到的工具名单独列一行"
          onChange={(event) => commit({ ...value, custom_prompt: event.target.value })}
          disabled={disabled}
        />
        <PromptTemplatePicker
          value={value.custom_prompt}
          onChange={(next) => commit({ ...value, custom_prompt: next })}
          disabled={disabled}
        />
      </div>
      <p className="summary-options-note">
        <Sparkles size={14} />{' '}
        {variant === 'editor'
          ? '改完后点下方「换这套选项重新生成」，当前稿子会保留。'
          : '提取完成后会自动按这套要求生成总结文档，生成后还能继续编辑。'}
      </p>
      {estimate && <p className="summary-estimate">{estimate}</p>}
    </div>
  )
}
