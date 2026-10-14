// 总结选项目录：取数（带缓存）、默认值、折叠状态的一行摘要。
// 从 SummaryOptionsPanel 挪到这里，是为了让那个文件只导出组件（Fast Refresh 的要求）。

import { useEffect, useState } from 'react'

import type { SummaryOptionCatalog, SummaryOptions } from '../types'
import { api } from './api'

let catalogCache: SummaryOptionCatalog | null = null

/** 取总结选项目录；取过一次就复用缓存。
 *
 * 单独开出来是给「取到目录后还要补默认值」的页面用的：那种页面得在 promise 的
 * 回调里写状态，不能放在 effect 体内同步写，否则会多一轮级联渲染。
 */
export function loadSummaryCatalog(): Promise<SummaryOptionCatalog> {
  if (catalogCache) return Promise.resolve(catalogCache)
  return api.summaryOptions().then((value) => {
    catalogCache = value
    return value
  })
}

export function useSummaryCatalog() {
  const [catalog, setCatalog] = useState<SummaryOptionCatalog | null>(catalogCache)
  const [error, setError] = useState('')

  useEffect(() => {
    if (catalog) return
    loadSummaryCatalog()
      .then(setCatalog)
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
