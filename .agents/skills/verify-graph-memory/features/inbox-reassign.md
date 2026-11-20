# Inbox reassignment as a versioned move

User path: an Agent writes a record whose working directory matched no project, so it lands in the
unfiled inbox with a `项目待确认` marker; the user opens it in the desktop and files it under the right
project. This feature verifies the service contract that the desktop and any future host rely on.

Sources: `src-tauri/src/memory_store.rs` (`reassign`, route `POST /api/v1/memories/reassign`,
`INBOX_PROJECT_ID`, `retract`), `src-tauri/src/bin/graph-memory-cli.rs` (`log` attribution
fallback), `desktop/GraphMemory.Desktop/MainWindow.axaml.cs` (`ReassignClick`,
`RefreshReassignRow`), `tests/Desktop.Editor.Tests/Program.cs` (inbox move through real controls).
A move is a **version increment**, not a rewrite: the previous body stays in `work_revisions` and the
scope column moves with the body, otherwise the record would still be listed under the old project.

## Preconditions and command

From the repository root, build as in SKILL.md, then:

```powershell
python -X utf8 .agents/skills/verify-graph-memory/scripts/verify.py run
if ($LASTEXITCODE -ne 0) { throw 'reassignment acceptance failed; retain the printed evidence directory' }
```

The helper uses its own service and database; both projects and the inbox come from the public API, and
the record is written through actual stdio MCP before the move.

## Actual actions and expected state

1. `POST /api/v1/projects/inbox`: returns the single inbox project with `id == "inbox"`.
2. `memory_write` with `memory_scope=project`, `project_id=inbox`: the record exists at v1.
3. `POST /api/v1/memories/reassign` with `{id, expected_version: 1, project_id: <Alpha>}`: `changed`
   is true, the record's `project_id` is Alpha, `version` becomes 2 and `previous_project_id` is
   `inbox`.
4. `memory_search` in Alpha finds the record; the same search in the inbox no longer lists it.
5. A second move carrying the stale `expected_version: 1` returns **409**; a personal note returns
   **400** because it has no project; moving the record where it already is returns `changed: false`
   without a new version.
6. `retract` the moved record (v3), then a move returns **400**; `POST /api/v1/memories/history`
   still reports versions `[3, 2, 1]`.

Evidence: `inbox-reassign.json` holds the written record, the move response, the no-op response, the
history and both project listings; `actions.json` records each status code, including the rejected
moves. `result.json.features.inbox_reassign` must pass separately from the other features.

Excluded: the native desktop interaction (covered by `desktop-editing.md` and the headless editor
suite), bulk reassignment, and cross-database moves. A 409/400 here is the intended contract, not a
failure of the run.
