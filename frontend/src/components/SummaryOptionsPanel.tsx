import { AlertTriangle, LoaderCircle, Sparkles } from 'lucide-react'
import { useEffect, useState } from 'react'

import { api } from '../lib/api'
import type { SummaryOptionCatalog, SummaryOptionGroup, SummaryOptions } from '../types'
import { PromptTemplatePicker } from './PromptTemplatePicker'

// 总结要求面板：用户只勾选项，不写提示词。
// 选项清单由后端下发（/api/summary-options），前端不硬编码取值，
// 以后管理员能在后台增删选项时，这里不用改。
// 2026-10 改版：去掉折叠，文档类型直接铺成大卡片；详细程度默认「逐段详尽」。

let catalogCache: SummaryOptionCatalog | null = null

export function useSummaryCatalog() {
  const [catalog, setCatalog] = useState<SummaryOptionCatalog | null>(catalogCache)
  const [error, setError] = useState('')

  useEffect(() => {
    if (catalog) return
    api
      .summaryOptions()
      .then((value) => {
        catalogCache = value
        setCatalog(value)
      })
      .catch((reason: unknown) => {
        setError(reason instanceof Error ? reason.message : '读取总结选项失败')
      })
  }, [catalog])

  return { catalog, error }
}

export function defaultSummaryOptions(catalog: SummaryOptionCatalog | null): SummaryOptions {
  const pickMulti = (id: string): string[] => {
    if (!catalog) return []
    const group = catalog.groups.find((item) => item.id === id)
    const value = catalog.defaults[id]
    return Array.isArray(value) ? value : group?.default ?? []
  }
  const pickSingle = (id: string): string => {
    if (!catalog) return ''
    const group = catalog.groups.find((item) => item.id === id)
    const value = catalog.defaults[id]
    return typeof value === 'string' ? value : group?.default[0] ?? ''
  }
  const docType = pickSingle('doc_type') || 'general'
  return {
    doc_type: docType,
    sections: catalog?.default_sections[docType] ?? [],
    elements: pickMulti('elements'),
    // 详细程度强制默认最详尽：后端默认 standard，但用户要 deep（逐段详尽）
    detail: 'deep',
    timestamps: pickSingle('timestamps') || 'key',
    tone: pickSingle('tone') || 'neutral',
    language: pickSingle('language') || 'zh',
    extras: pickMulti('extras'),
    custom_prompt: '',
  }
}

// 折叠状态下的一行摘要：不展开也知道自己选了什么
export function describeSummaryOptions(
  options: SummaryOptions,
  catalog: SummaryOptionCatalog | null,
): string {
  if (!catalog) return '标准'
  const label = (groupId: string, id: string) =>
    catalog.labels[groupId as 'doc_type' | 'sections']?.[id] ??
    catalog.groups
      .find((group) => group.id === groupId)
      ?.choices.find((choice) => choice.id === id)?.label ??
      id
  const parts = [
    label('doc_type', options.doc_type),
    options.sections.length ? `${options.sections.length} 个章节` : '',
    label('detail', options.detail),
    options.elements.length ? `${options.elements.length} 种呈现` : '纯段落',
    options.extras.length
      ? `附${options.extras.map((id) => label('extras', id)).join('、')}`
      : '',
  ]
  return parts.filter(Boolean).join(' · ')
}

interface Props {
  value: SummaryOptions
  onChange: (next: SummaryOptions) => void
  catalog: SummaryOptionCatalog | null
  error?: string
  /** 预估文案，例如「预计约 8 分钟 · 约 3.4 万 token（解析出时长后会更新）」。 */
  estimate?: string | null
  disabled?: boolean
  defaultOpen?: boolean
}

export function SummaryOptionsPanel({
  value,
  onChange,
  catalog,
  error,
  estimate,
  disabled,
}: Props) {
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

  const toggle = (group: SummaryOptionGroup, id: string) => {
    if (group.id === 'sections') {
      const sections = value.sections.includes(id)
        ? value.sections.filter((item) => item !== id)
        : [...value.sections, id]
      onChange({
        ...value,
        sections: sections.length ? sections : catalog.default_sections[value.doc_type] ?? [],
      })
      return
    }
    if (group.id === 'extras') {
      onChange({
        ...value,
        extras: value.extras.includes(id)
          ? value.extras.filter((item) => item !== id)
          : [...value.extras, id],
      })
      return
    }
    if (group.id === 'elements') {
      onChange({
        ...value,
        elements: value.elements.includes(id)
          ? value.elements.filter((item) => item !== id)
          : [...value.elements, id],
      })
      return
    }
    if (group.id === 'doc_type') {
      onChange({ ...value, doc_type: id, sections: catalog.default_sections[id] ?? [] })
      return
    }
    onChange({ ...value, [group.id]: id })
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
    const singles = {
      doc_type: value.doc_type,
      detail: value.detail,
      timestamps: value.timestamps,
      tone: value.tone,
      language: value.language,
    } as Record<string, string>
    return singles[group.id] === id
  }

  const docTypeGroup = catalog.groups.find((g) => g.id === 'doc_type')
  const detailGroup = catalog.groups.find((g) => g.id === 'detail')
  const restGroups = catalog.groups.filter((g) => g.id !== 'doc_type' && g.id !== 'detail')

  return (
    <div className="summary-panel">
      {/* 工作台区域：文档形式选择 */}
      <div className="sp-banner">
        <span className="sp-banner-tag">工作台区域</span>
        <strong>选择文档形式</strong>
      </div>

      {docTypeGroup && (
        <div className="option-group">
          <div className="option-group-head"><span>{docTypeGroup.label}</span></div>
          <div className="doc-type-grid" role="group" aria-label={docTypeGroup.label}>
            {docTypeGroup.choices.map((choice) => (
              <button
                key={choice.id}
                type="button"
                className={isActive(docTypeGroup, choice.id) ? 'doc-type-tile active' : 'doc-type-tile'}
                aria-pressed={isActive(docTypeGroup, choice.id)}
                onClick={() => toggle(docTypeGroup, choice.id)}
                disabled={disabled}
              >
                <strong>{choice.label}</strong>
                {choice.hint && <small>{choice.hint}</small>}
              </button>
            ))}
          </div>
        </div>
      )}

      {detailGroup && (
        <div className="option-group">
          <div className="option-group-head">
            <span>{detailGroup.label}</span>
            <small>默认最详尽</small>
          </div>
          <div className="detail-switch" role="group" aria-label={detailGroup.label}>
            {detailGroup.choices.map((choice) => (
              <button
                key={choice.id}
                type="button"
                className={isActive(detailGroup, choice.id) ? 'detail-opt active' : 'detail-opt'}
                aria-pressed={isActive(detailGroup, choice.id)}
                title={choice.hint || undefined}
                onClick={() => toggle(detailGroup, choice.id)}
                disabled={disabled}
              >
                <strong>{choice.label}</strong>
                {choice.hint && <small>{choice.hint}</small>}
              </button>
            ))}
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
            {group.kind === 'multi' && <small>可多选</small>}
          </div>
          <div className="option-chips" role="group" aria-label={group.label}>
            {group.choices.map((choice) => (
              <button
                key={choice.id}
                type="button"
                className={isActive(group, choice.id) ? 'option-chip active' : 'option-chip'}
                aria-pressed={isActive(group, choice.id)}
                title={choice.hint || undefined}
                onClick={() => toggle(group, choice.id)}
                disabled={disabled}
              >
                {choice.label}
              </button>
            ))}
          </div>
        </div>
      ))}

      <div className="option-group">
        <div className="option-group-head">
          <span>补充要求（可选）</span>
          <small>用一句话指导模型，最多 500 字；不会推翻上面的章节结构</small>
        </div>
        <textarea
          className="summary-custom-prompt"
          value={value.custom_prompt}
          maxLength={500}
          rows={2}
          placeholder="例如：重点讲清楚许可证怎么选；把提到的工具名单独列一行"
          onChange={(event) => onChange({ ...value, custom_prompt: event.target.value })}
          disabled={disabled}
        />
        <PromptTemplatePicker
          value={value.custom_prompt}
          onChange={(next) => onChange({ ...value, custom_prompt: next })}
          disabled={disabled}
        />
      </div>
      <p className="summary-options-note">
        <Sparkles size={14} /> 提取完成后会自动按这套要求生成总结文档，生成后还能继续编辑。
      </p>
      {estimate && <p className="summary-estimate">{estimate}</p>}
    </div>
  )
}
