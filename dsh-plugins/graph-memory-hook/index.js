/**
 * Graph Memory hook for DSH.
 *
 * When a turn ends, run the Graph Memory hook script once so the work log is written without the
 * model having to remember. The event and payload shapes below are handled defensively because the
 * plugin has not been installed or exercised on a live profile yet; every field is optional and a
 * missing one only means the record says less, never that the plugin throws.
 */
import { spawn } from 'node:child_process'

const PLUGIN = 'graph-memory-hook'

export const Config = {
  /** Absolute path to graph-memory-hook.ps1 (shipped next to the desktop binaries). */
  hookScript: { type: 'string', default: '' },
  /** Service address the desktop uses, e.g. http://127.0.0.1:51117. Empty means auto-discovery. */
  serviceUrl: { type: 'string', default: '' },
  /** Below this many characters the assistant text is treated as noise and skipped. */
  minChars: { type: 'number', default: 24 },
  /** Hard limit for the child process; the script itself also has HTTP timeouts. */
  timeoutSeconds: { type: 'number', default: 20 },
}

/** Pull the assistant text out of whichever payload shape the event provides. */
function pickText(...candidates) {
  for (const candidate of candidates) {
    if (!candidate || typeof candidate !== 'object') continue
    if (typeof candidate.text === 'string' && candidate.text.trim()) return candidate.text
    if (typeof candidate.message === 'string' && candidate.message.trim()) return candidate.message
    const blocks = candidate.message?.content ?? candidate.content
    if (Array.isArray(blocks)) {
      const text = blocks
        .filter(block => block && block.type === 'text' && typeof block.text === 'string')
        .map(block => block.text)
        .join(' ')
        .trim()
      if (text) return text
    }
    if (typeof candidate.lastAssistantMessage === 'string' && candidate.lastAssistantMessage.trim()) {
      return candidate.lastAssistantMessage
    }
  }
  return ''
}

function sessionKey(payload) {
  return (
    payload?.session?.id ??
    payload?.sessionId ??
    payload?.session?.sessionId ??
    payload?.threadId ??
    'unknown'
  )
}

function workingDirectory(payload) {
  return payload?.cwd ?? payload?.session?.cwd ?? payload?.session?.workingDirectory ?? process.cwd()
}

export function apply(ctx, config = {}) {
  const hookScript = (config.hookScript ?? '').trim()
  const serviceUrl = (config.serviceUrl ?? '').trim()
  const minChars = Number(config.minChars ?? 24)
  const timeoutSeconds = Number(config.timeoutSeconds ?? 20)
  const logger = ctx.logger?.(PLUGIN)

  if (!hookScript) {
    logger?.warn?.('no hookScript configured; Graph Memory will not receive automatic work logs')
    return
  }

  const lastText = new Map()

  const remember = (payload) => {
    const text = pickText(payload, payload?.event, payload?.turn?.message)
    if (!text) return
    const key = sessionKey(payload)
    lastText.set(key, text)
    if (lastText.size > 200) lastText.delete(lastText.keys().next().value)
  }

  let disposers = []
  const on = (name, handler) => {
    try {
      const dispose = ctx.on(name, handler)
      if (typeof dispose === 'function') disposers.push(dispose)
    } catch (error) {
      logger?.debug?.(`cannot listen to ${name}: ${error?.message ?? error}`)
    }
  }

  on('assistant/message', remember)
  on('session/event', (payload) => {
    const type = payload?.event?.type ?? payload?.type
    if (type === 'assistant/message') remember(payload?.event ?? payload)
  })
  on('turn/end', (payload) => {
    const key = sessionKey(payload)
    const text = (lastText.get(key) ?? pickText(payload, payload?.turn)).replace(/\s+/g, ' ').trim()
    lastText.delete(key)
    if (text.length < minChars) {
      logger?.debug?.('assistant text too short for a work log; skipped')
      return
    }
    const args = [
      '-NoProfile',
      '-ExecutionPolicy',
      'Bypass',
      '-File',
      hookScript,
      '-HostName',
      'dsh',
      '-Session',
      String(key),
      '-Cwd',
      String(workingDirectory(payload)),
      '-Outcome',
      text,
    ]
    if (serviceUrl) args.push('-ServiceUrl', serviceUrl)
    try {
      // Not detached: on this Windows setup a DETACHED_PROCESS powershell exits immediately
      // without running the script (measured: exit 0, nothing happens). stdio ignore plus unref
      // already keeps the hook out of the turn's way.
      const child = spawn('powershell', args, {
        stdio: 'ignore',
        windowsHide: true,
        cwd: workingDirectory(payload),
      })
      // Never let a stuck helper keep the session alive, and never make the turn wait.
      const timer = setTimeout(() => {
        try { child.kill() } catch { /* already gone */ }
      }, Math.max(5, timeoutSeconds) * 1000)
      timer.unref?.()
      child.on('error', error => logger?.warn?.(`hook failed to start: ${error?.message ?? error}`))
      child.unref()
    } catch (error) {
      logger?.warn?.(`hook failed: ${error?.message ?? error}`)
    }
  })

  ctx.effect?.(() => () => {
    for (const dispose of disposers) {
      try { dispose() } catch { /* already disposed */ }
    }
    disposers = []
    lastText.clear()
  })
}
