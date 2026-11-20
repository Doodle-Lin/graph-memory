// Drive the DSH plugin's event path without installing it in a profile.
//
// A fake cordis context feeds the events the plugin subscribes to; the plugin spawns the real hook
// script, which writes through the real CLI into an isolated service this script owns. Assertions are
// about the record that appears, not about plugin internals.
//
//   node tests/simulate-dsh-plugin.mjs
//
// Everything is temporary: its own data directory, its own port, its own service process.
import { spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, openSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { setTimeout as sleep } from 'node:timers/promises'

const repo = resolve(process.argv[1], '..', '..')
const pluginPath = join(repo, 'dsh-plugins', 'graph-memory-hook', 'index.js')
const hookScript = join(repo, 'scripts', 'graph-memory-hook.ps1')
const serviceExe = join(repo, 'src-tauri', 'target', 'debug', 'graph-memory-service.exe')

const scratch = mkdtempSync(join(tmpdir(), 'gm-plugin-sim-'))
const dataDir = join(scratch, 'data')
const projectDir = join(scratch, 'project')
mkdirSync(dataDir, { recursive: true })
mkdirSync(projectDir, { recursive: true })

const out = openSync(join(scratch, 'service.out'), 'w')
const err = openSync(join(scratch, 'service.err'), 'w')
const service = spawn(serviceExe, ['--data-dir', dataDir], { stdio: ['ignore', out, err], windowsHide: true })

let api = null
for (let i = 0; i < 100 && !api; i++) {
  await sleep(200)
  try {
    api = JSON.parse(readFileSync(join(dataDir, 'service.json'), 'utf8')).api_url
  } catch { /* not ready */ }
}
if (!api) {
  console.error('FAIL: isolated service did not start')
  service.kill()
  rmSync(scratch, { recursive: true, force: true })
  process.exit(1)
}

const created = await (await fetch(`${api}/api/v1/projects`, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ name: 'plugin-sim', directory: projectDir }),
})).json()

const handlers = new Map()
const ctx = {
  logger: () => ({ debug() {}, warn: message => console.log('plugin warn:', message) }),
  on(name, handler) { handlers.set(name, handler); return () => handlers.delete(name) },
  effect(factory) { return factory() },
}

try {
  const plugin = await import(pathToFileURL(pluginPath).href)
  if (typeof plugin.apply !== 'function') throw new Error('plugin does not export apply()')
  plugin.apply(ctx, { hookScript, serviceUrl: api, minChars: 8, timeoutSeconds: 20 })
  const subscribed = [...handlers.keys()]
  console.log('subscribed:', subscribed.join(', '))
  for (const required of ['assistant/message', 'turn/end']) {
    if (!subscribed.includes(required)) throw new Error(`plugin does not subscribe to ${required}`)
  }

  const session = { id: 'sim-session-1', cwd: projectDir }
  handlers.get('assistant/message')({ session, message: { content: [{ type: 'text', text: '插件模拟：DSH 回合结束时自动写一条工作日志。' }] } })
  handlers.get('turn/end')({ session, reason: 'completed' })

  let found = null
  for (let i = 0; i < 40 && !found; i++) {
    await sleep(500)
    const body = await (await fetch(`${api}/api/v1/search`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json; charset=utf-8' },
      body: JSON.stringify({ scope: 'all' }),
    })).json()
    if (body.total > 0) found = body.memories[0]
  }
  if (!found) throw new Error('no record appeared within 20 s; the spawned hook wrote nothing')

  const checks = {
    source_is_dsh: String(found.source).startsWith('dsh:'),
    content_from_assistant_text: String(found.content).includes('插件模拟'),
    filed_under_the_session_project: found.project_id === created.id,
  }
  console.log(JSON.stringify({ record: { source: found.source, project_id: found.project_id, version: found.version }, checks }, null, 1))
  const failed = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name)
  if (failed.length) throw new Error(failed.join(', '))
  console.log('PLUGIN PASS: turn/end -> hook script -> work log in the isolated service')
} catch (error) {
  console.error('FAIL:', error.message)
  process.exitCode = 1
} finally {
  service.kill()
  await sleep(300)
  rmSync(scratch, { recursive: true, force: true })
}
