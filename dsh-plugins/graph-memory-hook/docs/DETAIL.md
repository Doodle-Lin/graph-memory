# Graph Memory work log

Writes one [Graph Memory](../../../README.md) work log when a DSH turn ends, so the desktop board
reflects what actually happened without depending on the model remembering to call a tool.

## What it does

On `turn/end` the plugin runs `graph-memory-hook.ps1` once with:

- `-HostName dsh`
- `-Session <session id>` (whatever the event exposes)
- `-Cwd <session working directory>`
- `-Outcome <last assistant text>` (captured from `assistant/message`)
- `-ServiceUrl <config.serviceUrl>` when configured

The script resolves the project from the working directory, falls back to the unfiled inbox with a
`项目待确认` marker, and writes a `work_log` record. The child process is detached, its output is
discarded, and it is killed after `timeoutSeconds`; a failure never blocks the turn.

## Configuration

```yaml
- insert:
    - id: graph-memory-hook
      name: '@local/graph-memory-hook'
      config:
        hookScript: 'C:\Users\<you>\AppData\Local\GraphMemory\versions\0.4.0\graph-memory-hook.ps1'
        serviceUrl: 'http://127.0.0.1:<port>'
        minChars: 24
        timeoutSeconds: 20
```

- `hookScript` must be an absolute path; without it the plugin logs a warning and does nothing.
- `serviceUrl` should match the address the desktop reports (the desktop's "复制 hook 命令" shows
  the exact value). Leave it empty only when the default discovery is correct.
- Assistant text shorter than `minChars` is treated as noise and skipped.

## Limitations, stated honestly

- **This bundle has not been installed or exercised on a live profile.** The event names
  (`turn/end`, `assistant/message`) and payload fields are handled defensively, but none of them has
  been observed at runtime here. Treat the first installation as an experiment and confirm records
  appear before relying on it.
- It writes one record per turn, not per task: a long session produces several `in_progress` logs.
- The outcome text is the last assistant message, not a structured conclusion; the model writing
  `memory_write` itself still produces better records.
- Records are attributed by the session's working directory. If that directory is not bound to a
  project, the record goes to the unfiled inbox by design.
