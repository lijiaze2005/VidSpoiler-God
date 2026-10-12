import { ChevronDown, LoaderCircle, Sparkles, TriangleAlert } from 'lucide-react'
import { useEffect, useState } from 'react'

import { api } from '../lib/api'
import type { SummaryOptionCatalog, SummaryOptionGroup, SummaryOptions } from '../types'

// 总结要求面板：用户只勾选项，不写提示词。
// 选项清单由后端下发（/api/summary-options），前端不硬编码取值，
// 以后管理员能在后台增删选项时，这里不用改。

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
  if (!catalog) {
    return {
      doc_type: 'general',
      sections: [],
      elements: [],
      detail: 'standard',
      timestamps: 'key',
      tone: 'neutral',
      language: 'zh',
      extras: [],
      custom_prompt: '',
    }
  }
  const pick = (id: string) => {
    const group = catalog.groups.find((item) => item.id === id)
    const value = catalog.defaults[id]
    if (group?.kind === 'multi') {
      return Array.isArray(value) ? value : group?.default ?? []
    }
    return typeof value === 'string' ? value : group?.default[0] ?? ''
  }
  const docType = pick('doc_type') as string
  return {
    doc_type: docType,
    sections: catalog.default_sections[docType] ?? [],
    elements: pick('elements') as string[],
    detail: pick('detail') as string,
    timestamps: pick('timestamps') as string,
    tone: pick('tone') as string,
    language: pick('language') as string,
    extras: pick('extras') as string[],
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
  defaultOpen = true,
}: Props) {
  if (!catalog) {
    return (
      <div className="summary-options-panel muted">
        {error ? (
          <p className="batch-preflight issues" role="alert">
            <TriangleAlert size={15} /> {error}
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
      // 一个章节都不留时回到该类型的默认骨架，别生成一篇空文档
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
      // 呈现方式可以一个都不选（那就是纯段落），所以不做任何回落
      onChange({
        ...value,
        elements: value.elements.includes(id)
          ? value.elements.filter((item) => item !== id)
          : [...value.elements, id],
      })
      return
    }
    if (group.id === 'doc_type') {
      // 换文档类型就换上它的默认章节骨架，用户可以再改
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

  return (
    <details className="summary-options-disclosure" open={defaultOpen}>
      <summary>
        <span>总结文档要求</span>
        <strong>{describeSummaryOptions(value, catalog)}</strong>
        <small>
          <ChevronDown size={14} />
        </small>
      </summary>
      <div className="summary-options">
        {catalog.groups.map((group) => (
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
        </div>
        <p className="summary-options-note">
          <Sparkles size={14} /> 提取完成后会自动按这套要求生成总结文档，生成后还能继续编辑。
        </p>
        {estimate && <p className="summary-estimate">{estimate}</p>}
      </div>
    </details>
  )
}
