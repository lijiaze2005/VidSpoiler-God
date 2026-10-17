// 纯逻辑单测：node --test tests
// 这里定的是「保存时到底发哪几个字段」：多发一个，就会把本该跟随预设的值固化进数据库。

import assert from 'node:assert/strict'
import { test } from 'node:test'

import { keyHostLabel, summarySettingsPayload } from '../src/lib/summaryProvider.ts'

test('只选服务商时，只发服务商', () => {
  const payload = summarySettingsPayload({
    providerId: 'openai',
    baseUrl: '',
    model: '',
    baseUrlDirty: false,
    modelDirty: false,
  })
  assert.deepEqual(payload, { summary_provider: 'openai' })
})

test('没手改过的地址与模型不发出去，让它们继续跟随预设', () => {
  const payload = summarySettingsPayload({
    providerId: 'deepseek',
    baseUrl: 'https://gateway.example.com/v1',
    model: 'deepseek-chat',
    baseUrlDirty: false,
    modelDirty: false,
  })
  assert.equal('summary_base_url' in payload, false)
  assert.equal('summary_model' in payload, false)
})

test('改过的字段才写进库，并去掉首尾空白', () => {
  const payload = summarySettingsPayload({
    providerId: 'custom',
    baseUrl: '  https://gw.example.com/v1  ',
    model: ' my-model ',
    baseUrlDirty: true,
    modelDirty: true,
  })
  assert.deepEqual(payload, {
    summary_provider: 'custom',
    summary_base_url: 'https://gw.example.com/v1',
    summary_model: 'my-model',
  })
})

test('把改过的字段清空，表示回到默认', () => {
  const payload = summarySettingsPayload({
    providerId: 'deepseek',
    baseUrl: '   ',
    model: '',
    baseUrlDirty: true,
    modelDirty: true,
  })
  assert.deepEqual(payload, {
    summary_provider: 'deepseek',
    summary_base_url: '',
    summary_model: '',
  })
})

test('申请 Key 的链接只显示域名', () => {
  assert.equal(keyHostLabel('https://platform.deepseek.com/api_keys'), 'platform.deepseek.com')
  assert.equal(keyHostLabel(null), '')
  assert.equal(keyHostLabel('随便写的一句话'), '')
})
