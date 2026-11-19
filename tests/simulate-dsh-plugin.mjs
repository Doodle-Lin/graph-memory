// Exercise the DSH plugin's event→spawn→record path without installing it in a profile.
// It fakes the cordis context, feeds the events the plugin subscribes to, and then checks that a
// real work log appeared in a real (isolated) Graph Memory service.
import { pathToFileURL } from 'node:url'
import { setTimeout as sleep } from 'node:timers/promises'

const [pluginPath, hookScript, serviceUrl, projectId, projectDir, apiUrl] = process.argv.slice(2)
if (!apiUrl) {
  console.error('usage: node plugin-simulate.mjs <index.js> <hookScript> <serviceUrl> <projectId> <projectDir> <apiUrl>')
  process.exit(2)
}

const handlers = new Map()
const ctx = {
  logger: () => ({ debug() {}, warn: m => console.log('plugin warn:', m) }),
  on(name, handler) {
    handlers.set(name, handler)
    return () => handlers.delete(name)
  },
  effect(factory) {
    return factory()
  },
}

const plugin = await import(pathToFileURL(pluginPath).href)
if (typeof plugin.apply !== 'function') {
  console.error('FAIL: plugin does not export apply()')
  process.exit(1)
}
console.log('plugin exports apply(); subscribed events:', [...handlers.keys()].length ? 'already set' : 'none yet')
plugin.apply(ctx, {
  hookScript,
  serviceUrl,
  minChars: 8,
  timeoutSeconds: 20,
})
console.log('subscribed events:', [...handlers.keys()].join(', ') || '(none)')

const session = { id: 'sim-session-1', cwd: projectDir }
const assistant = handlers.get('assistant/message')
if (!assistant) {
  console.error('FAIL: no assistant/message subscription')
  process.exit(1)
}
assistant({ session, message: { content: [{ type: 'text', text: '插件模拟：DSH 回合结束时自动写一条工作日志。' }] } })

const turnEnd = handlers.get('turn/end')
if (!turnEnd) {
  console.error('FAIL: no turn/end subscription')
  process.exit(1)
}
turnEnd({ session, reason: 'completed' })

// Wait for the detached child to run the script and write the record.
let found = null
for (let i = 0; i < 30; i++) {
  await sleep(500)
  const res = await fetch(`${apiUrl}/api/v1/search`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
    body: JSON.stringify({ scope: 'all' }),
  })
  const body = await res.json()
  if (body.total > 0) {
    found = body.memories[0]
    break
  }
}
if (!found) {
  console.error('FAIL: no record appeared within 15 s')
  process.exit(1)
}
const ok = found.source.startsWith('dsh:') && found.content.includes('插件模拟') && found.project_id === projectId
console.log(JSON.stringify({ source: found.source, version: found.version, project_id: found.project_id, expected_project: projectId, content_ok: found.content.includes('插件模拟') }, null, 1))
if (!ok) {
  console.error('FAIL: record written but source/content unexpected')
  process.exit(1)
}
console.log('PLUGIN PASS: turn/end -> script -> work log in the isolated service')
