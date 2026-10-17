// 旧后端（还在跑旧代码的本机服务）不会返回 sources / source_count / has_previous_version。
// 这些字段在页面里会被直接读，缺一个就会整页白屏，所以统一在这里补齐。

import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  withSummaryDefaults,
  withSummaryDetailDefaults,
  withSummaryPageDefaults,
} from '../src/lib/summaryCompat.ts'

test('旧接口的总结详情补齐 sources 与版本字段', () => {
  const legacy = {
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
    created_at: '2026-10-01T00:00:00Z',
    updated_at: '2026-10-01T00:00:00Z',
    content_html: '<p>x</p>',
    content_markdown: 'x',
    options: {},
    document_title: '素材',
    platform: 'bilibili',
  } as never

  const value = withSummaryDetailDefaults(legacy)
  assert.deepEqual(value.sources, [])
  assert.equal(value.source_count, 1)
  assert.equal(value.has_previous_version, false)
  assert.equal(value.review_note, null)
})

test('旧接口的总结列表补齐来源数', () => {
  const page = withSummaryPageDefaults({
    items: [{ id: 's1' } as never],
    next_cursor: null,
  })
  assert.equal(page.items[0].source_count, 1)
  assert.equal(page.items[0].review_note, null)
})

test('新接口已有的字段原样保留', () => {
  const value = withSummaryDetailDefaults({
    id: 's2',
    source_count: 3,
    sources: [{ document_id: 'd1' }],
    has_previous_version: true,
    review_note: '通过',
  } as never)
  assert.equal(value.source_count, 3)
  assert.equal(value.sources.length, 1)
  assert.equal(value.has_previous_version, true)
  assert.equal(value.review_note, '通过')
  assert.equal(withSummaryDefaults({ id: 's3', source_count: 2 } as never).source_count, 2)
})
