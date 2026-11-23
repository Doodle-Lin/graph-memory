// Backfill work logs from local agent session stores into Graph Memory.
//
//   node scripts/backfill-sessions.mjs                     # dry run: show what would be written
//   node scripts/backfill-sessions.mjs --apply             # write them
//   node scripts/backfill-sessions.mjs --days 3 --hosts claude,codex
//   node scripts/backfill-sessions.mjs --no-root           # one project per exact cwd (old behaviour)
//   node scripts/backfill-sessions.mjs --print-roots       # resolve cwds from stdin, print JSON
//
// Read-only on every host store. Each (host, session) becomes one work log with a deterministic
// event id, so re-running never duplicates. Records are written with status "completed": they are
// evidence that work happened in a directory, not a claim that it is still in progress.
//
// Projects are keyed by project root, not by the session's cwd: subdirectories and git worktrees of
// one repository collapse into one project (see "Project roots" below).
import { spawnSync } from 'node:child_process'
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { basename, dirname, join, resolve as resolvePath } from 'node:path'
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
// Default: one project per repository. --no-root restores one project per exact session cwd.
const noRoot = args.includes('--no-root')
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

// ---------------------------------------------------------------------------
// Project roots
//
// A session's cwd is not a project: agents open sessions in subdirectories, and on this machine in
// git worktrees (E:\workspace\ai智绘\aizhihui-upload-cleanup-20261119 is a worktree of
// E:\workspace\ai智绘\aizhihui). The board should show the repository, not the checkout, so the
// project root is the nearest ancestor carrying a `.git` marker:
//   - `.git` directory -> that directory is the project root;
//   - `.git` file      -> a worktree/submodule pointer; when it points into
//                         <repo>/.git/worktrees/<name> the checkout belongs to <repo>, which is
//                         returned instead. An unresolvable pointer keeps the directory itself.
//   - no marker        -> the cwd itself is used (never a guessed parent, never above the drive root).
// Windows paths are compared case-insensitively, with / and \ treated alike.
const WINDOWS = process.platform === 'win32'

/** One separator style (native on Windows), duplicate separators collapsed, UNC prefix preserved. */
function nativePath(input) {
  let value = String(input ?? '').replace(/^\uFEFF/, '').trim()
  if (!WINDOWS) return value.replace(/\\/g, '/').replace(/([^/])\/{2,}/g, '$1/')
  value = value.replace(/\//g, '\\')
  const unc = value.startsWith('\\\\') ? '\\\\' : ''
  return unc + value.slice(unc.length).replace(/\\{2,}/g, '\\')
}

/** Drive root of a Windows path, always spelled "X:\"; empty for non-drive paths. */
function driveRootOf(value) {
  const match = /^([A-Za-z]):/.exec(value)
  return match ? `${match[1].toUpperCase()}:\\` : ''
}

/** Lowest directory an upward lookup may reach: drive root, UNC share, or "/". */
function floorOf(value) {
  if (WINDOWS) {
    const unc = /^\\\\([^\\]+)\\([^\\]+)/.exec(value)
    if (unc) return `\\\\${unc[1]}\\${unc[2]}`
    return driveRootOf(value)
  }
  return value.startsWith('/') ? '/' : ''
}

/** Drop trailing separators without ever eating a drive/UNC/posix root. */
function stripTrailing(value) {
  if (!value) return ''
  const floor = floorOf(value)
  const floorLength = floor ? floor.length : 1
  let out = value
  while (out.length > floorLength && (out.endsWith('\\') || out.endsWith('/'))) out = out.slice(0, -1)
  if (WINDOWS && (/^[A-Za-z]:$/.test(out) || /^\\\\[^\\]+$/.test(out))) out += '\\'
  return out
}

/** Grouping/comparison key: native separators, no trailing separator, lower case on Windows. */
function pathKey(value) {
  const stripped = stripTrailing(nativePath(value))
  return WINDOWS ? stripped.toLowerCase() : stripped
}

const isAbsolutePath = (value) => (WINDOWS ? /^([A-Za-z]:[\\/]|\\\\)/.test(value) : value.startsWith('/'))

/** 'dir' for a normal repository, 'file' for a worktree/submodule pointer, null when absent. */
function gitMarker(directory) {
  let entries
  try { entries = readdirSync(directory, { withFileTypes: true }) } catch { return null }
  for (const entry of entries) {
    if (entry.name.toLowerCase() !== '.git') continue
    if (entry.isDirectory()) return 'dir'
    if (entry.isFile() || entry.isSymbolicLink()) return 'file'
  }
  return null
}

/** Follow a worktree `gitdir:` pointer to the repository that owns the checkout, or ''. */
function linkedRepoRoot(worktreeDirectory) {
  let text
  try { text = readFileSync(join(worktreeDirectory, '.git'), 'utf8') } catch { return '' }
  const pointer = /^\s*gitdir:\s*(.+?)\s*$/m.exec(text)
  if (!pointer) return ''
  let target
  try { target = resolvePath(worktreeDirectory, pointer[1].replace(/^"|"$/g, '')) } catch { return '' }
  const slashed = target.replace(/\\/g, '/').replace(/\/{2,}/g, '/')
  // Submodules point at <super>/.git/modules/<name>; that checkout is its own project, so leave it.
  const worktree = /^(.*)\/\.git\/worktrees\/[^/]+\/?$/i.exec(slashed)
  if (!worktree) return ''
  const root = worktree[1]
  // Only trust a pointer that resolves to a real repository; otherwise stay in the checkout.
  if (!root || !existsSync(root) || !existsSync(join(root, '.git'))) return ''
  return stripTrailing(nativePath(root))
}

/**
 * Project root for a session cwd. Returns a display path, the basename to name the project, and how
 * the decision was made ('git-dir' | 'worktree' | 'git-file' | 'no-git' | 'exact-cwd').
 */
function projectRootOf(cwd) {
  const start = stripTrailing(nativePath(cwd))
  const exact = { root: start, name: basename(start) || start, source: 'exact-cwd' }
  if (noRoot || !start || !isAbsolutePath(start)) return exact
  const floor = floorOf(start)
  let directory = start
  for (;;) {
    const marker = gitMarker(directory)
    if (marker === 'dir') return { root: directory, name: basename(directory) || directory, source: 'git-dir' }
    if (marker === 'file') {
      const linked = linkedRepoRoot(directory)
      return linked
        ? { root: linked, name: basename(linked) || linked, source: 'worktree' }
        : { root: directory, name: basename(directory) || directory, source: 'git-file' }
    }
    if (!floor || pathKey(directory) === pathKey(floor)) break
    const parent = stripTrailing(dirname(directory))
    if (pathKey(parent) === pathKey(directory)) break
    directory = parent
  }
  return { ...exact, source: 'no-git' }
}

const projectCache = new Map()
const resolveProject = (cwd) => {
  const key = pathKey(cwd)
  if (!projectCache.has(key)) projectCache.set(key, projectRootOf(cwd))
  return projectCache.get(key)
}

function serviceApi() {
  const explicit = process.env.GM_API_URL || flag('service', '')
  if (explicit) return explicit
  const dataDir = join(process.env.LOCALAPPDATA || '', 'GraphMemory', 'workspace-v1')
  const manifest = join(dataDir, 'service.json')
  if (!existsSync(manifest)) throw new Error('no service.json; start Graph Memory first or pass --service <url>')
  return JSON.parse(readFileSync(manifest, 'utf8')).api_url
}

// Pure resolver exposed for scripts/test-backfill-root.py: reads a JSON array of cwds on stdin (or
// takes them as plain arguments) and prints the resolved roots as JSON. No service, no host stores.
if (args.includes('--print-roots')) {
  const stdinPaths = () => {
    let raw = ''
    try { raw = readFileSync(0, 'utf8') } catch { return [] }
    if (!raw.trim()) return []
    try {
      const parsed = JSON.parse(raw)
      return Array.isArray(parsed) ? parsed.map(String) : [String(parsed)]
    } catch { return raw.split(/\r?\n/).map(line => line.trim()).filter(Boolean) }
  }
  const inline = args.slice(args.indexOf('--print-roots') + 1).filter(item => !item.startsWith('--'))
  const targets = inline.length ? inline : (process.stdin.isTTY ? [] : stdinPaths())
  const roots = targets.map(cwd => {
    const resolved = resolveProject(cwd)
    return { cwd: stripTrailing(nativePath(cwd)), root: resolved.root, name: resolved.name, source: resolved.source, key: pathKey(resolved.root) }
  })
  process.stdout.write(JSON.stringify(roots, null, 2) + '\n')
  process.exit(0)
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

// Dry runs must work without a running service: they only read host stores and resolve roots.
let api
try {
  api = serviceApi()
} catch (error) {
  if (apply) throw error
  api = `(not running: ${error.message})`
}
const sessions = []
for (const host of hosts) {
  const reader = readers[host]
  if (!reader) { console.log(`skip unknown host: ${host}`); continue }
  // Exclusions run on the original cwd: a scratch directory stays excluded even when its ancestor
  // happens to be a repository.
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
  session.project = resolveProject(session.cwd)
  const key = pathKey(session.project.root)
  if (!byProject.has(key)) byProject.set(key, [])
  byProject.get(key).push(session)
}
const distinctDirectories = new Set(sessions.map(session => pathKey(session.cwd))).size
console.log(`distinct session directories: ${distinctDirectories}`)
console.log(`distinct project roots: ${byProject.size}${noRoot ? ' (--no-root: exact cwd)' : ''}\n`)
for (const [, list] of [...byProject.entries()].sort((a, b) => b[1][0].at - a[1][0].at)) {
  if (list.length < minSessions) continue
  const first = list[0]
  const project = first.project
  const directories = [...new Set(list.map(session => stripTrailing(nativePath(session.cwd))))]
  const hostsHere = [...new Set(list.map(s => s.host))].join(',')
  console.log(`${project.root}`)
  console.log(`  ${list.length} session(s) in ${directories.length} director${directories.length === 1 ? 'y' : 'ies'} · ${hostsHere} · newest ${new Date(first.at).toISOString().slice(0, 16).replace('T', ' ')}`)
  for (const directory of directories.slice(0, 8)) console.log(`    · ${directory}`)
  if (directories.length > 8) console.log(`    · ... ${directories.length - 8} more`)
  console.log(`  ${first.text ? first.text.slice(0, 100) : '(no assistant text captured)'}`)
  console.log(`  project: ${project.name} (${project.source})`)
}

if (!apply) {
  console.log('\ndry run: nothing written. Re-run with --apply to create projects and work logs.')
  process.exit(0)
}

let created = 0
let written = 0
let skipped = 0
for (const [, list] of [...byProject.entries()].sort((a, b) => b[1][0].at - a[1][0].at)) {
  if (list.length < minSessions) continue
  const first = list[0]
  // One project per repository root, named after the root directory itself.
  const name = first.project.name || 'project'
  const project = await postJson(api, '/api/v1/projects', { name, directory: first.project.root })
  if (project.status >= 300 || !project.payload?.id) {
    console.log(`project failed for ${first.project.root}: ${project.status} ${JSON.stringify(project.payload).slice(0, 160)}`)
    continue
  }
  created += 1
  for (const session of list) {
    const { date, utc_offset } = localDate(session.at)
    const shortId = String(session.session).slice(0, 8)
    const fallback = `（${session.host} 会话 ${shortId}：只回填到会话元数据，没有可提取的助手结论）`
    // A session with no extractable conclusion keeps its metadata only: `outcome` stays empty so the
    // board and the terminal never present the placeholder as "上次做了什么".
    const outcome = session.text ? session.text.slice(0, 300) : ''
    const detail = session.text ? outcome : fallback
    const body = {
      memory_scope: 'project',
      project_id: project.payload.id,
      event_id: `backfill:${session.host}:${session.session}`,
      kind: 'work_log',
      title: (session.text || `${session.host} 会话 ${shortId}`).slice(0, 60),
      // The session cwd is kept in the body so a work log that was folded into a repository root
      // can still be traced back to the exact checkout it happened in.
      content: `回填自 ${session.host} 会话 ${session.session}\n会话目录：${stripTrailing(nativePath(session.cwd))}\n\n${detail}`,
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
