import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const frontendRoot = dirname(dirname(fileURLToPath(import.meta.url)))
const readSource = (path: string) => readFileSync(join(frontendRoot, path), 'utf8')

test('logged-in window keeps checking whether the account is still active', () => {
  const app = readSource('src/App.tsx')

  assert.match(app, /const ACCOUNT_CHECK_MS = 10_000/)
  assert.match(app, /window\.setInterval\(\(\) => void check\(\), ACCOUNT_CHECK_MS\)/)
  assert.match(app, /await api\.accountStatus\(\)/)
  assert.match(app, /document\.visibilityState === 'visible'/)
})
