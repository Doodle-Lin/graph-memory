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

## Why it is not installed for you

Installing a bundle changes this machine's DSH profile. That is your decision, not a side effect of
building the plugin.
