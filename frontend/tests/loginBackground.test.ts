import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const frontendRoot = dirname(dirname(fileURLToPath(import.meta.url)))

test('login background uses browser-compatible H.264 instead of HEVC', () => {
  const video = readFileSync(join(frontendRoot, 'public', 'assets', 'burst-paper.mp4'))

  assert.equal(video.includes(Buffer.from('avc1')), true)
  assert.equal(video.includes(Buffer.from('hvc1')), false)
})
