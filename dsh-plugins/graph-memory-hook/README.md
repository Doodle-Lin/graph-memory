# Graph Memory DSH plugin (uninstalled, unverified)

A DSH bundle that writes a Graph Memory work log when a turn ends, so records appear without the
model having to call a tool.

**Status: source only.** It parses and imports cleanly, but it has never been installed on a live
profile or observed writing a record. `docs/AGENT_ADOPTION.md` documents the one-line command that
is verified today; this bundle is the next step, not a replacement for it.

## Files

| File | Purpose |
|---|---|
| `package.json` | Bundle manifest (`dsh.bundle.patch` points at the YAML patch) |
| `cordis.patch.yml` | Inserts the plugin row; override `config` in your own layer |
| `index.js` | Subscribes to turn events and runs `graph-memory-hook.ps1` detached |
| `locale/{en,zh}.json` | Plugin title and description |
| `docs/DETAIL.md` | Detail page shown in Plugin Manager |
| `icon.svg` | Bundle icon |

## Install (only after you decide to try it)

```
plugin_manager install_bundle target=<absolute path to this directory>
plugin_manager set_bundle target=@local/graph-memory-hook enabled=true
```

Then set `hookScript` (and `serviceUrl` when the desktop uses a non-default address) in the plugin's
configuration, run one DSH turn, and check the desktop board for the record. If no record appears,
read the plugin's log output before assuming the shell command is wrong.

## What has actually been verified

`node tests/simulate-dsh-plugin.mjs` (wired into `scripts/test-windows.ps1`) fakes the cordis
context, feeds `assistant/message` and `turn/end`, and requires a real record — `source` starting
with `dsh:`, content taken from the assistant text, filed under the session's project — inside an
isolated service the script starts and removes itself. It passes.

The first version of this plugin spawned `powershell` with `detached: true` and wrote nothing: on
this Windows setup a DETACHED_PROCESS powershell exits immediately (exit 0) without running the
script. The spawn is no longer detached; `stdio: 'ignore'` plus `unref()` already keeps the hook out
of the turn's way. Set `GM_HOOK_DEBUG=1` in the session environment to have the hook record what it
did to `%LOCALAPPDATA%\GraphMemory\hook-failures\debug.log`.

What is still **not** verified: the plugin has never been installed in a profile, so the real DSH
event names, payload shapes and the fact that DSH calls this handler at all remain unobserved. The
simulation proves the plugin's own logic against a real hook script and a real service; it cannot
prove DSH's wiring.

## Why it is not installed for you

Installing a bundle changes this machine's DSH profile. That is your decision, not a side effect of
building the plugin.
