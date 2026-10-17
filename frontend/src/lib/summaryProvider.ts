// AI 总结的服务商选择：界面上的少量纯逻辑，单独放一份方便单测。

import type { AppSettings } from '../types'

export interface SummarySettingsInput {
  providerId: string
  baseUrl: string
  model: string
  /** 用户是否手改过接口地址：没改过就不发，让它继续跟随服务商预设 / 环境变量。 */
  baseUrlDirty: boolean
  modelDirty: boolean
}

/** 组装保存用的字段。空串表示「清除自定义，回到默认」。 */
export function summarySettingsPayload(input: SummarySettingsInput): Partial<AppSettings> {
  const payload: Partial<AppSettings> = { summary_provider: input.providerId }
  if (input.baseUrlDirty) payload.summary_base_url = input.baseUrl.trim()
  if (input.modelDirty) payload.summary_model = input.model.trim()
  return payload
}

/** 申请 Key 的链接文案：只显示域名，按钮位置放不下整条地址。 */
export function keyHostLabel(url: string | null | undefined): string {
  if (!url) return ''
  try {
    return new URL(url).host
  } catch {
    return ''
  }
}
