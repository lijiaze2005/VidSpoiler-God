import assert from 'node:assert/strict'
import test from 'node:test'

import {
  formatTokenCount,
  tokenEstimateLine,
  tokenUsageLine,
} from '../src/lib/tokenUsage.ts'

test('formats token counts for compact UI', () => {
  assert.equal(formatTokenCount(0), '0')
  assert.equal(formatTokenCount(9999), '9,999')
  assert.equal(formatTokenCount(10000), '1 万')
  assert.equal(formatTokenCount(12345), '1.2 万')
})

test('builds a live usage line with input and output split', () => {
  assert.equal(
    tokenUsageLine(8000, 4000),
    '已用 1.2 万 token（输入 8,000 / 输出 4,000）',
  )
  assert.equal(tokenUsageLine(0, 0), '')
})

test('builds a preflight estimate range', () => {
  assert.equal(
    tokenEstimateLine(3000, 10000),
    '预计 3,000–1 万 token（粗估）',
  )
  assert.equal(tokenEstimateLine(0, 0), '')
})
