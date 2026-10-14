// 常用提示词的纯逻辑：拼接、摘除、排序。
// 单独放一份是为了能脱离界面测——这几个函数动的是用户输入框里的文本，
// 多切一个换行少切一个换行都会让「勾选」看起来不对劲。

import type { PromptTemplate } from '../types'

/** 输入框的字数上限，和后端 MAX_CUSTOM_PROMPT 对齐。 */
export const PROMPT_LIMIT = 500
/** 起名时默认截取的内容长度。 */
const DEFAULT_NAME_LENGTH = 12

/** 起名时给的默认值：取内容第一行的开头。 */
export function defaultTemplateName(content: string): string {
  const firstLine = content.trim().split('\n')[0]?.trim() ?? ''
  return firstLine.length > DEFAULT_NAME_LENGTH
    ? `${firstLine.slice(0, DEFAULT_NAME_LENGTH)}…`
    : firstLine
}

/** 把一段模板接到输入框末尾，中间空一行。 */
export function appendBlock(text: string, block: string): string {
  const current = text.trimEnd()
  return current ? `${current}\n\n${block}` : block
}

/** 取消勾选：把这一段从输入框里摘掉，顺手收掉多余的空行。 */
export function removeBlock(text: string, block: string): string {
  const index = text.indexOf(block)
  if (index < 0) return text
  const before = text.slice(0, index).trimEnd()
  const after = text.slice(index + block.length).trimStart()
  if (before && after) return `${before}\n\n${after}`
  return before || after
}

/** 排序规则与后端一致：用过的在前，按最近使用时间；没用过的按存档时间。 */
export function sortTemplates(items: PromptTemplate[]): PromptTemplate[] {
  return [...items].sort((left, right) => {
    const leftUsed = left.last_used_at ? Date.parse(left.last_used_at) : 0
    const rightUsed = right.last_used_at ? Date.parse(right.last_used_at) : 0
    if (leftUsed !== rightUsed) return rightUsed - leftUsed
    return Date.parse(right.created_at) - Date.parse(left.created_at)
  })
}
