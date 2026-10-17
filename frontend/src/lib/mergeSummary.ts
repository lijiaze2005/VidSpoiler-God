import type { MergeSummarySettings, SummaryDocument } from '../types'

/** 工作台里的总结方式：分别出稿，还是合成一篇（可并入已有总结）。 */
export interface MergeChoice {
  mode: 'separate' | 'merge'
  title: string
  target: SummaryDocument | null
  output: 'new' | 'overwrite'
}

export function emptyMergeChoice(): MergeChoice {
  return { mode: 'separate', title: '', target: null, output: 'new' }
}

/** 把界面上的合并选择翻译成接口字段；单条模式靠「有没有目标稿」判断是否合并。 */
export function mergePayload(
  mode: 'single' | 'batch',
  choice: MergeChoice,
): MergeSummarySettings {
  const active = mode === 'batch' ? choice.mode === 'merge' : choice.target !== null
  return {
    summary_mode: active ? 'merge' : 'separate',
    summary_title: active && choice.title.trim() ? choice.title.trim() : null,
    summary_target_id: active ? choice.target?.id ?? null : null,
    summary_output: choice.output,
  }
}
