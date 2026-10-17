import type { Page, SummaryDocument, SummaryDetail } from '../types'

/**
 * 后端与前端不一定同时更新（本机服务没重启时尤为常见）：旧接口缺的字段在这里补上，
 * 页面拿到的一律是完整形状，不会因为某个新字段是 undefined 而整页白屏。
 */
export function withSummaryDefaults(value: SummaryDocument): SummaryDocument {
  return {
    ...value,
    review_note: value.review_note ?? null,
    agent_mode: value.agent_mode ?? 'standard',
    evidence_count: value.evidence_count ?? 0,
    source_count: value.source_count ?? 1,
    source_title: value.source_title ?? '',
    platform: value.platform ?? 'unknown',
  }
}

export function withSummaryDetailDefaults(value: SummaryDetail): SummaryDetail {
  const sources = Array.isArray(value.sources) ? value.sources : []
  return {
    ...value,
    review_note: value.review_note ?? null,
    agent_mode: value.agent_mode ?? 'standard',
    evidence_count: value.evidence_count ?? 0,
    agent_trace: Array.isArray(value.agent_trace) ? value.agent_trace : [],
    quality_report:
      value.quality_report && typeof value.quality_report === 'object'
        ? value.quality_report
        : {},
    sources,
    source_count: value.source_count ?? (sources.length || 1),
    source_title: value.source_title ?? value.document_title ?? '',
    platform: value.platform ?? 'unknown',
    has_previous_version: value.has_previous_version ?? false,
  }
}

export function withSummaryPageDefaults(page: Page<SummaryDocument>): Page<SummaryDocument> {
  return { ...page, items: page.items.map(withSummaryDefaults) }
}
