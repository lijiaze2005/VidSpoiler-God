import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const frontendRoot = dirname(dirname(fileURLToPath(import.meta.url)))
const readSource = (path: string) => readFileSync(join(frontendRoot, path), 'utf8')

test('capture page is called 视频总结 in navigation and page heading', () => {
  const appShell = readSource('src/components/AppShell.tsx')
  const workbench = readSource('src/pages/WorkbenchPage.tsx')

  assert.match(appShell, /label: '视频总结'/)
  assert.match(appShell, /返回视频总结/)
  assert.match(workbench, /<h2 id="capture-title">视频总结<\/h2>/)
  assert.doesNotMatch(appShell, /新建项目/)
  assert.doesNotMatch(workbench, /新建项目/)
})
