// Backfill work logs from local agent session stores into Graph Memory.
//
//   node scripts/backfill-sessions.mjs                     # dry run: show what would be written
//   node scripts/backfill-sessions.mjs --apply             # write them
//   node scripts/backfill-sessions.mjs --days 3 --hosts claude,codex
//
// Read-only on every host store. Each (host, session) becomes one work log with a deterministic
// event id, so re-running never duplicates. Records are written with status "completed": they are
// evidence that work happened in a directory, not a claim that it is still in progress.
import { spawnSync } from 'node:child_process'
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { basename, join } from 'node:path'
import { zstdDecompressSync } from 'node:zlib'

const args = process.argv.slice(2)
// Directories that are scratch space or a host's default workspace are not projects: writing them
// as projects would put "deepseek-harness/default-workspace" on the board as if it were real work.
const DEFAULT_EXCLUDES = [
  '\\documents\\deepseek-harness\\',
  '\\appdata\\',
  '\\tmp\\',
  '\\temp\\',
  '\\codex\\20',
]
const flag = (name, fallback) => {
  const index = args.indexOf('--' + name)
  return index >= 0 && args[index + 1] && !args[index + 1].startsWith('--') ? args[index + 1] : fallback
}
const apply = args.includes('--apply')
const days = Number(flag('days', '7'))
const minSessions = Number(flag('min-sessions', '1'))
const excludes = [...DEFAULT_EXCLUDES, ...flag('exclude', '').split(';').filter(Boolean)]
const isExcluded = (cwd) => {
  const lower = cwd.toLowerCase()
  const home = homedir().toLowerCase().replace(/\\$/, '')
  if (lower === home) return true
  return excludes.some(fragment => lower.includes(fragment))
}
const hosts = flag('hosts', 'claude,codex,dsh,zcode').split(',').map(h => h.trim()).filter(Boolean)
const since = Date.now() - days * 24 * 3600 * 1000
const home = homedir()

function serviceApi() {
  const explicit = process.env.GM_API_URL || flag('service', '')
  if (explicit) return explicit
  const dataDir = join(process.env.LOCALAPPDATA || '', 'GraphMemory', 'workspace-v1')
  const manifest = join(dataDir, 'service.json')
  if (!existsSync(manifest)) throw new Error('no service.json; start Graph Memory first or pass --service <url>')
  return JSON.parse(readFileSync(manifest, 'utf8')).api_url
}

function walk(root, predicate, out = []) {
  if (!existsSync(root)) return out
  for (const entry of readdirSync(root, { withFileTypes: true })) {
    const path = join(root, entry.name)
    if (entry.isDirectory()) walk(path, predicate, out)
    else if (predicate(path)) out.push(path)
  }
  return out
}

const textOf = (value) => String(value ?? '').replace(/\s+/g, ' ').trim()

/** Claude Code: ~/.claude/projects/<encoded-cwd>/<session>.jsonl */
function readClaude() {
  const files = walk(join(home, '.claude', 'projects'), p => p.endsWith('.jsonl'))
  const out = []
  for (const file of files) {
    const mtime = statSync(file).mtimeMs
    if (mtime < since) continue
    let cwd = ''
    let last = ''
    for (const line of readFileSync(file, 'utf8').split('\n')) {
      if (!line.trim()) continue
      let entry
      try { entry = JSON.parse(line) } catch { continue }
      if (!cwd && typeof entry.cwd === 'string') cwd = entry.cwd
      if (entry.type === 'assistant') {
        const content = entry.message?.content
        const text = Array.isArray(content)
          ? content.filter(b => b && b.type === 'text').map(b => b.text).join(' ')
          : typeof content === 'string' ? content : ''
        if (textOf(text)) last = textOf(text)
      }
    }
    if (!cwd) continue
    out.push({ host: 'claude-code', session: basename(file, '.jsonl'), cwd, at: mtime, text: last })
  }
  return out
}

/** Codex: ~/.codex/sessions/<yyyy>/<mm>/<dd>/rollout-*.jsonl */
function readCodex() {
  const files = walk(join(home, '.codex', 'sessions'), p => p.endsWith('.jsonl'))
  const out = []
  for (const file of files) {
    const mtime = statSync(file).mtimeMs
    if (mtime < since) continue
    let cwd = ''
    let session = basename(file, '.jsonl')
    let last = ''
    for (const line of readFileSync(file, 'utf8').split('\n')) {
      if (!line.trim()) continue
      let entry
      try { entry = JSON.parse(line) } catch { continue }
      if (entry.type === 'session_meta') {
        cwd = entry.payload?.cwd || cwd
        session = entry.payload?.session_id || session
      }
      if (entry.type === 'event_msg' && entry.payload?.type === 'agent_message') {
        const text = textOf(entry.payload?.message)
        if (text) last = text
      }
      // Real assistant text lives in response_item/message content blocks.
      if (entry.type === 'response_item' && entry.payload?.type === 'message') {
        const blocks = entry.payload?.content
        const text = Array.isArray(blocks)
          ? blocks.filter(b => b && typeof b.text === 'string').map(b => b.text).join(' ')
          : ''
        if (textOf(text)) last = textOf(text)
      }
    }
    if (!cwd) continue
    out.push({ host: 'codex', session, cwd, at: mtime, text: last })
  }
  return out
}

/** DSH: ~/.dsh/sessions/--<encoded-cwd>--/<session>/session.v4.jsonl.zstd */
function readDsh() {
  const files = walk(join(home, '.dsh', 'sessions'), p => p.endsWith('.zstd'))
  const out = []
  for (const file of files) {
    const mtime = statSync(file).mtimeMs
    if (mtime < since) continue
    let lines
    try {
      const raw = zstdDecompressSync(readFileSync(file)).toString('utf8')
      // A DSH session may decode to a single JSON object (the header) because the appended frames are
      // not all reachable here; the header still carries cwd, id and createdAt, which is enough.
      lines = raw.split('\n')
      if (lines.length === 1) {
        try {
          const head = JSON.parse(raw)
          if (head && head.cwd) lines = [JSON.stringify(head)]
        } catch { /* keep as is */ }
      }
    } catch { continue }
    let cwd = ''
    let session = basename(file).replace('session.v4.jsonl.zstd', '')
    let last = ''
    for (const line of lines) {
      if (!line.trim()) continue
      let entry
      try { entry = JSON.parse(line) } catch { continue }
      if (!cwd && typeof entry.cwd === 'string') cwd = entry.cwd
      if (entry.type === 'session' && entry.id) session = entry.id
      const text = textOf(entry.message?.text ?? entry.text)
      if (entry.type === 'assistant' || entry.role === 'assistant') { if (text) last = text }
    }
    if (!cwd) {
      const encoded = basename(join(file, '..', '..'))
      const match = /^--([A-Za-z])-(.+?)--$/.exec(encoded)
      if (match) cwd = `${match[1].toUpperCase()}:\\` + match[2].replace(/-/g, '\\')
    }
    if (!cwd) continue
    out.push({ host: 'dsh', session, cwd, at: mtime, text: last })
  }
  return out
}

/** ZCode CLI: ~/.zcode/cli/agents/<session>/<agent>/metadata.json */
function readZcode() {
  const files = walk(join(home, '.zcode', 'cli', 'agents'), p => p.endsWith('metadata.json'))
  const out = []
  for (const file of files) {
    let meta
    try { meta = JSON.parse(readFileSync(file, 'utf8')) } catch { continue }
    if (!meta.cwd) continue
    const at = Date.parse(meta.updatedAt || meta.createdAt || '') || statSync(file).mtimeMs
    if (at < since) continue
    out.push({
      host: 'zcode',
      session: meta.agentId || basename(join(file, '..')),
      cwd: meta.cwd,
      at,
      text: textOf(meta.description || meta.title || ''),
    })
  }
  return out
}

const readers = { claude: readClaude, codex: readCodex, dsh: readDsh, zcode: readZcode }

async function postJson(api, path, body) {
  const response = await fetch(api + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
    body: JSON.stringify(body ?? {}),
  })
  const text = await response.text()
  let payload
  try { payload = JSON.parse(text) } catch { payload = text }
  return { status: response.status, payload }
}

const api = serviceApi()
const sessions = []
for (const host of hosts) {
  const reader = readers[host]
  if (!reader) { console.log(`skip unknown host: ${host}`); continue }
  const found = reader().filter(session => !isExcluded(session.cwd))
  console.log(`${host}: ${found.length} session(s)`)
  sessions.push(...found)
}
sessions.sort((a, b) => b.at - a.at)

const localDate = (ms) => {
  const date = new Date(ms)
  const offset = -date.getTimezoneOffset()
  const sign = offset >= 0 ? '+' : '-'
  const pad = n => String(Math.abs(n)).padStart(2, '0')
  return {
    date: `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`,
    utc_offset: `${sign}${pad(Math.trunc(offset / 60))}:${pad(offset % 60)}`,
  }
}

console.log(`service: ${api}`)
console.log(`window: last ${days} days, hosts: ${hosts.join(', ')}`)
console.log(`sessions found: ${sessions.length}`)
const byProject = new Map()
for (const session of sessions) {
  const key = session.cwd.replace(/\\/g, '/').replace(/\/$/, '').toLowerCase()
  if (!byProject.has(key)) byProject.set(key, [])
  byProject.get(key).push(session)
}
console.log(`distinct directories: ${byProject.size}\n`)
for (const [key, list] of [...byProject.entries()].sort((a, b) => b[1][0].at - a[1][0].at)) {
  if (list.length < minSessions) continue
  const first = list[0]
  const hostsHere = [...new Set(list.map(s => s.host))].join(',')
  console.log(`${first.cwd}`)
  console.log(`  ${list.length} session(s) · ${hostsHere} · newest ${new Date(first.at).toISOString().slice(0, 16).replace('T', ' ')}`)
  console.log(`  ${first.text ? first.text.slice(0, 100) : '(no assistant text captured)'}`)
}

if (!apply) {
  console.log('\ndry run: nothing written. Re-run with --apply to create projects and work logs.')
  process.exit(0)
}

let created = 0
let written = 0
let skipped = 0
for (const [key, list] of [...byProject.entries()].sort((a, b) => b[1][0].at - a[1][0].at)) {
  const first = list[0]
  const name = basename(first.cwd) || 'project'
  const project = await postJson(api, '/api/v1/projects', { name, directory: first.cwd })
  if (project.status >= 300 || !project.payload?.id) {
    console.log(`project failed for ${first.cwd}: ${project.status} ${JSON.stringify(project.payload).slice(0, 160)}`)
    continue
  }
  created += 1
  for (const session of list) {
    const { date, utc_offset } = localDate(session.at)
    const shortId = String(session.session).slice(0, 8)
    const fallback = `（${session.host} 会话 ${shortId}：只回填到会话元数据，没有可提取的助手结论）`
    const outcome = session.text ? session.text.slice(0, 300) : fallback
    const body = {
      memory_scope: 'project',
      project_id: project.payload.id,
      event_id: `backfill:${session.host}:${session.session}`,
      kind: 'work_log',
      title: (session.text || `${session.host} 会话 ${shortId}`).slice(0, 60),
      content: `回填自 ${session.host} 会话 ${session.session}\n\n${outcome}`,
      source: `${session.host}:${session.session}`,
      work_log: { date, utc_offset, status: 'completed', outcome, next_steps: [] },
    }
    const result = await postJson(api, '/api/v1/memories', body)
    if (result.status < 300) written += 1
    else if (result.status === 409) skipped += 1
    else console.log(`write failed (${session.host} ${session.session}): ${result.status} ${JSON.stringify(result.payload).slice(0, 160)}`)
  }
}
console.log(`\napplied: ${created} project(s), ${written} work log(s) written, ${skipped} already present`)
