import assert from 'node:assert/strict'
import test from 'node:test'

import {
  agentQualitySummary,
  evidenceKindLabel,
  summaryAgentLabel,
} from '../src/lib/agentDisplay.ts'
import { withSummaryDetailDefaults } from '../src/lib/summaryCompat.ts'
import type { SummaryDetail } from '../src/types.ts'

test('labels summary modes', () => {
  assert.equal(summaryAgentLabel('smart'), '智能 Agent')
  assert.equal(summaryAgentLabel('standard'), '标准生成')
})

test('labels evidence kinds', () => {
  assert.equal(evidenceKindLabel('frame_ocr'), '画面文字')
  assert.equal(evidenceKindLabel('transcript'), '视频原话')
})

test('summarizes a quality report', () => {
  assert.equal(
    agentQualitySummary({
      evidence_count: 4,
      visual_evidence_count: 2,
      review_note: '核对通过',
    }),
    '找到 4 段依据 · 画面文字 2 段 · 核对通过',
  )
})

test('fills agent fields for older summary payloads', () => {
  const detail = withSummaryDetailDefaults({
    id: 's1',
    document_id: 'd1',
    title: '旧稿',
    doc_type: 'general',
    status: 'ready',
    model: null,
    chunk_count: 1,
    prompt_tokens: 0,
    completion_tokens: 0,
    duration_seconds: 0,
    error_code: null,
    error_message: null,
    review_note: null,
    source_count: 1,
    source_title: '视频',
    platform: 'local',
    created_at: '',
    updated_at: '',
    content_html: '<p>x</p>',
    content_markdown: 'x',
    options: {
      sections: [],
      elements: [],
      detail: 'deep',
      timestamps: 'off',
      tone: 'neutral',
      language: 'zh',
      extras: [],
      custom_prompt: '',
    },
    document_title: '视频',
    sources: [],
    has_previous_version: false,
  } as unknown as SummaryDetail)

  assert.equal(detail.agent_mode, 'standard')
  assert.deepEqual(detail.agent_trace, [])
  assert.deepEqual(detail.quality_report, {})
  assert.equal(detail.evidence_count, 0)
})
