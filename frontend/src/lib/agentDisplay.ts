import type {
  AgentEvidence,
  AgentQualityReport,
  SummaryAgentMode,
} from '../types'

export function summaryAgentLabel(mode: SummaryAgentMode | undefined): string {
  return mode === 'smart' ? '智能 Agent' : '标准生成'
}

export function evidenceKindLabel(kind: string): string {
  if (kind === 'frame_ocr') return '画面文字'
  if (kind === 'summary') return '总结稿'
  if (kind === 'transcript') return '视频原话'
  return kind
}

export function agentQualitySummary(report: AgentQualityReport | null | undefined): string {
  if (!report) return '暂无质量报告'
  const evidence = report.evidence_count ?? 0
  const visual = report.visual_evidence_count ?? 0
  const review = report.review_note?.trim()
  return [
    `找到 ${evidence} 段依据`,
    visual > 0 ? `画面文字 ${visual} 段` : '本次没有识别画面文字',
    review || '还没有完成核对',
  ].join(' · ')
}

export function evidenceLink(item: AgentEvidence): string {
  return item.kind === 'summary'
    ? `/summaries/${item.source_ref}`
    : `/documents/${item.source_ref}`
}
