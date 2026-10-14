// 纯逻辑单测：node --test tests
// 动的是用户输入框里的文本，所以「多一个换行 / 少一个换行」也要盯住。

import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  appendBlock,
  defaultTemplateName,
  removeBlock,
  sortTemplates,
} from '../src/lib/promptTemplates.ts'
import type { PromptTemplate } from '../src/types.ts'

function template(id: string, over: Partial<PromptTemplate> = {}): PromptTemplate {
  return {
    id,
    name: id,
    content: `内容-${id}`,
    use_count: 0,
    last_used_at: null,
    created_at: '2026-10-14T00:00:00Z',
    updated_at: '2026-10-14T00:00:00Z',
    ...over,
  }
}

test('往空输入框里插第一条模板，不留前导空行', () => {
  assert.equal(appendBlock('', '重点讲许可证'), '重点讲许可证')
})

test('再插一条时，两条之间空一行', () => {
  assert.equal(appendBlock('重点讲许可证', '工具名单独列一行'), '重点讲许可证\n\n工具名单独列一行')
})

test('摘掉中间那条，两边的文字各自保留、中间补回空行', () => {
  const text = '第一条\n\n第二条\n\n第三条'
  assert.equal(removeBlock(text, '第二条'), '第一条\n\n第三条')
})

test('摘掉最后一条，不留尾随空行', () => {
  assert.equal(removeBlock('第一条\n\n第二条', '第二条'), '第一条')
})

test('摘掉唯一一条，输入框回到空', () => {
  assert.equal(removeBlock('只有这一条', '只有这一条'), '')
})

test('要摘的内容不在输入框里时，原样返回', () => {
  assert.equal(removeBlock('用户自己写的要求', '没插过的模板'), '用户自己写的要求')
})

test('用户手动改过之后再摘，只摘模板那一段', () => {
  const text = '重点讲许可证\n\n第二条\n\n用户又手打了一句'
  assert.equal(removeBlock(text, '第二条'), '重点讲许可证\n\n用户又手打了一句')
})

test('起名默认取第一行的开头，太长就截断', () => {
  assert.equal(defaultTemplateName('重点讲许可证\n第二行不参与'), '重点讲许可证')
  assert.equal(defaultTemplateName('一二三四五六七八九十十一十二十三'), '一二三四五六七八九十十一…')
})

test('用过的排在没用过的前面', () => {
  const used = template('used', { last_used_at: '2026-10-14T02:00:00Z' })
  const fresh = template('fresh', { created_at: '2026-10-14T03:00:00Z' })
  assert.deepEqual(
    sortTemplates([fresh, used]).map((item) => item.id),
    ['used', 'fresh'],
  )
})

test('都没用过时，新存的排在前面', () => {
  const older = template('older', { created_at: '2026-10-14T01:00:00Z' })
  const newer = template('newer', { created_at: '2026-10-14T02:00:00Z' })
  assert.deepEqual(
    sortTemplates([older, newer]).map((item) => item.id),
    ['newer', 'older'],
  )
})
