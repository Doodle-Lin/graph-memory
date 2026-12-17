//! Task center data model (v2), deliberately separate from the released v1 memory store.
//!
//! Why a second database file instead of new tables in `work-memory.db`:
//! `graph-memory-backup` rejects snapshots containing tables it does not know
//! ([backup_io/snapshot.rs](backup_io/snapshot.rs)), so adding business tables to the released
//! store would break export for every 1.0.0 install. v2 therefore lives in `tasks-v2.db`
//! next to the v1 store, and gets its own backup format later (S5).

use crate::memory_store::{normalized_directory, ApiError};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

type TResult<T> = Result<T, ApiError>;

/// The only states a work item may hold. `done` and `blocked` carry extra proof requirements.
pub const STATES: [&str; 5] = ["todo", "doing", "blocked", "done", "abandoned"];
/// Stages are free text but this list is what the UI suggests; anything else is stored verbatim.
pub const STAGES: [&str; 4] = ["设计", "实现", "验证", "发布"];

const SCHEMA: &str = r#"
CREATE TABLE IF NOT EXISTS t2_projects(
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS t2_workspaces(
  project_id TEXT NOT NULL,
  path TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'main',
  PRIMARY KEY(project_id, path));
CREATE UNIQUE INDEX IF NOT EXISTS t2_workspace_path ON t2_workspaces(path);
CREATE TABLE IF NOT EXISTS t2_tasks(
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  title TEXT NOT NULL,
  goal TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT 'todo',
  stage TEXT NOT NULL DEFAULT '',
  next_step TEXT NOT NULL DEFAULT '',
  blockers TEXT NOT NULL DEFAULT '[]',
  done_criteria TEXT NOT NULL DEFAULT '[]',
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS t2_task_project ON t2_tasks(project_id, state);
CREATE TABLE IF NOT EXISTS t2_logs(
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  at TEXT NOT NULL,
  actor TEXT NOT NULL,
  summary TEXT NOT NULL,
  state_after TEXT NOT NULL DEFAULT '',
  next_after TEXT NOT NULL DEFAULT '',
  evidence TEXT NOT NULL DEFAULT '[]');
CREATE INDEX IF NOT EXISTS t2_log_project ON t2_logs(project_id, at);
CREATE INDEX IF NOT EXISTS t2_log_task ON t2_logs(task_id, at);
CREATE TABLE IF NOT EXISTS t2_events(
  event_id TEXT PRIMARY KEY,
  response TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS t2_workspace_files(
  project_id TEXT NOT NULL,
  path TEXT NOT NULL,
  file TEXT NOT NULL,
  mode TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  previous_content TEXT,
  written_at TEXT NOT NULL,
  removed_at TEXT,
  PRIMARY KEY(project_id, path, file));
CREATE TABLE IF NOT EXISTS t2_sessions(
  id TEXT PRIMARY KEY,
  host TEXT NOT NULL DEFAULT '',
  project_id TEXT,
  workspace TEXT,
  started_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  closed_at TEXT,
  gap INTEGER NOT NULL DEFAULT 0,
  gap_reason TEXT);
CREATE INDEX IF NOT EXISTS t2_session_project ON t2_sessions(project_id, started_at);
"#;

fn now() -> String {
    chrono::Utc::now().to_rfc3339()
}
fn short_id(prefix: &str) -> String {
    let full = uuid::Uuid::new_v4().to_string();
    format!("{prefix}-{}", &full[..8])
}
fn text(body: &Value, key: &str) -> String {
    body[key].as_str().unwrap_or("").trim().to_string()
}
fn required_text(body: &Value, key: &str) -> TResult<String> {
    let v = text(body, key);
    if v.is_empty() {
        Err(ApiError(400, format!("{key} is required")))
    } else {
        Ok(v)
    }
}

/// Completion criteria are stored as `[{"text": "...", "done": false}]`.
pub fn criteria_from(value: &Value) -> TResult<Value> {
    let Some(items) = value.as_array() else {
        if value.is_null() {
            return Ok(json!([]));
        }
        return Err(ApiError(400, "done_criteria must be an array".into()));
    };
    let mut out = Vec::new();
    for item in items {
        let label = item["text"].as_str().unwrap_or("").trim().to_string();
        if label.is_empty() {
            return Err(ApiError(400, "every done_criteria item needs text".into()));
        }
        out.push(json!({ "text": label, "done": item["done"].as_bool().unwrap_or(false) }));
    }
    Ok(Value::Array(out))
}
fn all_criteria_done(criteria: &Value) -> bool {
    criteria
        .as_array()
        .map(|items| items.iter().all(|c| c["done"].as_bool().unwrap_or(false)))
        .unwrap_or(true)
}
fn blockers_from(value: &Value) -> TResult<Value> {
    let Some(items) = value.as_array() else {
        if value.is_null() {
            return Ok(json!([]));
        }
        return Err(ApiError(400, "blockers must be an array of strings".into()));
    };
    let mut out = Vec::new();
    for item in items {
        let line = item.as_str().unwrap_or("").trim().to_string();
        if line.is_empty() {
            return Err(ApiError(400, "blockers must not contain empty lines".into()));
        }
        out.push(Value::String(line));
    }
    Ok(Value::Array(out))
}
/// 把文本里我们那两个标记之间的内容换掉；标记缺失或错序就返回 None（不猜）。
fn replace_marked_block(text: &str, block: &str) -> Option<String> {
    let start = text.find(ADOPT_MARKER_BEGIN)?;
    let rest = &text[start..];
    let end_rel = rest.find(ADOPT_MARKER_END)?;
    let end = start + end_rel + ADOPT_MARKER_END.len();
    Some(format!("{}{}{}", &text[..start], block, &text[end..]))
}

fn parse_json_column(raw: &str) -> Value {
    serde_json::from_str(raw).unwrap_or_else(|_| json!([]))
}

/// 给人看的路径：去掉 Windows 的 `\\?\` 扩展前缀。
fn tidy_path(p: &Path) -> String {
    p.to_string_lossy().trim_start_matches("\\\\?\\").to_string()
}

/// 两个路径是不是同一个目录：忽略大小写、`\\?\` 前缀和斜杠方向。
/// Windows 上同一个目录有太多写法，直接比字符串会假报警。
fn same_dir(a: &Path, b: &Path) -> bool {
    fn norm(p: &Path) -> String {
        let s = p.to_string_lossy().replace('/', "\\").to_lowercase();
        s.trim_start_matches("\\\\?\\").trim_end_matches('\\').to_string()
    }
    norm(a) == norm(b)
}

/// v1 的日期是严格的 `YYYY-MM-DD`。只做形状检查：迁移时不该因为日历争议拒收记录。
fn looks_like_day(s: &str) -> bool {
    s.len() == 10
        && s.as_bytes()[4] == b'-'
        && s.as_bytes()[7] == b'-'
        && s.bytes().enumerate().all(|(i, b)| i == 4 || i == 7 || b.is_ascii_digit())
}

/// Stored timestamps are UTC RFC3339; the handoff text is for a human, so show machine-local time.
fn short_local(at: &str) -> String {
    chrono::DateTime::parse_from_rfc3339(at)
        .map(|d| d.with_timezone(&chrono::Local).format("%m-%d %H:%M").to_string())
        .unwrap_or_else(|_| at.to_string())
}

/// Refuse to record a state the data does not support. This is the "the board must not lie"
/// rule at the only place it can actually be enforced: the writer.
fn check_state(state: &str, blockers: &Value, criteria: &Value) -> TResult<()> {
    if !STATES.contains(&state) {
        return Err(ApiError(
            400,
            format!("state must be one of {STATES:?}, got {state:?}"),
        ));
    }
    if state == "blocked" && blockers.as_array().map_or(true, |b| b.is_empty()) {
        return Err(ApiError(
            400,
            "state=blocked requires at least one blocker; say what is blocking".into(),
        ));
    }
    if state == "done" && !all_criteria_done(criteria) {
        return Err(ApiError(
            400,
            "state=done requires every completion criterion to be checked".into(),
        ));
    }
    Ok(())
}

/// 备份格式标识与版本。改表结构时加版本号，不要偷偷改语义。
const BACKUP_FORMAT: &str = "task-center-v2";
const BACKUP_SCHEMA: i64 = 1;
const BACKUP_TABLES: [&str; 5] = ["t2_projects", "t2_workspaces", "t2_tasks", "t2_logs", "t2_events"];

/// 写进项目目录的接入段用标记包起来：重复运行靠它判断"已写过"，人也能整段删掉。
const ADOPT_MARKER_BEGIN: &str = "<!-- task-center:begin（本段由任务中心生成，可整段删除或改写） -->";
const ADOPT_MARKER_END: &str = "<!-- task-center:end -->";
const ADOPT_BLOCK: &str = r#"
# 任务中心接入（MCP 服务名 taskcenter）

干完一段有意义的工作，调用 `task_log` 写一条：**一句事实 + 一个状态 + 一句下一步**。
开工前用 `task_resolve`（cwd 传当前目录）找到项目与在跑的任务；解析不到就停下，不要猜 project_id。
需要新工作用 `task_set`（`goal` 必填）。
状态只有五个：`todo` / `doing` / `blocked` / `done` / `abandoned`（没有 `in_progress` 这类词）。
状态由服务端裁决：`state=done` 必须所有 `done_criteria` 已勾选，`state=blocked` 必须给 `blockers`；
被拒绝时照提示改，不要换说法绕过。

Codex 用户：MCP 要写在 `~/.codex/config.toml` 的 `[mcp_servers.taskcenter]` 里，并给
`env.GM_API_URL` 指向本机服务地址（命令行覆盖不可靠，见 docs/design/TASK_CENTER_HOSTS.md）。
"#;

const STATUS_DOC_DIR: &str = ".task-center";
const STATUS_DOC_NAME: &str = "status.md";

fn sha256_hex(text: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(text.as_bytes());
    hex::encode(hasher.finalize())
}

/// 文档第一行是生成头，正文从第二行开始。没有换行就当作全是正文。
fn split_status_doc(text: &str) -> (Option<&str>, &str) {
    match text.find('\n') {
        Some(i) => (Some(&text[..i]), &text[i + 1..]),
        None => (None, text),
    }
}

fn header_hash(header: &str) -> Option<&str> {
    let marker = "body-sha256: ";
    let start = header.find(marker)? + marker.len();
    let rest = &header[start..];
    let end = rest.find(|c: char| c.is_whitespace()).unwrap_or(rest.len());
    Some(&rest[..end])
}

/// 扫工作区最近一次文件改动。只下探两层、跳过重型目录——目的是"有没有动过"，
/// 不是精确审计；深扫几十万个 node_modules 文件会让 close 变成一次慢查询。
const HEAVY_DIRS: [&str; 10] = [
    "node_modules", ".git", "target", "dist", "build", ".venv", "__pycache__", ".next", "vendor",
    "artifacts",
];

fn scan_newest_mtime(root: &Path, depth: usize, newest: &mut Option<std::time::SystemTime>) {
    let entries = match std::fs::read_dir(root) {
        Ok(e) => e,
        Err(_) => return,
    };
    for entry in entries.flatten() {
        let ft = match entry.file_type() {
            Ok(t) => t,
            Err(_) => continue,
        };
        if ft.is_dir() {
            if depth == 0 {
                continue;
            }
            let name = entry.file_name();
            if HEAVY_DIRS.contains(&name.to_string_lossy().as_ref()) {
                continue;
            }
            scan_newest_mtime(&entry.path(), depth - 1, newest);
        } else if ft.is_file() {
            if let Ok(meta) = entry.metadata() {
                if let Ok(modified) = meta.modified() {
                    if newest.map_or(true, |n| modified > n) {
                        *newest = Some(modified);
                    }
                }
            }
        }
    }
}

/// 工作区"可不可观测、最近一次改动是什么时候"。取不到就明说取不到。
fn workspace_state(workspace: &str) -> Value {
    let native = if cfg!(windows) {
        workspace.replace('/', "\\")
    } else {
        workspace.to_string()
    };
    let root = Path::new(&native);
    if !root.is_dir() {
        return json!({"available": false, "reason": "工作区目录不存在或不可读"});
    }
    let mut newest = None;
    scan_newest_mtime(root, 2, &mut newest);
    match newest {
        Some(t) => {
            let dt: chrono::DateTime<chrono::Utc> = t.into();
            json!({"available": true, "newest_file_at": dt.to_rfc3339()})
        }
        None => json!({"available": true, "newest_file_at": null}),
    }
}

/// 先写同目录临时文件、sync、再 rename 覆盖。中途失败最多留下一个 `.tmp`，
/// 不会留下写了一半的文件让下一个读的人解析出错。
fn write_atomic(path: &std::path::Path, content: &str) -> std::io::Result<()> {
    use std::io::Write;
    let name = path.file_name().and_then(|s| s.to_str()).unwrap_or("file");
    let tmp = path.with_file_name(format!(".{name}.tmp-{}", std::process::id()));
    {
        let mut f = std::fs::File::create(&tmp)?;
        f.write_all(content.as_bytes())?;
        f.sync_all()?;
    }
    match std::fs::rename(&tmp, path) {
        Ok(()) => Ok(()),
        Err(e) => {
            let _ = std::fs::remove_file(&tmp);
            Err(e)
        }
    }
}

fn mcp_config(api_url: &str, exe: &str) -> Value {
    json!({
        "mcpServers": {
            "taskcenter": {
                "command": exe.replace('/', "\\"),
                "args": [],
                "env": {
                    "GM_API_URL": api_url,
                    "GM_MEMORY_V1": "1",
                    "GM_ACTOR": "claude-code"
                }
            }
        }
    })
}

fn mcp_snippet(api_url: &str, exe: Option<&str>) -> Value {
    match exe {
        Some(e) => mcp_config(api_url, e),
        None => json!({
            "mcpServers": {
                "taskcenter": {
                    "command": "<mcp_server.exe 的绝对路径>",
                    "args": [],
                    "env": { "GM_API_URL": api_url, "GM_MEMORY_V1": "1", "GM_ACTOR": "claude-code" }
                }
            }
        }),
    }
}

pub struct TaskStore {
    db: Connection,
    /// 自己的库文件位置。迁移类操作需要据此找到同目录下的 v1 库。
    path: PathBuf,
}

impl TaskStore {
    pub fn open(path: &Path) -> TResult<Self> {
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let db = Connection::open(path)?;
        db.busy_timeout(std::time::Duration::from_secs(3))?;
        db.execute_batch("PRAGMA journal_mode=WAL;")?;
        Self::migrate(db, path.to_path_buf())
    }

    pub fn open_in_memory() -> TResult<Self> {
        Self::migrate(Connection::open_in_memory()?, PathBuf::new())
    }

    fn migrate(db: Connection, path: PathBuf) -> TResult<Self> {
        db.execute_batch(SCHEMA)?;
        Ok(Self { db, path })
    }

    pub fn route(&mut self, method: &str, path: &str, body: Value) -> TResult<Value> {
        match (method, path) {
            ("GET", "/api/v2/projects") => self.projects(),
            ("POST", "/api/v2/projects") => self.create_project(body),
            ("POST", "/api/v2/projects/import") => self.import_folder(body),
            ("POST", "/api/v2/projects/archive") => self.set_project_status(body, "archived"),
            ("POST", "/api/v2/projects/rename") => self.rename_project(body),
            ("POST", "/api/v2/projects/unarchive") => self.set_project_status(body, "active"),
            ("POST", "/api/v2/projects/remove") => self.remove_project(body),
            ("POST", "/api/v2/import/v1-logs") => self.import_v1_logs(body),
            ("POST", "/api/v2/v1/memories") => self.v1_memories(body),
            ("GET", "/api/v2/backup") => self.backup_export(),
            ("POST", "/api/v2/backup/restore") => self.backup_restore(body),
            ("POST", "/api/v2/project/export") => self.export_doc(body),
            ("POST", "/api/v2/project/drift") => self.doc_drift(body),
            ("POST", "/api/v2/session/open") => self.session_open(body),
            ("POST", "/api/v2/session/close") => self.session_close(body),
            ("GET", "/api/v2/activity") => self.activity(),
            ("GET", "/api/v2/doctor") => self.doctor(),
            ("POST", "/api/v2/projects/bind") => self.bind_workspace(body),
            ("POST", "/api/v2/workspaces/remove") => self.remove_workspace(body),
            ("POST", "/api/v2/projects/adopt") => self.adopt(body),
            ("POST", "/api/v2/projects/unadopt") => self.unadopt(body),
            ("POST", "/api/v2/projects/adoption") => self.adoption_status(body),
            ("POST", "/api/v2/resolve") => self.resolve(body),
            ("POST", "/api/v2/tasks") => self.upsert_task(body),
            ("POST", "/api/v2/tasks/list") => self.list_tasks(body),
            ("POST", "/api/v2/log") => self.append_log(body),
            ("POST", "/api/v2/memory/inject") => self.memory_inject(body),
            ("POST", "/api/v2/handoff") => self.handoff(body),
            ("POST", "/api/v2/evidence") => self.evidence(body),
            ("POST", "/api/v2/open-folder") => self.open_folder(body),
            ("POST", "/api/v2/report") => self.report(body),
            _ => Err(ApiError(404, format!("no v2 route for {method} {path}"))),
        }
    }

    fn workspaces(&self, project_id: &str) -> TResult<Value> {
        let mut st = self.db.prepare(
            "SELECT path,role FROM t2_workspaces WHERE project_id=? ORDER BY role,path",
        )?;
        let rows = st.query_map([project_id], |r| {
            Ok(json!({ "path": r.get::<_, String>(0)?, "role": r.get::<_, String>(1)? }))
        })?;
        Ok(Value::Array(rows.collect::<Result<Vec<_>, _>>()?))
    }

    fn projects(&self) -> TResult<Value> {
        let mut st = self.db.prepare(
            "SELECT id,name,status,created_at FROM t2_projects ORDER BY created_at,id",
        )?;
        let rows = st.query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, String>(3)?,
            ))
        })?;
        let mut out = Vec::new();
        for row in rows {
            let (id, name, status, created_at) = row?;
            let (total, open, blocked, done): (i64, i64, i64, i64) = self.db.query_row(
                "SELECT COUNT(*),
                        SUM(CASE WHEN state IN ('todo','doing','blocked') THEN 1 ELSE 0 END),
                        SUM(CASE WHEN state='blocked' THEN 1 ELSE 0 END),
                        SUM(CASE WHEN state='done' THEN 1 ELSE 0 END)
                 FROM t2_tasks WHERE project_id=?",
                [&id],
                |r| {
                    Ok((
                        r.get::<_, i64>(0)?,
                        r.get::<_, Option<i64>>(1)?.unwrap_or(0),
                        r.get::<_, Option<i64>>(2)?.unwrap_or(0),
                        r.get::<_, Option<i64>>(3)?.unwrap_or(0),
                    ))
                },
            )?;
            out.push(json!({
                "id": id, "name": name, "status": status, "created_at": created_at,
                "workspaces": self.workspaces(&id)?,
                "counts": { "total": total, "open": open, "blocked": blocked, "done": done }
            }));
        }
        Ok(json!({ "projects": out }))
    }

    /// 导出整个 v2 库为一份可读 JSON。格式自带 `format` 与 `schema_version`，
    /// 恢复端先验这两个字段，再验表与行数——宁可拒绝，也不要把半份数据灌进空库。
    fn backup_export(&self) -> TResult<Value> {
        let mut tables = serde_json::Map::new();
        let mut counts = serde_json::Map::new();
        for table in BACKUP_TABLES {
            let rows = self.dump_table(table)?;
            counts.insert(table.to_string(), json!(rows.len()));
            tables.insert(table.to_string(), Value::Array(rows));
        }
        Ok(json!({
            "format": BACKUP_FORMAT,
            "schema_version": BACKUP_SCHEMA,
            "exported_at": now(),
            "counts": counts,
            "tables": tables
        }))
    }

    /// 只允许恢复到**空库**：这是故意的。恢复进非空库要么合并（会造出无法裁决的冲突），
    /// 要么覆盖（会静默丢数据），两种都不该由一个接口替人决定。
    fn backup_restore(&mut self, body: Value) -> TResult<Value> {
        let payload = body.get("payload").cloned().ok_or_else(|| {
            ApiError(400, "payload is required: pass the exported backup object".into())
        })?;
        if payload["format"] != json!(BACKUP_FORMAT) {
            return Err(ApiError(400, format!("not a {BACKUP_FORMAT} backup")));
        }
        if payload["schema_version"].as_i64() != Some(BACKUP_SCHEMA) {
            return Err(ApiError(
                400,
                format!(
                    "unsupported backup schema {:?}; this build reads {BACKUP_SCHEMA}",
                    payload["schema_version"]
                ),
            ));
        }
        let dry = body["dry_run"].as_bool().unwrap_or(false);

        // 目标库必须空着
        for table in BACKUP_TABLES {
            let existing: i64 =
                self.db.query_row(&format!("SELECT COUNT(*) FROM {table}"), [], |r| r.get(0))?;
            if existing > 0 {
                return Err(ApiError(
                    409,
                    format!("refusing to restore into a non-empty store ({table} has {existing} rows)"),
                ));
            }
        }
        // 逐表校验形状与行数，全部通过才动数据
        let mut pending: Vec<(&str, Vec<Value>)> = Vec::new();
        for table in BACKUP_TABLES {
            let rows = payload["tables"][table].as_array().cloned().ok_or_else(|| {
                ApiError(400, format!("backup is missing table {table}"))
            })?;
            let declared = payload["counts"][table].as_u64();
            if let Some(n) = declared {
                if n as usize != rows.len() {
                    return Err(ApiError(
                        400,
                        format!("{table}: backup declares {n} rows but carries {}", rows.len()),
                    ));
                }
            }
            pending.push((table, rows));
        }
        let counts: Vec<Value> = pending
            .iter()
            .map(|(t, rows)| json!({"table": t, "rows": rows.len()}))
            .collect();
        if dry {
            return Ok(json!({"status": "would_restore", "dry_run": true, "tables": counts}));
        }

        let tx = self
            .db
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
        for (table, rows) in &pending {
            for row in rows {
                let obj = row.as_object().ok_or_else(|| ApiError(400, format!("{table}: row is not an object")))?;
                let cols: Vec<&str> = obj.keys().map(|s| s.as_str()).collect();
                let placeholders = vec!["?"; cols.len()].join(",");
                let sql = format!(
                    "INSERT INTO {table}({}) VALUES({placeholders})",
                    cols.iter().map(|c| format!("\"{c}\"")).collect::<Vec<_>>().join(",")
                );
                let values: Vec<Box<dyn rusqlite::ToSql>> = cols
                    .iter()
                    .map(|c| {
                        let v = &obj[*c];
                        match v {
                            Value::Null => Box::new(Option::<String>::None) as Box<dyn rusqlite::ToSql>,
                            Value::Bool(b) => Box::new(*b as i64) as Box<dyn rusqlite::ToSql>,
                            Value::Number(n) => {
                                if let Some(i) = n.as_i64() {
                                    Box::new(i) as Box<dyn rusqlite::ToSql>
                                } else {
                                    Box::new(n.as_f64().unwrap_or(0.0)) as Box<dyn rusqlite::ToSql>
                                }
                            }
                            _ => Box::new(v.as_str().unwrap_or("").to_string()) as Box<dyn rusqlite::ToSql>,
                        }
                    })
                    .collect();
                let refs: Vec<&dyn rusqlite::ToSql> = values.iter().map(|b| b.as_ref()).collect();
                tx.execute(&sql, refs.as_slice())?;
            }
        }
        tx.commit()?;
        Ok(json!({"status": "restored", "dry_run": false, "tables": counts}))
    }

    fn dump_table(&self, table: &str) -> TResult<Vec<Value>> {
        let mut st = self.db.prepare(&format!("SELECT * FROM {table}"))?;
        let cols: Vec<String> = st.column_names().iter().map(|s| s.to_string()).collect();
        let mut rows = st.query([])?;
        let mut out = Vec::new();
        while let Some(row) = rows.next()? {
            let mut obj = serde_json::Map::new();
            for (i, name) in cols.iter().enumerate() {
                let value = match row.get_ref(i)? {
                    rusqlite::types::ValueRef::Null => Value::Null,
                    rusqlite::types::ValueRef::Integer(n) => json!(n),
                    rusqlite::types::ValueRef::Real(f) => json!(f),
                    rusqlite::types::ValueRef::Text(t) => {
                        json!(String::from_utf8_lossy(t).to_string())
                    }
                    rusqlite::types::ValueRef::Blob(_) => {
                        return Err(ApiError(500, format!("{table}.{name} is a blob; refusing to export it lossily")))
                    }
                };
                obj.insert(name.clone(), value);
            }
            out.push(Value::Object(obj));
        }
        Ok(out)
    }

    // ---------- status.md 单向投影：库 → 文件，绝不反向 ----------

    fn main_workspace(&self, project_id: &str) -> TResult<Option<String>> {
        Ok(self
            .db
            .query_row(
                "SELECT path FROM t2_workspaces WHERE project_id=?
                 ORDER BY CASE role WHEN 'main' THEN 0 ELSE 1 END, path LIMIT 1",
                [project_id],
                |r| r.get::<_, String>(0),
            )
            .optional()?)
    }

    fn status_doc_path(&self, project_id: &str) -> TResult<Option<std::path::PathBuf>> {
        let ws = match self.main_workspace(project_id)? {
            Some(w) => w,
            None => return Ok(None),
        };
        let native = if cfg!(windows) { ws.replace('/', "\\") } else { ws };
        Ok(Some(
            std::path::Path::new(&native)
                .join(STATUS_DOC_DIR)
                .join(STATUS_DOC_NAME),
        ))
    }

    /// 渲染文档：**只读库**，不读任何文件。返回 (完整文本, 正文字符哈希)。
    fn render_status_doc(&self, project_id: &str) -> TResult<(String, String)> {
        let (name, _status): (String, String) = self.db.query_row(
            "SELECT name,status FROM t2_projects WHERE id=?",
            [project_id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        let all = self.list_tasks(json!({ "project_id": project_id }))?;
        let tasks = all["tasks"].as_array().cloned().unwrap_or_default();

        let mut logs: Vec<(String, String, String, String)> = Vec::new();
        {
            let mut st = self.db.prepare(
                "SELECT at,actor,summary,next_after FROM t2_logs
                 WHERE project_id=? ORDER BY at DESC LIMIT 10",
            )?;
            let rows = st.query_map([project_id], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
            })?;
            for row in rows {
                logs.push(row?);
            }
        }

        let mut body = String::new();
        body.push_str(&format!("# {name} · 项目状态\n\n"));
        body.push_str(
            "> 这份文件由任务中心生成。**状态以任务库为准**，这里只读；\n\
             > 要改状态请让 AI 调用 `task_log`，或在界面里记录。手改这里的内容不会回流。\n\n",
        );
        body.push_str(&format!("项目：`{project_id}`\n\n"));

        let live: Vec<&Value> = tasks.iter().filter(|t| {
            let s = t["state"].as_str().unwrap_or("");
            s != "done" && s != "abandoned"
        }).collect();
        // 做完和放弃是两件事：一份给 AI 读的状态文档里更不能混。
        let finished: Vec<&Value> = tasks
            .iter()
            .filter(|t| t["state"].as_str() == Some("done"))
            .collect();
        let dropped: Vec<&Value> = tasks
            .iter()
            .filter(|t| t["state"].as_str() == Some("abandoned"))
            .collect();

        body.push_str(&format!("## 在跑（{}）\n\n", live.len()));
        if live.is_empty() {
            body.push_str("_没有进行中的任务。_\n\n");
        }
        for t in &live {
            let state = t["state"].as_str().unwrap_or("?");
            let blockers = t["blockers"].as_array().cloned().unwrap_or_default();
            body.push_str(&format!(
                "- **{}** — `{}` · {} · v{}\n",
                t["title"].as_str().unwrap_or("?"),
                state,
                t["stage"].as_str().unwrap_or("-"),
                t["version"].as_i64().unwrap_or(0)
            ));
            let goal = t["goal"].as_str().unwrap_or("");
            if !goal.is_empty() {
                body.push_str(&format!("  - 目标：{goal}\n"));
            }
            let next = t["next_step"].as_str().unwrap_or("");
            body.push_str(&format!(
                "  - 下一步：{}\n",
                if next.is_empty() { "未记录" } else { next }
            ));
            for b in &blockers {
                body.push_str(&format!("  - 卡在：{}\n", b.as_str().unwrap_or("")));
            }
            let crit = t["done_criteria"].as_array().cloned().unwrap_or_default();
            if !crit.is_empty() {
                let checked = crit
                    .iter()
                    .filter(|c| c["done"].as_bool().unwrap_or(false))
                    .count();
                body.push_str(&format!("  - 完成条件：{checked}/{}\n", crit.len()));
            }
            body.push('\n');
        }

        if !finished.is_empty() {
            body.push_str(&format!("## 已完成（{}）\n\n", finished.len()));
            for t in &finished {
                body.push_str(&format!("- {}\n", t["title"].as_str().unwrap_or("?")));
            }
            body.push('\n');
        }
        if !dropped.is_empty() {
            body.push_str(&format!("## 已放弃（{}）\n\n", dropped.len()));
            body.push_str("_这些没有做完，是不做了——不要当成已完成。_\n\n");
            for t in &dropped {
                body.push_str(&format!("- {}\n", t["title"].as_str().unwrap_or("?")));
            }
            body.push('\n');
        }

        // 还没被写回的会话：改了工作区却没留记录。补一条日志它就不再出现——
        // 所以这份文档不会拿"历史缺口"去吓后来读它的 AI。
        let open_gaps = self.standing_gaps(project_id, 10)?;
        if !open_gaps.is_empty() {
            body.push_str(&format!("## 未写回的会话（{}）\n\n", open_gaps.len()));
            body.push_str("_这些会话改了工作区却没有记录。补一条 `task_log` 之后就自动从这份文档里消失。_\n\n");
            for (at, host, reason) in &open_gaps {
                body.push_str(&format!(
                    "- `{at}` **{host}**：{}\n",
                    if reason.is_empty() { "改了工作区，没有写入任何记录" } else { reason }
                ));
            }
            body.push('\n');
        }

        body.push_str("## 最近记录\n\n");
        if logs.is_empty() {
            body.push_str("_还没有任何记录。_\n");
        }
        for (at, actor, summary, next) in &logs {
            body.push_str(&format!("- `{}` **{}**：{}", at, actor, summary));
            if !next.is_empty() {
                body.push_str(&format!("（下一步：{}）", next));
            }
            body.push('\n');
        }

        let hash = sha256_hex(&body);
        // 时间只放头部：正文必须只由库里的内容决定，否则每次重算哈希都不一样，
        // "文档是否过期"就永远判成过期。
        let full = format!(
            "<!-- generated by task-center v2 · at: {} · body-sha256: {hash} -->\n{body}",
            now()
        );
        Ok((full, hash))
    }

    /// 把当前状态写成 `status.md`。**已经被人改过的文件绝不覆盖**，只写 `.new`。
    fn export_doc(&mut self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        self.project_exists(&project_id)?;
        let dry = body["dry_run"].as_bool().unwrap_or(false);
        let path = self.status_doc_path(&project_id)?.ok_or_else(|| {
            ApiError(400, "this project has no workspace; bind a folder before exporting".into())
        })?;
        let (full, hash) = self.render_status_doc(&project_id)?;

        let existing = std::fs::read_to_string(&path).ok();
        let mut status = "created";
        let mut note = "";
        if let Some(ref old) = existing {
            let (header, old_body) = split_status_doc(old);
            let edited = header
                .and_then(header_hash)
                .map(|h| h != sha256_hex(old_body))
                .unwrap_or(true); // 没有头（不是我们生成的）也按"人写的"处理
            if edited {
                status = "edited";
                note = "文件被改过或是别处写的，没有覆盖；新内容写到 .new";
            } else if old_body == split_status_doc(&full).1 {
                // 只比正文：头部的时间戳每次都会变，不该让"有没有变化"取决于它
                status = "unchanged";
            } else {
                status = "updated";
            }
        }
        let target = if status == "edited" {
            path.with_file_name(format!("{STATUS_DOC_NAME}.new"))
        } else {
            path.clone()
        };
        if !dry && status != "unchanged" {
            if let Some(parent) = path.parent() {
                std::fs::create_dir_all(parent)
                    .map_err(|e| ApiError(500, format!("cannot create {}: {e}", parent.display())))?;
            }
            write_atomic(&target, &full)
                .map_err(|e| ApiError(500, format!("cannot write {}: {e}", target.display())))?;
        }
        Ok(json!({
            "status": status, "dry_run": dry, "note": note,
            "file": target.display().to_string(), "sha256": hash
        }))
    }

    /// 文档是否过期：既能发现"文档被人改过"，也能发现"库里比文档新"。
    fn doc_drift(&self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        self.project_exists(&project_id)?;
        let path = self.status_doc_path(&project_id)?.ok_or_else(|| {
            ApiError(400, "this project has no workspace; nothing to compare".into())
        })?;
        let (_, fresh_hash) = self.render_status_doc(&project_id)?;
        let text = match std::fs::read_to_string(&path) {
            Ok(t) => t,
            Err(_) => {
                return Ok(json!({
                    "status": "missing", "file": path.display().to_string(),
                    "so": "文档还没生成过，或已被删除；以任务库为准"
                }))
            }
        };
        let (header, doc_body) = split_status_doc(&text);
        let doc_hash = sha256_hex(doc_body);
        let declared = header.and_then(header_hash).unwrap_or("").to_string();
        let edited = declared != doc_hash;
        let stale = doc_hash != fresh_hash;
        Ok(json!({
            "status": if edited { "edited" } else if stale { "stale" } else { "clean" },
            "file": path.display().to_string(),
            "declared_sha256": declared,
            "actual_sha256": doc_hash,
            "fresh_sha256": fresh_hash,
            "so": if edited {
                "文档被手改过，它的内容不是状态；请以 task_resolve / 界面为准"
            } else if stale {
                "库里有新进展，这份文档是旧的；重新导出即可"
            } else {
                "文档与库一致"
            }
        }))
    }

    /// 记一笔"我们往这个工作区写了什么"。撤销时要靠它判断文件后来有没有被人改过。
    /// 只更新指纹与时间：文件是我们改的，但"原始内容"要保留最早那份。
    fn touch_workspace_file(&self, project_id: &str, workspace: &str, file: &str, sha256: &str) -> TResult<()> {
        self.db.execute(
            "UPDATE t2_workspace_files SET sha256=?, written_at=?, removed_at=NULL
             WHERE project_id=? AND path=? AND file=?",
            params![sha256, now(), project_id, workspace, file],
        )?;
        Ok(())
    }

    fn record_workspace_file(
        &self,
        project_id: &str,
        workspace: &str,
        file: &str,
        mode: &str,
        sha256: &str,
        previous: Option<&str>,
    ) -> TResult<()> {
        self.db.execute(
            "INSERT INTO t2_workspace_files(project_id,path,file,mode,sha256,previous_content,written_at,removed_at)
             VALUES(?,?,?,?,?,?,?,NULL)
             ON CONFLICT(project_id,path,file) DO UPDATE SET
               mode=excluded.mode, sha256=excluded.sha256,
               previous_content=excluded.previous_content,
               written_at=excluded.written_at, removed_at=NULL",
            params![project_id, workspace, file, mode, sha256, previous, now()],
        )?;
        Ok(())
    }

    /// 接入状态：只看主工作区里那几个文件在不在、是不是我们写的。
    /// 界面用它把"已经做过的事"标成完成，而不是一直劝人再做一遍。
    fn adoption_status(&self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        self.project_exists(&project_id)?;
        let ws = match self.main_workspace(&project_id)? {
            Some(w) => w,
            None => return Ok(json!({"adopted": false, "doc": false, "files": [], "reason": "这个项目还没有工作区"})),
        };
        let native = if cfg!(windows) { ws.replace('/', "\\") } else { ws.clone() };
        let dir = Path::new(&native);
        if !dir.is_dir() {
            return Ok(json!({"adopted": false, "doc": false, "files": [], "reason": "工作区目录不存在或读不到"}));
        }
        let mut files = Vec::new();
        for name in ["AGENTS.md", "CLAUDE.md"] {
            let text = std::fs::read_to_string(dir.join(name)).ok();
            files.push(json!({
                "file": name,
                "exists": text.is_some(),
                "ours": text.as_deref().map(|t| t.contains(ADOPT_MARKER_BEGIN)).unwrap_or(false),
            }));
        }
        let mcp = std::fs::read_to_string(dir.join(".mcp.json")).ok();
        files.push(json!({
            "file": ".mcp.json",
            "exists": mcp.is_some(),
            "ours": mcp.as_deref().map(|t| t.contains("taskcenter")).unwrap_or(false),
        }));
        let adopted = files.iter().any(|f| f["ours"] == json!(true));
        let doc = dir.join(STATUS_DOC_DIR).join(STATUS_DOC_NAME).exists();
        Ok(json!({ "project_id": project_id, "workspace": ws, "adopted": adopted, "doc": doc, "files": files }))
    }

    /// 撤销 `adopt` 写过的东西。**指纹变了就不动**：文件在被接入之后被人改过，
    /// 那它现在是人的内容，不该被工具删掉。
    fn unadopt(&mut self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        self.project_exists(&project_id)?;
        let dry = body["dry_run"].as_bool().unwrap_or(false);
        let rows: Vec<(String, String, String, String, Option<String>)> = {
            let mut st = self.db.prepare(
                "SELECT path,file,mode,sha256,previous_content FROM t2_workspace_files
                 WHERE project_id=? AND removed_at IS NULL ORDER BY path,file",
            )?;
            let it = st.query_map([&project_id], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
            })?;
            it.collect::<Result<Vec<_>, _>>()?
        };
        if rows.is_empty() {
            return Ok(json!({
                "project_id": project_id, "dry_run": dry, "actions": [],
                "note": "这个项目没有可撤销的接入记录"
            }));
        }

        let mut actions = Vec::new();
        for (ws, file, mode, recorded, previous) in rows {
            let native = if cfg!(windows) { ws.replace('/', "\\") } else { ws.clone() };
            let path = std::path::Path::new(&native).join(&file);
            let current = std::fs::read_to_string(&path).ok();
            match current {
                None => actions.push(json!({
                    "workspace": ws, "file": file, "status": "gone",
                    "reason": "文件已经不在了，没什么可撤的"
                })),
                Some(text) if sha256_hex(&text) != recorded => {
                    // 记一笔"已了结"：这个文件现在是人的内容，以后撤销都不再碰它，
                    // 否则同一份文件每点一次都要重复解释一遍。
                    if !dry {
                        self.db.execute(
                            "UPDATE t2_workspace_files SET removed_at=? WHERE project_id=? AND path=? AND file=?",
                            params![now(), project_id, ws, file],
                        )?;
                    }
                    actions.push(json!({
                        "workspace": ws, "file": file, "status": "skipped",
                        "reason": "接入之后这个文件被改过，现在是你的内容；不替你删"
                    }))
                }
                Some(_) => {
                    if !dry {
                        let result = if mode == "appended" {
                            match previous {
                                Some(ref prev) => write_atomic(&path, prev),
                                None => std::fs::remove_file(&path),
                            }
                        } else {
                            std::fs::remove_file(&path)
                        };
                        if let Err(e) = result {
                            actions.push(json!({
                                "workspace": ws, "file": file, "status": "failed",
                                "reason": e.to_string()
                            }));
                            continue;
                        }
                        self.db.execute(
                            "UPDATE t2_workspace_files SET removed_at=? WHERE project_id=? AND path=? AND file=?",
                            params![now(), project_id, ws, file],
                        )?;
                    }
                    actions.push(json!({
                        "workspace": ws, "file": file,
                        "status": if mode == "appended" { "restored" } else { "deleted" },
                        "reason": if mode == "appended" { "已恢复接入前的内容" } else { "已删除我们新建的文件" }
                    }));
                }
            }
        }
        Ok(json!({ "project_id": project_id, "dry_run": dry, "actions": actions }))
    }

    // ---------- 会话观测：谁开了、干了没写、什么时候断的 ----------

    /// 目录 → 项目：最长工作区前缀胜出，只在路径分隔符边界比较。
    /// `/resolve` 与 session_open 共用这份实现(以前各写一份,改一处忘另一处就会漂移)。
    /// 返回 `(project_id, 归一后的工作区路径, 项目名)`；没有匹配返回 None，不猜。
    fn workspace_match(&self, directory: &str) -> TResult<Option<(String, String, String)>> {
        let target = normalized_directory(directory);
        if target.is_empty() {
            return Ok(None);
        }
        let mut st = self.db.prepare(
            "SELECT w.project_id,w.path,p.name FROM t2_workspaces w
             JOIN t2_projects p ON p.id=w.project_id",
        )?;
        let rows = st.query_map([], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get::<_, String>(2)?))
        })?;
        let mut best: Option<(String, String, String)> = None;
        for row in rows {
            let (project_id, ws, name) = row?;
            // 库里的 path 与传进来的 cwd 都走同一个归一:带 `\\?\` 前缀的存量绑定也要能认出来。
            let ws = normalized_directory(&ws);
            let inside = target == ws || target.starts_with(&format!("{ws}/"));
            if inside && best.as_ref().map_or(true, |b| ws.len() > b.1.len()) {
                best = Some((project_id, ws, name));
            }
        }
        Ok(best)
    }

    /// 宿主开会话时调一次。**只记录，不判断**：判断留给 close。
    fn session_open(&mut self, body: Value) -> TResult<Value> {
        let session_id = required_text(&body, "session_id")?;
        let host = text(&body, "host");
        let cwd = text(&body, "cwd");
        let resolved = self.workspace_match(&cwd)?;
        let stamp = now();
        let (pid, name, ws) = match &resolved {
            Some((p, w, n)) => (Some(p.clone()), Some(n.clone()), Some(w.clone())),
            None => (None, None, None),
        };
        self.db.execute(
            "INSERT INTO t2_sessions(id,host,project_id,workspace,started_at,last_seen_at)
             VALUES(?,?,?,?,?,?)
             ON CONFLICT(id) DO UPDATE SET last_seen_at=excluded.last_seen_at",
            params![session_id, host, pid, ws, stamp, stamp],
        )?;
        Ok(json!({
            "session_id": session_id,
            "project_id": pid,
            "name": name,
            "workspace": ws,
            "started_at": stamp,
            "so": if resolved.is_some() {
                "已记录会话所属项目"
            } else {
                "这个目录不属于任何项目；未匹配时不猜项目"
            }
        }))
    }

    /// 宿主结束会话时调一次。服务端自己核对两件事：
    /// 这次会话期间该项目**有没有新日志**、工作区**有没有文件变化**。
    /// 有变化却没有日志 → 记一条 `gap`，界面据此显示"有产出无记录"。
    fn session_close(&mut self, body: Value) -> TResult<Value> {
        let session_id = required_text(&body, "session_id")?;
        let row = self
            .db
            .query_row(
                "SELECT host,project_id,workspace,started_at,closed_at FROM t2_sessions WHERE id=?",
                [&session_id],
                |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, Option<String>>(1)?,
                        r.get::<_, Option<String>>(2)?,
                        r.get::<_, String>(3)?,
                        r.get::<_, Option<String>>(4)?,
                    ))
                },
            )
            .optional()?;
        let (host, project_id, workspace, started_at, closed_at) = match row {
            Some(r) => r,
            None => {
                return Ok(json!({
                    "session_id": session_id, "status": "unknown",
                    "so": "这个会话没有登记过（宿主没发 open，或服务换了库）；不替它编记录"
                }))
            }
        };
        if closed_at.is_some() {
            return Ok(json!({
                "session_id": session_id, "status": "already_closed",
                "so": "这次会话已经结过账，不重复记"
            }));
        }

        let pid = project_id.clone().unwrap_or_default();
        let logs: i64 = if pid.is_empty() {
            0
        } else {
            self.db.query_row(
                "SELECT COUNT(*) FROM t2_logs WHERE project_id=? AND at>=?",
                params![pid, started_at],
                |r| r.get(0),
            )?
        };
        let state = match workspace.as_deref() {
            Some(ws) if !ws.is_empty() => workspace_state(ws),
            _ => json!({"available": false, "reason": "这个会话没有绑定工作区"}),
        };
        let touched = state["newest_file_at"]
            .as_str()
            .and_then(|t| chrono::DateTime::parse_from_rfc3339(t).ok())
            .zip(chrono::DateTime::parse_from_rfc3339(&started_at).ok())
            .map(|(newest, start)| newest > start)
            .unwrap_or(false);

        let gap = touched && logs == 0;
        let reason = if gap {
            Some("这次会话改动了工作区，但没有写入任何记录")
        } else if !state["available"].as_bool().unwrap_or(false) {
            Some("工作区不可读，无法判断有没有产出")
        } else {
            None
        };
        self.db.execute(
            "UPDATE t2_sessions SET closed_at=?, last_seen_at=?, gap=?, gap_reason=? WHERE id=?",
            params![now(), now(), gap as i64, reason, session_id],
        )?;
        Ok(json!({
            "session_id": session_id,
            "status": "closed",
            "host": host,
            "project_id": project_id,
            "logs_during_session": logs,
            "workspace": state,
            "touched": touched,
            "gap": gap,
            "so": match reason {
                Some(r) => r,
                None if logs > 0 => "这次会话有记录，不缺",
                None => "没有产出也没有记录，不算缺口",
            }
        }))
    }

    /// 界面用来判断"这个项目有产出却没记录"：最近 200 个会话，外加**仍然成立**的缺口
    /// （会话记的缺口晚于该项目最后一条日志；之后补了日志就不再算缺口）。
    fn activity(&self) -> TResult<Value> {
        let mut sessions: Vec<Value> = Vec::new();
        {
            let mut st = self.db.prepare(
                "SELECT id,host,project_id,workspace,started_at,last_seen_at,closed_at,gap,gap_reason,
                        CASE WHEN closed_at IS NULL THEN NULL
                             ELSE (SELECT COUNT(*) FROM t2_logs l
                                   WHERE l.project_id=t2_sessions.project_id AND l.at>t2_sessions.closed_at)
                        END AS logs_after
                 FROM t2_sessions ORDER BY started_at DESC LIMIT 200",
            )?;
            let rows = st.query_map([], |r| {
                Ok(json!({
                    "id": r.get::<_, String>(0)?,
                    "host": r.get::<_, String>(1)?,
                    "project_id": r.get::<_, Option<String>>(2)?,
                    "workspace": r.get::<_, Option<String>>(3)?,
                    "started_at": r.get::<_, String>(4)?,
                    "last_seen_at": r.get::<_, String>(5)?,
                    "closed_at": r.get::<_, Option<String>>(6)?,
                    "gap": r.get::<_, i64>(7)? != 0,
                    "gap_reason": r.get::<_, Option<String>>(8)?,
                    // 之后的日志条数。**不是"这次会话被写回了"**——日志没有会话 id，
                    // 无法归因；只能如实说"之后这个项目又有了几条记录"。
                    "logs_after": r.get::<_, Option<i64>>(9)?,
                }))
            })?;
            for row in rows {
                sessions.push(row?);
            }
        }
        let mut gaps: Vec<Value> = Vec::new();
        for s in &sessions {
            if !s["gap"].as_bool().unwrap_or(false) {
                continue;
            }
            let pid = s["project_id"].as_str().unwrap_or("");
            if pid.is_empty() {
                continue;
            }
            let closed = s["closed_at"].as_str().unwrap_or("");
            let last_log: Option<String> = self
                .db
                .query_row(
                    "SELECT MAX(at) FROM t2_logs WHERE project_id=?",
                    [pid],
                    |r| r.get::<_, Option<String>>(0),
                )
                .optional()?
                .flatten();
            // 之后补了日志，缺口就不成立了。
            if last_log.as_deref().map_or(true, |l| closed > l) {
                gaps.push(json!({
                    "project_id": pid,
                    "at": closed,
                    "host": s["host"],
                    "reason": s["gap_reason"]
                }));
            }
        }
        Ok(json!({ "sessions": sessions, "gaps": gaps }))
    }

    /// 改项目名。名字是唯一键，撞了就 409——和新建项目用同一句话，界面用同一条规则翻译。
    fn rename_project(&mut self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        self.project_exists(&project_id)?;
        let name = text(&body, "name").trim().to_string();
        if name.is_empty() {
            return Err(ApiError(400, "name is required".into()));
        }
        if let Some(existing) = self
            .db
            .query_row(
                "SELECT id FROM t2_projects WHERE name=? AND id<>?",
                params![name, project_id],
                |r| r.get::<_, String>(0),
            )
            .optional()?
        {
            return Err(ApiError(
                409,
                format!("project name {name:?} already exists as {existing}"),
            ));
        }
        self.db
            .execute("UPDATE t2_projects SET name=? WHERE id=?", params![name, project_id])?;
        Ok(json!({ "project_id": project_id, "name": name }))
    }

    /// 归档是**可逆**的收拾方式：不改任何记录，只是让它在走廊上默认不出现。
    /// 真正想删掉的，走 `remove_project`（要求显式 confirm）。
    fn set_project_status(&mut self, body: Value, status: &str) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        self.project_exists(&project_id)?;
        self.db.execute(
            "UPDATE t2_projects SET status=? WHERE id=?",
            params![status, project_id],
        )?;
        Ok(json!({ "project_id": project_id, "status": status }))
    }

    /// 删项目会连任务、日志、会话一起删——不可撤销，所以要求调用方明确写 confirm=DELETE。
    /// 没有回收站是有意的：假装能撤销比说清楚不能撤销更危险。
    fn remove_project(&mut self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        self.project_exists(&project_id)?;
        if text(&body, "confirm") != "DELETE" {
            return Err(ApiError(
                400,
                "refusing to delete: pass confirm=DELETE. This removes the project, its tasks, logs and sessions for good"
                    .into(),
            ));
        }
        let tx = self
            .db
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
        let mut removed = serde_json::Map::new();
        for table in [
            "t2_logs",
            "t2_tasks",
            "t2_workspaces",
            "t2_sessions",
            "t2_workspace_files",
        ] {
            let n = tx.execute(&format!("DELETE FROM {table} WHERE project_id=?"), [&project_id])?;
            removed.insert(table.to_string(), json!(n));
        }
        tx.execute("DELETE FROM t2_projects WHERE id=?", [&project_id])?;
        tx.commit()?;
        Ok(json!({ "project_id": project_id, "status": "removed", "removed": removed }))
    }

    /// 体检：一套判断，CLI 与界面共用。`level` 只有三档：ok / warn / fail，
    /// 只有 fail 会让人用不成；warn 影响的是"看不看得见"，不是能不能用。
    fn doctor(&self) -> TResult<Value> {
        let mut checks: Vec<Value> = Vec::new();

        // 数据目录：界面、MCP、CLI 必须是同一个库，否则界面看一个、AI 写另一个。
        // 这条检查就是为那类"两边都对，但互相看不见"的问题准备的。
        match crate::service_discovery::default_managed_dir() {
            Some(def) => {
                let mine = self.path.parent().map(|p| p.to_path_buf());
                match mine {
                    Some(mine) if same_dir(&mine, &def) => checks.push(json!({
                        "key": "data_dir", "level": "ok", "label": "数据目录",
                        "detail": format!("用的是默认库 {}", tidy_path(&def)),
                        "fix": Value::Null
                    })),
                    Some(mine) => checks.push(json!({
                        "key": "data_dir", "level": "warn", "label": "数据目录",
                        "detail": format!("服务用的是 {}，启动器 / MCP 的默认是 {}", tidy_path(&mine), tidy_path(&def)),
                        "fix": "用自定义目录时两边都要指过去：启动器加 -DataDir，MCP / CLI 设 GM_SERVICE_DIR；否则界面和 AI 会各写各的"
                    })),
                    None => checks.push(json!({
                        "key": "data_dir", "level": "warn", "label": "数据目录",
                        "detail": "这个库没有对应的目录，无法和默认值比较", "fix": Value::Null
                    })),
                }
            }
            None => checks.push(json!({
                "key": "data_dir", "level": "warn", "label": "数据目录",
                "detail": "取不到 LOCALAPPDATA，无法比较默认目录", "fix": Value::Null
            })),
        }

        // 任务库
        let projects: i64 = self.db.query_row("SELECT COUNT(*) FROM t2_projects", [], |r| r.get(0))?;
        let tasks: i64 = self.db.query_row("SELECT COUNT(*) FROM t2_tasks", [], |r| r.get(0))?;
        let logs: i64 = self.db.query_row("SELECT COUNT(*) FROM t2_logs", [], |r| r.get(0))?;
        checks.push(json!({
            "key": "store", "level": "ok", "label": "任务库",
            "detail": format!("{projects} 个项目 / {tasks} 个任务 / {logs} 条记录"),
            "fix": Value::Null
        }));

        // hook 脚本
        let hook_path = std::env::current_exe()
            .ok()
            .and_then(|p| {
                p.parent()
                    .and_then(|d| d.parent())
                    .and_then(|d| d.parent())
                    .and_then(|d| d.parent())
                    .map(|root| root.join("scripts").join("host-hook.ps1"))
            });
        match &hook_path {
            Some(p) if p.is_file() => checks.push(json!({
                "key": "hook_script", "level": "ok", "label": "hook 脚本",
                "detail": p.display().to_string(), "fix": Value::Null
            })),
            Some(p) => checks.push(json!({
                "key": "hook_script", "level": "fail", "label": "hook 脚本",
                "detail": format!("路径不存在：{}", p.display()),
                "fix": "从仓库根目录运行服务，或把 scripts/host-hook.ps1 放回去"
            })),
            None => checks.push(json!({
                "key": "hook_script", "level": "warn", "label": "hook 脚本",
                "detail": "推不出脚本位置（不是从仓库运行的构建）",
                "fix": "从仓库的 target/debug 运行服务，或用界面里给出的命令手工配置"
            })),
        }

        // 宿主配置里有没有引用它（只读）
        let settings = std::env::var("GM_CLAUDE_SETTINGS")
            .ok()
            .map(std::path::PathBuf::from)
            .or_else(|| {
                std::env::var("USERPROFILE")
                    .ok()
                    .map(|h| std::path::PathBuf::from(h).join(".claude").join("settings.json"))
            });
        match settings.as_ref().and_then(|p| std::fs::read_to_string(p).ok()) {
            Some(text) if text.contains("host-hook.ps1") => checks.push(json!({
                "key": "hook_config", "level": "ok", "label": "hook 已配置",
                "detail": "宿主配置里引用了 host-hook.ps1", "fix": Value::Null
            })),
            Some(_) => checks.push(json!({
                "key": "hook_config", "level": "warn", "label": "hook 未配置",
                "detail": "宿主配置里没有 host-hook.ps1 —— 界面无法判断「有产出没记录」",
                "fix": "一条命令：scripts\\install-hook.ps1 -Apply（不加 -Apply 只预览）；也可以设置页点「复制 hook 配置」自己合并"
            })),
            None => checks.push(json!({
                "key": "hook_config", "level": "warn", "label": "hook 未配置",
                "detail": "读不到 ~/.claude/settings.json（没有这个宿主就不用管）",
                "fix": "设置页点「复制 hook 配置」；其它宿主见 docs/design/TASK_CENTER_HOSTS.md"
            })),
        }

        // 会话观测
        let sessions: i64 = self.db.query_row("SELECT COUNT(*) FROM t2_sessions", [], |r| r.get(0))?;
        let gaps = self.all_standing_gaps()?;
        checks.push(if sessions == 0 {
            json!({
                "key": "observation", "level": "warn", "label": "会话观测",
                "detail": "还没有登记过任何会话（hook 没接过）",
                "fix": "接上 hook 之后，改了工作区却没记录的会话会被标出来"
            })
        } else if gaps > 0 {
            json!({
                "key": "observation", "level": "warn", "label": "会话观测",
                "detail": format!("登记过 {sessions} 次会话，其中 {gaps} 个缺口仍然成立"),
                "fix": "补一条 task_log 缺口就不再成立"
            })
        } else {
            json!({
                "key": "observation", "level": "ok", "label": "会话观测",
                "detail": format!("登记过 {sessions} 次会话，没有仍然成立的缺口"),
                "fix": Value::Null
            })
        });

        // 项目接入
        let mut st = self
            .db
            .prepare("SELECT DISTINCT project_id FROM t2_workspaces LIMIT 30")?;
        let with_ws: Vec<String> = st
            .query_map([], |r| r.get::<_, String>(0))?
            .collect::<Result<_, _>>()?;
        let mut adopted = 0;
        for pid in &with_ws {
            let body = json!({ "project_id": pid });
            if let Ok(a) = self.adoption_status(body) {
                if a["adopted"] == json!(true) {
                    adopted += 1;
                }
            }
        }
        checks.push(if with_ws.is_empty() {
            json!({
                "key": "adoption", "level": "warn", "label": "项目接入",
                "detail": "还没有绑定工作区的项目",
                "fix": "＋项目 → 从文件夹导入"
            })
        } else if adopted == 0 {
            json!({
                "key": "adoption", "level": "warn", "label": "项目接入",
                "detail": format!("{} 个有工作区的项目，没有一个接入过（AI 不会主动写回）", with_ws.len()),
                "fix": "一次做完：graph-memory-cli task adopt --all --dry-run（先看预览），确认后去掉 --dry-run；只想接一个就在那个项目页点「接入」。"
            })
        } else {
            json!({
                "key": "adoption", "level": "ok", "label": "项目接入",
                "detail": format!("{} 个项目里 {adopted} 个已接入", with_ws.len()),
                "fix": Value::Null
            })
        });

        let failed = checks.iter().filter(|c| c["level"] == json!("fail")).count();
        Ok(json!({ "ok": failed == 0, "checks": checks }))
    }

    fn all_standing_gaps(&self) -> TResult<i64> {
        Ok(self.db.query_row(
            "SELECT COUNT(*) FROM t2_sessions s
             WHERE s.gap=1 AND s.closed_at IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM t2_logs l
                               WHERE l.project_id=s.project_id AND l.at>s.closed_at)",
            [],
            |r| r.get(0),
        )?)
    }

    /// 从一个文件夹建项目：`路径 → 项目`，**幂等**。同一个文件夹导两次返回同一个项目，
    /// 不会造出两个。`dry_run` 只回答"会发生什么"，不写任何东西。
    ///
    /// 三种非创建结果都是有意的：`reused`（这文件夹已经属于某项目）、
    /// `needs_confirm`（重名，或这文件夹里已经躺着别的项目），让人决定而不是替人决定。
    fn import_folder(&mut self, body: Value) -> TResult<Value> {
        let raw = text(&body, "path");
        if raw.trim().is_empty() {
            return Err(ApiError(400, "path is required: which folder do you want to import?".into()));
        }
        let dry = body["dry_run"].as_bool().unwrap_or(false);
        let native = if cfg!(windows) { raw.replace('/', "\\") } else { raw.clone() };
        let dir = std::path::PathBuf::from(&native);
        if !dir.is_dir() {
            return Err(ApiError(400, format!("not a folder: {raw}")));
        }
        let path = normalized_directory(&raw);

        // 1) 已经是某个项目的工作区 → 复用，不新建
        if let Some((pid, pname)) = self
            .db
            .query_row(
                "SELECT w.project_id,p.name FROM t2_workspaces w
                 JOIN t2_projects p ON p.id=w.project_id WHERE w.path=?",
                [&path],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()?
        {
            return Ok(json!({"status":"reused","project_id":pid,"name":pname,"path":path,"dry_run":dry}));
        }

        // 2) 名字：默认取目录名
        let name = {
            let given = text(&body, "name");
            if !given.trim().is_empty() {
                given.trim().to_string()
            } else {
                dir.file_name()
                    .and_then(|s| s.to_str())
                    .unwrap_or("untitled")
                    .to_string()
            }
        };
        if let Some(existing) = self
            .db
            .query_row("SELECT id FROM t2_projects WHERE name=?", [&name], |r| r.get::<_, String>(0))
            .optional()?
        {
            return Ok(json!({
                "status":"needs_confirm", "dry_run":dry, "path":path, "name":name,
                "reason": format!("已经有一个叫「{name}」的项目"),
                "conflicting_project_id": existing
            }));
        }

        // 3) 重叠：这个文件夹底下的目录已经被别的项目占着，导进去会形成包含关系
        let prefix = format!("{path}/");
        let overlapping: Vec<Value> = {
            let mut st = self.db.prepare(
                "SELECT w.path,p.name FROM t2_workspaces w JOIN t2_projects p ON p.id=w.project_id
                 WHERE w.path LIKE ? ESCAPE '\\'",
            )?;
            let like = format!("{}%", prefix.replace('%', "\\%").replace('_', "\\_"));
            let rows = st.query_map([like], |r| {
                Ok(json!({"path": r.get::<_, String>(0)?, "project": r.get::<_, String>(1)?}))
            })?;
            rows.collect::<Result<Vec<_>, _>>()?
        };
        if !overlapping.is_empty() {
            return Ok(json!({
                "status":"needs_confirm", "dry_run":dry, "path":path, "name":name,
                "reason":"这个文件夹里已经有别的项目的工作区",
                "overlapping": overlapping
            }));
        }

        if dry {
            return Ok(json!({"status":"would_create","dry_run":true,"path":path,"name":name}));
        }
        let project = self.create_project(json!({
            "name": name,
            "workspaces": [{"path": path, "role": "main"}]
        }))?;
        Ok(json!({
            "status":"created", "dry_run":false,
            "project_id": project["id"], "name": project["name"], "path": path
        }))
    }

    fn create_project(&mut self, body: Value) -> TResult<Value> {
        let name = required_text(&body, "name")?;
        if let Some(existing) = self
            .db
            .query_row("SELECT id FROM t2_projects WHERE name=?", [&name], |r| {
                r.get::<_, String>(0)
            })
            .optional()?
        {
            return Err(ApiError(
                409,
                format!("project name {name:?} already exists as {existing}"),
            ));
        }
        let id = short_id("p");
        self.db.execute(
            "INSERT INTO t2_projects(id,name,status,created_at) VALUES(?,?,'active',?)",
            params![id, name, now()],
        )?;
        let mut bound = Vec::new();
        if let Some(items) = body["workspaces"].as_array() {
            for item in items {
                let path = normalized_directory(item["path"].as_str().unwrap_or(""));
                if path.is_empty() {
                    return Err(ApiError(400, "workspace path must not be blank".into()));
                }
                let role = item["role"].as_str().unwrap_or("main").trim().to_string();
                self.bind_path(&id, &path, if role.is_empty() { "main" } else { &role })?;
                bound.push(path);
            }
        }
        Ok(json!({ "id": id, "name": name, "workspaces": bound }))
    }

    /// 把"接入文件"落到项目的每个工作区：给 Claude Code 用 `CLAUDE.md` + `.mcp.json`，
    /// 给 Codex 用 `AGENTS.md`。
    ///
    /// 三条硬规则：**只追加不覆盖**（已有文件追加带标记的一段、重复运行检测标记即跳过）、
    /// **`.mcp.json` 已存在就不动**（合并 JSON 的风险大于收益，改为让用户自己合）、
    /// **`dry_run` 只报告不写盘**。
    fn adopt(&self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        self.project_exists(&project_id)?;
        let api_url = text(&body, "api_url");
        if api_url.is_empty() {
            return Err(ApiError(
                400,
                "api_url is required: the caller knows which service it is talking to".into(),
            ));
        }
        let dry_run = body["dry_run"].as_bool().unwrap_or(false);
        let mcp_path = std::env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(|d| d.join("mcp_server.exe")))
            .filter(|p| p.exists())
            .map(|p| p.display().to_string());

        let mut st = self.db.prepare(
            "SELECT path FROM t2_workspaces WHERE project_id=?
             ORDER BY CASE role WHEN 'main' THEN 0 ELSE 1 END, path",
        )?;
        let workspaces: Vec<String> = st
            .query_map([&project_id], |r| r.get::<_, String>(0))?
            .collect::<Result<_, _>>()?;
        if workspaces.is_empty() {
            return Err(ApiError(
                400,
                "this project has no workspace; bind a folder before adopting it".into(),
            ));
        }

        let mut actions = Vec::new();
        for ws in workspaces {
            let native = if cfg!(windows) {
                ws.replace('/', "\\")
            } else {
                ws.clone()
            };
            let dir = std::path::Path::new(&native);
            if !dir.is_dir() {
                actions.push(json!({"workspace": ws, "file": "", "status": "skipped", "reason": "文件夹不存在"}));
                continue;
            }
            for name in ["AGENTS.md", "CLAUDE.md"] {
                let path = dir.join(name);
                let existing = std::fs::read_to_string(&path).ok();
                let block = format!("{ADOPT_MARKER_BEGIN}{ADOPT_BLOCK}{ADOPT_MARKER_END}");
                // 标记段是我们自己写的，所以文案变了就该更新——否则改了指令也到不了已经接入的项目。
                // 只动两个标记之间，段外一个字都不碰；标记不完整就原样留着，让人自己决定。
                let (status, why, next): (&str, &str, Option<String>) = match &existing {
                    Some(text) if text.contains(ADOPT_MARKER_BEGIN) => {
                        if text.contains(&block) {
                            ("exists", "已是最新的任务中心段", None)
                        } else {
                            match replace_marked_block(text, &block) {
                                Some(updated) => ("updated", "更新了标记段（段外内容未改）", Some(updated)),
                                None => ("exists", "标记段不完整，未改动", None),
                            }
                        }
                    }
                    Some(text) => (
                        "appended",
                        "已有文件，追加带标记的一段",
                        Some(format!("{}\n\n{}", text.trim_end(), block)),
                    ),
                    None => ("created", "新建", Some(block)),
                };
                if !dry_run {
                    if let Some(next) = next {
                        // 写之前再读一次：万一这一瞬间有人改了文件，就不覆盖，报 changed 让人重跑。
                        // 真正的并发保护在 P1 的写者租约里；这里先把"静默吞掉别人的编辑"堵住。
                        if std::fs::read_to_string(&path).ok() != existing {
                            actions.push(json!({
                                "workspace": ws, "file": name, "status": "changed",
                                "reason": "文件在读取与写入之间被改动过，未覆盖；请重跑一次"
                            }));
                            continue;
                        }
                        if let Err(e) = write_atomic(&path, &next) {
                            actions.push(json!({"workspace": ws, "file": name, "status": "failed", "reason": e.to_string()}));
                            continue;
                        }
                        // 记下"我们写了什么"，撤销时靠它判断文件后来有没有被人动过。
                        // 更新时只改指纹，保留最早那份原始内容——撤销要还原到"我们第一次动它之前"。
                        if status == "updated" {
                            self.touch_workspace_file(&project_id, &ws, name, &sha256_hex(&next))?;
                        } else {
                            self.record_workspace_file(
                                &project_id,
                                &ws,
                                name,
                                if existing.is_some() { "appended" } else { "created" },
                                &sha256_hex(&next),
                                existing.as_deref(),
                            )?;
                        }
                    }
                }
                actions.push(json!({"workspace": ws, "file": name, "status": status, "reason": why}));
            }

            // .mcp.json：不存在才写；存在就报告，让用户自己合并
            let mcp_file = dir.join(".mcp.json");
            if mcp_file.exists() {
                actions.push(json!({
                    "workspace": ws, "file": ".mcp.json", "status": "exists",
                    "reason": "项目里已有 .mcp.json，未改动；需要手动合并下面这段",
                    "snippet": mcp_snippet(api_url.as_str(), mcp_path.as_deref())
                }));
            } else {
                match mcp_path.as_deref() {
                    None => actions.push(json!({
                        "workspace": ws, "file": ".mcp.json", "status": "skipped",
                        "reason": "找不到 mcp_server.exe（应与服务同目录）"
                    })),
                    Some(exe) => {
                        if !dry_run {
                            let content = serde_json::to_string_pretty(&mcp_config(api_url.as_str(), exe))?;
                            if let Err(e) = write_atomic(&mcp_file, &content) {
                                actions.push(json!({"workspace": ws, "file": ".mcp.json", "status": "failed", "reason": e.to_string()}));
                                continue;
                            }
                            self.record_workspace_file(
                                &project_id,
                                &ws,
                                ".mcp.json",
                                "created",
                                &sha256_hex(&content),
                                None,
                            )?;
                        }
                        actions.push(json!({"workspace": ws, "file": ".mcp.json", "status": "created", "reason": "新建"}));
                    }
                }
            }
        }
        Ok(json!({ "project_id": project_id, "dry_run": dry_run, "actions": actions }))
    }

    /// A folder may belong to exactly one project, mirroring the v1 binding rule.
    fn bind_path(&self, project_id: &str, path: &str, role: &str) -> TResult<()> {
        if let Some((other, other_name)) = self
            .db
            .query_row(
                "SELECT w.project_id,p.name FROM t2_workspaces w
                 JOIN t2_projects p ON p.id=w.project_id WHERE w.path=?",
                [path],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()?
        {
            if other != project_id {
                return Err(ApiError(
                    409,
                    format!("folder {path} is already a workspace of {other_name} ({other})"),
                ));
            }
        }
        self.db.execute(
            "INSERT INTO t2_workspaces(project_id,path,role) VALUES(?,?,?)
             ON CONFLICT(project_id,path) DO UPDATE SET role=excluded.role",
            params![project_id, path, role],
        )?;
        Ok(())
    }

    /// 解绑一个工作区。**只删绑定**：任务、日志、会话一条都不动——绑错了不该连记录一起丢。
    /// 删掉最后一个时照实说"按目录认项目会失效"，不阻止，因为那可能是他想要的结果。
    /// v1 里的「记忆」：只读展示，不搬进 v2、不可编辑。
    /// 只按项目名匹配（和导入器同一套规则：同名多个就拒绝，不猜）。
    fn v1_memories(&mut self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        self.project_exists(&project_id)?;
        let name: String = self
            .db
            .query_row("SELECT name FROM t2_projects WHERE id=?", [&project_id], |r| r.get(0))?;
        let v1_path = self.path.parent().map(|d| d.join("work-memory.db")).unwrap_or_default();
        if !v1_path.is_file() {
            return Ok(json!({"matched": false, "reason": "没有 v1 库", "items": [], "retracted": 0}));
        }
        let v1 = Connection::open_with_flags(&v1_path, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        let mut v1_ids: Vec<String> = Vec::new();
        {
            let mut st = v1.prepare("SELECT id FROM work_projects WHERE name=?")?;
            let mut it = st.query_map([&name], |r| r.get::<_, String>(0))?;
            while let Some(row) = it.next() {
                v1_ids.push(row?);
            }
        }
        if v1_ids.len() != 1 {
            return Ok(json!({
                "matched": false,
                "reason": if v1_ids.is_empty() {
                    format!("v1 里没有叫「{name}」的项目")
                } else {
                    format!("v1 里有 {} 个叫「{name}」的项目，不替你选", v1_ids.len())
                },
                "items": [], "retracted": 0
            }));
        }

        let mut rows: Vec<(String, String)> = Vec::new();
        {
            let mut st = v1.prepare("SELECT id, body FROM work_memories WHERE project_id=?")?;
            let mut it = st.query_map([&v1_ids[0]], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?;
            while let Some(row) = it.next() {
                rows.push(row?);
            }
        }

        let mut items: Vec<Value> = Vec::new();
        let mut retracted = 0;
        for (_, raw) in &rows {
            let v: Value = serde_json::from_str(raw).unwrap_or(Value::Null);
            let title = v["title"].as_str().unwrap_or("").trim();
            let content = v["content"].as_str().unwrap_or("").trim();
            if title.is_empty() && content.is_empty() {
                continue;
            }
            let is_retracted = !v["retracted_at"].is_null();
            if is_retracted {
                retracted += 1;
                continue; // 撤回的不摆出来，只报数量
            }
            items.push(json!({
                "title": title,
                "content": content,
                "source": v["source"].as_str().unwrap_or(""),
                "conditions": v["conditions"].as_str().unwrap_or(""),
                "created_at": v["created_at"].as_str().unwrap_or(""),
                "kind": v["kind"].as_str().unwrap_or(""),
            }));
        }
        items.sort_by(|a, b| {
            b["created_at"].as_str().unwrap_or("").cmp(a["created_at"].as_str().unwrap_or(""))
        });
        Ok(json!({
            "matched": true, "items": items,
            "total": items.len() + retracted, "retracted": retracted
        }))
    }

    /// 迁移 v1 的 `work_log`：一条记录 = 一天一段，**只有日期没有时刻**。
    /// 所以 `at` 存当天 12:00（用记录自己的时区偏移），摘要前面标 `〔v1·仅日期〕`——
    /// 与其编一个体面的时刻，不如说清"只知道是哪天"。
    fn import_v1_logs(&mut self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        let dry = body["dry_run"].as_bool().unwrap_or(false);
        self.project_exists(&project_id)?;
        let name: String = self
            .db
            .query_row("SELECT name FROM t2_projects WHERE id=?", [&project_id], |r| r.get(0))?;

        let v1_path = self.path.parent().map(|d| d.join("work-memory.db")).unwrap_or_default();
        if !v1_path.is_file() {
            return Err(ApiError(404, "找不到同目录下的 v1 库 work-memory.db".into()));
        }
        let v1 = Connection::open_with_flags(&v1_path, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        let mut v1_ids: Vec<String> = Vec::new();
        {
            let mut st = v1.prepare("SELECT id FROM work_projects WHERE name=?")?;
            let mut it = st.query_map([&name], |r| r.get::<_, String>(0))?;
            while let Some(row) = it.next() {
                v1_ids.push(row?);
            }
        }
        if v1_ids.len() != 1 {
            return Ok(json!({
                "project_id": project_id, "matched": false, "imported": 0, "already": 0, "skipped": 0, "total": 0,
                "reason": if v1_ids.is_empty() {
                    format!("v1 里没有叫「{name}」的项目")
                } else {
                    format!("v1 里有 {} 个叫「{name}」的项目，不替你选", v1_ids.len())
                }
            }));
        }

        let mut rows: Vec<(String, String)> = Vec::new();
        {
            let mut st = v1.prepare("SELECT id, body FROM work_memories WHERE project_id=?")?;
            let mut it = st.query_map([&v1_ids[0]], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?;
            while let Some(row) = it.next() {
                rows.push(row?);
            }
        }

        let mut wanted: Vec<(String, String, String)> = Vec::new(); // (event_id, at, summary)
        let mut skipped = 0;
        let mut memories = 0;
        let mut retracted = 0;
        for (id, raw) in &rows {
            let v: Value = serde_json::from_str(raw).unwrap_or(Value::Null);
            // v1 的每日记录**嵌在 body.work_log 里**（也有少数直接放在顶层）。
            // 只看顶层会把 121 条每日记录误判成"记忆"——这一步曾经错过一次。
            let wl = if v["work_log"].is_object() { v["work_log"].clone() } else { v.clone() };
            let date = wl["date"].as_str().unwrap_or("").trim();
            let offset = wl["utc_offset"].as_str().unwrap_or("+00:00");
            let outcome = wl["outcome"].as_str().unwrap_or("").trim();

            if date.is_empty() {
                memories += 1;
                continue;
            }
            // v1 自己标了撤回的记录不迁：把人家撤回的话搬进新库，等于替它继续主张。
            if !v["retracted_at"].is_null() {
                retracted += 1;
                continue;
            }
            if !looks_like_day(date) || outcome.is_empty() {
                skipped += 1;
                continue;
            }
            wanted.push((
                format!("v1:{id}"),
                format!("{date}T12:00:00{offset}"),
                format!("〔v1·仅日期〕{outcome}"),
            ));
        }

        let mut already = 0;
        let mut fresh: Vec<&(String, String, String)> = Vec::new();
        for row in &wanted {
            let seen: Option<i64> = self
                .db
                .query_row("SELECT 1 FROM t2_events WHERE event_id=?", [&row.0], |r| r.get(0))
                .optional()?;
            if seen.is_some() {
                already += 1;
            } else {
                fresh.push(row);
            }
        }

        let result = json!({
            "project_id": project_id, "matched": true,
            "total": rows.len(), "skipped": skipped, "already": already, "imported": fresh.len(),
            "memories_not_migrated": memories, "retracted": retracted, "daily_records": wanted.len()
        });
        if dry {
            return Ok(result);
        }
        if fresh.is_empty() {
            return Ok(result);
        }

        let task_id = self.v1_container_task(&project_id)?;
        self.db.execute_batch("BEGIN IMMEDIATE")?;
        let written = (|| -> TResult<usize> {
            let mut n = 0;
            for (event, at, summary) in fresh {
                self.db.execute(
                    "INSERT INTO t2_logs(id,task_id,project_id,at,actor,summary,state_after,next_after,evidence)
                     VALUES(?,?,?,?,?,?,?,?,?)",
                    params![
                        format!("l-{}", &uuid::Uuid::new_v4().to_string()[..8]),
                        task_id, project_id, at, "v1-migration", summary, "done", "", "[]"
                    ],
                )?;
                self.db.execute(
                    "INSERT INTO t2_events(event_id,response) VALUES(?,?)",
                    params![event, "{\"imported_from\":\"v1\"}"],
                )?;
                n += 1;
            }
            Ok(n)
        })();
        match written {
            Ok(n) => {
                self.db.execute_batch("COMMIT")?;
                Ok(json!({
                    "project_id": project_id, "matched": true, "total": rows.len(),
                    "skipped": skipped, "already": already, "imported": n, "task_id": task_id,
                    "memories_not_migrated": memories, "retracted": retracted, "daily_records": wanted.len()
                }))
            }
            Err(e) => {
                let _ = self.db.execute_batch("ROLLBACK");
                Err(e)
            }
        }
    }

    /// v1 记录挂在哪个任务下：建一个一次性的"历史容器"，状态直接是 done——
    /// 那些记录代表已经发生的事，不该出现在"在跑"里。
    fn v1_container_task(&mut self, project_id: &str) -> TResult<String> {
        const TITLE: &str = "v1 历史记录（迁移）";
        if let Some(id) = self
            .db
            .query_row(
                "SELECT id FROM t2_tasks WHERE project_id=? AND title=?",
                params![project_id, TITLE],
                |r| r.get::<_, String>(0),
            )
            .optional()?
        {
            return Ok(id);
        }
        let id = format!("t-{}", &uuid::Uuid::new_v4().to_string()[..8]);
        let at = now();
        self.db.execute(
            "INSERT INTO t2_tasks(id,project_id,title,goal,state,stage,next_step,blockers,done_criteria,version,created_at,updated_at)
             VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            params![
                id, project_id, TITLE,
                "v1 时期每天记下的结果，保留成可查的历史；不代表现在有工作在跑。",
                "done", "历史", "", "[]", "[]", 1, at, at
            ],
        )?;
        Ok(id)
    }

    fn remove_workspace(&mut self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        self.project_exists(&project_id)?;
        let raw = text(&body, "path");
        if raw.trim().is_empty() {
            return Err(ApiError(400, "path is required".into()));
        }
        let path = normalized_directory(&raw);
        let removed = self.db.execute(
            "DELETE FROM t2_workspaces WHERE project_id=? AND path=?",
            params![project_id, path],
        )?;
        if removed == 0 {
            return Err(ApiError(
                404,
                format!("this project has no workspace {path}"),
            ));
        }
        let remaining: i64 = self.db.query_row(
            "SELECT COUNT(*) FROM t2_workspaces WHERE project_id=?",
            [&project_id],
            |r| r.get(0),
        )?;
        Ok(json!({
            "project_id": project_id,
            "path": path,
            "remaining": remaining,
            "so": if remaining == 0 {
                "已解绑。这个项目现在没有工作区：按目录认项目会失效，但任务和记录都还在"
            } else {
                "已解绑。任务和记录不受影响"
            }
        }))
    }

    fn bind_workspace(&mut self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        self.project_exists(&project_id)?;
        let path = normalized_directory(body["path"].as_str().unwrap_or(""));
        if path.is_empty() {
            return Err(ApiError(
                400,
                "path is required; there is no unbind here (delete the workspace row instead)".into(),
            ));
        }
        let role = text(&body, "role");
        let role = if role.is_empty() { "main".to_string() } else { role };
        self.bind_path(&project_id, &path, &role)?;
        Ok(json!({ "project_id": project_id, "path": path, "role": role }))
    }

    fn project_exists(&self, id: &str) -> TResult<()> {
        if self
            .db
            .query_row("SELECT 1 FROM t2_projects WHERE id=?", [id], |r| {
                r.get::<_, i64>(0)
            })
            .optional()?
            .is_none()
        {
            return Err(ApiError(404, format!("project not found: {id}")));
        }
        Ok(())
    }

    /// Directory → project. Longest workspace prefix wins, on a path-separator boundary.
    /// No match returns `project_id: null` with an explicit reason: we never guess.
    fn resolve(&self, body: Value) -> TResult<Value> {
        let cwd = body["cwd"].as_str().unwrap_or("");
        if normalized_directory(cwd).is_empty() {
            return Ok(json!({ "project_id": null, "reason": "cwd is empty" }));
        }
        match self.workspace_match(cwd)? {
            Some((project_id, path, name)) => Ok(json!({
                "project_id": project_id, "name": name, "workspace": path,
                "matched_by": "longest_workspace_prefix"
            })),
            None => Ok(json!({
                "project_id": null,
                "reason": "no workspace matches this folder"
            })),
        }
    }

    fn load_task(&self, task_id: &str) -> TResult<Value> {
        self.db
            .query_row(
                "SELECT id,project_id,title,goal,state,stage,next_step,blockers,done_criteria,
                        version,created_at,updated_at FROM t2_tasks WHERE id=?",
                [task_id],
                |r| {
                    Ok(json!({
                        "id": r.get::<_, String>(0)?,
                        "project_id": r.get::<_, String>(1)?,
                        "title": r.get::<_, String>(2)?,
                        "goal": r.get::<_, String>(3)?,
                        "state": r.get::<_, String>(4)?,
                        "stage": r.get::<_, String>(5)?,
                        "next_step": r.get::<_, String>(6)?,
                        "blockers": parse_json_column(&r.get::<_, String>(7)?),
                        "done_criteria": parse_json_column(&r.get::<_, String>(8)?),
                        "version": r.get::<_, i64>(9)?,
                        "created_at": r.get::<_, String>(10)?,
                        "updated_at": r.get::<_, String>(11)?,
                    }))
                },
            )
            .optional()?
            .ok_or_else(|| ApiError(404, format!("task not found: {task_id}")))
    }

    /// Create (`task_id` absent) or update (`task_id` + `expected_version`).
    fn upsert_task(&mut self, body: Value) -> TResult<Value> {
        let task_id = text(&body, "task_id");
        if task_id.is_empty() {
            let project_id = required_text(&body, "project_id")?;
            self.project_exists(&project_id)?;
            let title = required_text(&body, "title")?;
            let goal = text(&body, "goal");
            if goal.is_empty() {
                return Err(ApiError(
                    400,
                    "goal is required: a task without a reason to exist is a note".into(),
                ));
            }
            let mut state = text(&body, "state");
            if state.is_empty() {
                state = "todo".into();
            }
            let criteria = criteria_from(&body["done_criteria"])?;
            let blockers = blockers_from(&body["blockers"])?;
            check_state(&state, &blockers, &criteria)?;
            let id = short_id("t");
            let stamp = now();
            self.db.execute(
                "INSERT INTO t2_tasks(id,project_id,title,goal,state,stage,next_step,blockers,
                 done_criteria,version,created_at,updated_at)
                 VALUES(?,?,?,?,?,?,?,?,?,1,?,?)",
                params![
                    id,
                    project_id,
                    title,
                    goal,
                    state,
                    text(&body, "stage"),
                    text(&body, "next_step"),
                    blockers.to_string(),
                    criteria.to_string(),
                    stamp,
                    stamp
                ],
            )?;
            return self.load_task(&id);
        }

        let expected = body["expected_version"]
            .as_i64()
            .ok_or_else(|| ApiError(400, "expected_version is required to update a task".into()))?;
        let current = self.load_task(&task_id)?;
        if current["version"].as_i64().unwrap_or(-1) != expected {
            return Err(ApiError(
                409,
                format!(
                    "version conflict on {task_id}: expected {expected}, current {}",
                    current["version"]
                ),
            ));
        }
        let merged = |key: &str| -> String {
            let given = text(&body, key);
            if given.is_empty() {
                current[key].as_str().unwrap_or("").to_string()
            } else {
                given
            }
        };
        let state = merged("state");
        let blockers = if body["blockers"].is_null() {
            current["blockers"].clone()
        } else {
            blockers_from(&body["blockers"])?
        };
        let criteria = if body["done_criteria"].is_null() {
            current["done_criteria"].clone()
        } else {
            criteria_from(&body["done_criteria"])?
        };
        check_state(&state, &blockers, &criteria)?;
        // 真 CAS：版本判据必须落在 UPDATE 的 WHERE 里。上面那次 load 只用来补默认值
        // （未提供的列保持原样），不承担并发判断——否则两个写者都能读到 v1、都通过检查、
        // 各自把 version 改成 2，409 永远不会触发，这就是丢更新。
        let changed = self.db.execute(
            "UPDATE t2_tasks SET title=?,goal=?,state=?,stage=?,next_step=?,blockers=?,
             done_criteria=?,version=version+1,updated_at=? WHERE id=? AND version=?",
            params![
                merged("title"),
                merged("goal"),
                state,
                merged("stage"),
                merged("next_step"),
                blockers.to_string(),
                criteria.to_string(),
                now(),
                task_id,
                expected
            ],
        )?;
        if changed == 0 {
            let latest = self.load_task(&task_id)?;
            return Err(ApiError(
                409,
                format!(
                    "version conflict on {task_id}: expected {expected}, current {}",
                    latest["version"]
                ),
            ));
        }
        self.load_task(&task_id)
    }

    fn list_tasks(&self, body: Value) -> TResult<Value> {
        let project_id = text(&body, "project_id");
        let state = text(&body, "state");
        let mut sql = String::from(
            "SELECT id,project_id,title,goal,state,stage,next_step,blockers,done_criteria,
                    version,created_at,updated_at FROM t2_tasks WHERE 1=1",
        );
        let mut args: Vec<String> = Vec::new();
        if !project_id.is_empty() {
            sql.push_str(" AND project_id=?");
            args.push(project_id);
        }
        if !state.is_empty() {
            sql.push_str(" AND state=?");
            args.push(state);
        }
        sql.push_str(
            " ORDER BY CASE state WHEN 'blocked' THEN 0 WHEN 'doing' THEN 1 WHEN 'todo' THEN 2
              WHEN 'done' THEN 3 ELSE 4 END, updated_at DESC",
        );
        let mut st = self.db.prepare(&sql)?;
        let rows = st.query_map(rusqlite::params_from_iter(args.iter()), |r| {
            Ok(json!({
                "id": r.get::<_, String>(0)?,
                "project_id": r.get::<_, String>(1)?,
                "title": r.get::<_, String>(2)?,
                "goal": r.get::<_, String>(3)?,
                "state": r.get::<_, String>(4)?,
                "stage": r.get::<_, String>(5)?,
                "next_step": r.get::<_, String>(6)?,
                "blockers": parse_json_column(&r.get::<_, String>(7)?),
                "done_criteria": parse_json_column(&r.get::<_, String>(8)?),
                "version": r.get::<_, i64>(9)?,
                "created_at": r.get::<_, String>(10)?,
                "updated_at": r.get::<_, String>(11)?,
            }))
        })?;
        let tasks = rows.collect::<Result<Vec<_>, _>>()?;
        Ok(json!({ "tasks": tasks, "total": tasks.len() }))
    }

    /// Append one log line. This is the single action behind "记录项目状态".
    ///
    /// `event_id` makes retries safe: the stored response is returned instead of a second row.
    fn append_log(&mut self, body: Value) -> TResult<Value> {
        let task_id = required_text(&body, "task_id")?;
        let summary = required_text(&body, "summary")?;
        let actor = required_text(&body, "actor")?;
        let event_id = body["event_id"]
            .as_str()
            .map(|v| v.trim().to_string())
            .filter(|v| !v.is_empty());

        // 事件去重也要在事务里做：先查后写的话，两个重试请求会同时查空、同时插入。
        if let Some(ref event_id) = event_id {
            if let Some(stored) = self.event_response(event_id)? {
                return Ok(stored);
            }
        }

        let task = self.load_task(&task_id)?;
        let expected_version = task["version"].as_i64().unwrap_or(0);
        let state = text(&body, "state");
        let next_step = text(&body, "next_step");
        let blockers = if body["blockers"].is_null() {
            task["blockers"].clone()
        } else {
            blockers_from(&body["blockers"])?
        };
        let state_now = if state.is_empty() {
            task["state"].as_str().unwrap_or("todo").to_string()
        } else {
            state.clone()
        };
        check_state(&state_now, &blockers, &task["done_criteria"])?;

        let evidence = if body["evidence"].is_null() {
            json!([])
        } else if body["evidence"].is_array() {
            body["evidence"].clone()
        } else {
            return Err(ApiError(400, "evidence must be an array".into()));
        };
        let log_id = short_id("l");
        let stamp = now();
        let project_id = task["project_id"].as_str().unwrap_or("").to_string();
        // 只写 body 明确给了的列：没给的列保持原值，绝不把读到的旧快照整行写回去。
        let next_after = if next_step.is_empty() {
            task["next_step"].as_str().unwrap_or("").to_string()
        } else {
            next_step.clone()
        };

        // 一条日志 = 一个事务：占位 → 写日志 → 推进任务（带版本判据）→ 回填响应。
        // 任何一步失败都整体回滚，不会留下"有日志、任务版本没动"的半截状态。
        let tx = self
            .db
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
        if let Some(ref event_id) = event_id {
            let claimed = tx.execute(
                "INSERT INTO t2_events(event_id,response) VALUES(?,'') ON CONFLICT DO NOTHING",
                [event_id],
            )?;
            if claimed == 0 {
                // 另一个请求先占了同一个 event_id：回滚，返回它写下的结果。
                drop(tx);
                if let Some(stored) = self.event_response(event_id)? {
                    return Ok(stored);
                }
                return Err(ApiError(409, format!("event {event_id} is already being written")));
            }
        }
        tx.execute(
            "INSERT INTO t2_logs(id,task_id,project_id,at,actor,summary,state_after,next_after,evidence)
             VALUES(?,?,?,?,?,?,?,?,?)",
            params![
                log_id,
                task_id,
                project_id,
                stamp,
                actor,
                summary,
                if state.is_empty() { String::new() } else { state_now.clone() },
                next_step,
                evidence.to_string()
            ],
        )?;
        let moved = tx.execute(
            "UPDATE t2_tasks SET state=?,next_step=?,blockers=?,version=version+1,updated_at=?
             WHERE id=? AND version=?",
            params![
                state_now,
                next_after,
                blockers.to_string(),
                stamp,
                task_id,
                expected_version
            ],
        )?;
        if moved == 0 {
            drop(tx); // 回滚：日志和事件占位都不留
            let latest = self.load_task(&task_id)?;
            return Err(ApiError(
                409,
                format!(
                    "version conflict on {task_id}: expected {expected_version}, current {}",
                    latest["version"]
                ),
            ));
        }
        let response = json!({
            "log_id": log_id, "task_id": task_id, "project_id": project_id, "at": stamp,
            "actor": actor, "state": state_now
        });
        if let Some(ref event_id) = event_id {
            tx.execute(
                "UPDATE t2_events SET response=? WHERE event_id=?",
                params![response.to_string(), event_id],
            )?;
        }
        tx.commit()?;

        let mut full = response.clone();
        full["task"] = self.load_task(&task_id)?;
        Ok(full)
    }

    /// 成果回流：把一处交付（员工验收通过 / 圆桌 ready）的摘要写进 v1 记忆库，
    /// 让「下次续接任务」时按项目检索能命中。
    ///
    /// 幂等靠 `(project_id, event_id)`：event_id 先占 v1 的 `work_events`（按
    /// project_id 前缀区分，避免不同项目撞号），占不到就直接回 `injected=false`，
    /// 绝不写第二条记忆。写库失败整体回滚，不留半截事件。
    fn memory_inject(&mut self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        let task_id = required_text(&body, "task_id")?;
        let title = required_text(&body, "title")?;
        let summary = required_text(&body, "summary")?;
        let event_id = required_text(&body, "event_id")?;
        if event_id.len() > 100
            || !event_id
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
        {
            return Err(ApiError(400, "event_id 只允许字母、数字、下划线、连字符，且不超过 100 个字符".into()));
        }
        self.project_exists(&project_id)?;
        // 记忆挂在哪个 v1 项目下：用 v2 项目名去匹配（和只读展示同一套规则）。
        let name: String = self
            .db
            .query_row("SELECT name FROM t2_projects WHERE id=?", [&project_id], |r| r.get(0))?;
        let v1_path = self.path.parent().map(|d| d.join("work-memory.db")).unwrap_or_default();
        if !v1_path.is_file() {
            return Err(ApiError(404, "找不到同目录下的 v1 库 work-memory.db".into()));
        }
        let mut v1 = Connection::open(&v1_path)?;
        let mut v1_ids: Vec<String> = Vec::new();
        {
            let mut st = v1.prepare("SELECT id FROM work_projects WHERE name=?")?;
            let mut it = st.query_map([&name], |r| r.get::<_, String>(0))?;
            while let Some(row) = it.next() {
                v1_ids.push(row?);
            }
        }
        if v1_ids.is_empty() {
            // v1 库还没有这个项目的登记：用 v2 工作区路径建一条，directory 取第一个绑定路径。
            // 不阻塞回流——建不起来就 404，调用方自行降级。
            let dir: String = self
                .db
                .query_row(
                    "SELECT path FROM t2_workspaces WHERE project_id=? ORDER BY (role='main') DESC, path LIMIT 1",
                    [&project_id], |r| r.get(0),
                )
                .optional()?
                .unwrap_or_default();
            let v1_id = uuid::Uuid::new_v4().to_string();
            v1.execute(
                "INSERT INTO work_projects(id,name,directory,created_at) VALUES(?,?,?,?)",
                params![v1_id, name, dir, now()],
            )?;
            v1_ids.push(v1_id);
        }

        // 项目级去重键：不同 v2 项目共用同一个 event_id 时不该互相挡住。
        let dedupe_id = format!("{}|{}", project_id, event_id);
        let request = json!({"memory_scope":"project","project_id":project_id,
                             "task_id":task_id,"title":title,"content":summary,
                             "event_id":event_id,"source":"team_inject"});
        let raw_request = request.to_string();

        let tx = v1.transaction().map_err(|e| ApiError(500, e.to_string()))?;
        // 先查已占用的键：同内容重放直接认账，不同内容说明被别的成果占用了。
        match tx.query_row(
            "SELECT request FROM work_events WHERE event_id=?",
            [&dedupe_id],
            |r| r.get::<_, String>(0),
        ) {
            Ok(prior) if prior == raw_request => {
                drop(tx);
                return Ok(json!({"ok": true, "injected": false}));
            }
            Ok(_prior) => {
                drop(tx);
                return Err(ApiError(409, format!("event {event_id} 已被同项目的其他成果占用")));
            }
            Err(rusqlite::Error::QueryReturnedNoRows) => {}
            Err(e) => return Err(ApiError(500, e.to_string())),
        }
        let claimed = tx.execute(
            "INSERT INTO work_events(event_id,request,response) VALUES(?,'','') ON CONFLICT DO NOTHING",
            [&dedupe_id],
        ).map_err(|e| ApiError(500, e.to_string()))?;
        if claimed == 0 {
            drop(tx);
            return Ok(json!({"ok": true, "injected": false}));
        }
        let v1_id = v1_ids[0].clone();
        let mem_id = uuid::Uuid::new_v4().to_string();
        let stamp = now();
        let content = format!("[成果回流] {title}\n{summary}");
        let memory_body = json!({
            "id": mem_id, "version": 1, "memory_scope": "project", "project_id": v1_id,
            "title": title, "content": content, "kind": "note",
            "source": format!("team_inject:{event_id}"), "conditions": "",
            "evidence_type": "user_or_agent_statement", "origin_memory_id": Value::Null,
            "created_at": stamp, "updated_at": stamp,
            "retracted_at": Value::Null, "retract_reason": Value::Null, "work_log": Value::Null,
        })
        .to_string();
        let response = json!({"ok": true, "injected": true, "memory_id": mem_id});
        let response_raw = response.to_string();
        let written = (|| -> Result<(), String> {
            tx.execute("INSERT INTO work_memories(id,memory_scope,project_id,body) VALUES(?,?,?,?)",
                       params![mem_id, "project", v1_id, memory_body]).map_err(|e| e.to_string())?;
            tx.execute("INSERT INTO work_revisions(memory_id,version,body) VALUES(?,?,?)",
                       params![mem_id, 1, memory_body]).map_err(|e| e.to_string())?;
            tx.execute("UPDATE work_events SET request=?,response=? WHERE event_id=?",
                       params![raw_request, response_raw, dedupe_id]).map_err(|e| e.to_string())?;
            Ok(())
        })();
        match written {
            Ok(()) => {
                tx.commit().map_err(|e| ApiError(500, e.to_string()))?;
                Ok(response)
            }
            Err(e) => {
                let _ = tx.rollback();
                Err(ApiError(500, e))
            }
        }
    }

    fn event_response(&self, event_id: &str) -> TResult<Option<Value>> {
        let stored = self
            .db
            .query_row("SELECT response FROM t2_events WHERE event_id=?", [event_id], |r| {
                r.get::<_, String>(0)
            })
            .optional()?;
        match stored {
            Some(text) if !text.trim().is_empty() => Ok(serde_json::from_str(&text).ok()),
            _ => Ok(None),
        }
    }

    /// Everything a fresh session needs to continue: goal, next step, blockers, recent logs and
    /// the folder to open. Returned as Markdown so it can be pasted into any tool.
    fn handoff(&self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        let project = self
            .db
            .query_row(
                "SELECT name,status FROM t2_projects WHERE id=?",
                [&project_id],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()?
            .ok_or_else(|| ApiError(404, format!("project not found: {project_id}")))?;

        let wanted = text(&body, "task_id");
        let task = if wanted.is_empty() {
            let mut st = self.db.prepare(
                "SELECT id FROM t2_tasks WHERE project_id=?
                 ORDER BY CASE state WHEN 'blocked' THEN 0 WHEN 'doing' THEN 1 WHEN 'todo' THEN 2 ELSE 3 END,
                          updated_at DESC LIMIT 1",
            )?;
            let id: Option<String> = st
                .query_map([&project_id], |r| r.get::<_, String>(0))?
                .next()
                .transpose()?;
            match id {
                Some(id) => Some(self.load_task(&id)?),
                None => None,
            }
        } else {
            Some(self.load_task(&wanted)?)
        };

        let workspace = self.primary_workspace(&project_id)?;
        let mut md = String::new();
        md.push_str(&format!("# 续接：{}", project.0));
        if let Some(t) = &task {
            md.push_str(&format!(" · {}", t["title"].as_str().unwrap_or("")));
        }
        md.push('\n');
        if let Some(t) = &task {
            md.push_str(&format!("\n- 目标：{}\n", t["goal"].as_str().unwrap_or("")));
            let next = t["next_step"].as_str().unwrap_or("");
            md.push_str(&format!(
                "- 下一步：{}\n",
                if next.is_empty() { "未记录" } else { next }
            ));
            let blockers: Vec<String> = t["blockers"]
                .as_array()
                .cloned()
                .unwrap_or_default()
                .iter()
                .filter_map(|b| b.as_str().map(str::to_string))
                .collect();
            if !blockers.is_empty() {
                md.push_str(&format!("- 卡在：{}\n", blockers.join("；")));
            }
            let criteria: Vec<String> = t["done_criteria"]
                .as_array()
                .cloned()
                .unwrap_or_default()
                .iter()
                .map(|c| {
                    format!(
                        "[{}] {}",
                        if c["done"].as_bool().unwrap_or(false) { "x" } else { " " },
                        c["text"].as_str().unwrap_or("")
                    )
                })
                .collect();
            if !criteria.is_empty() {
                md.push_str(&format!("- 完成条件：{}\n", criteria.join(" / ")));
            }
            let logs = self.recent_logs(t["id"].as_str().unwrap_or(""), 3)?;
            if !logs.is_empty() {
                md.push_str("\n最近：\n");
                for l in logs {
                    md.push_str(&format!(
                        "- {} [{}] {}\n",
                        short_local(l["at"].as_str().unwrap_or("")),
                        l["actor"].as_str().unwrap_or(""),
                        l["summary"].as_str().unwrap_or("")
                    ));
                }
            }
        }
        if let Some(ws) = &workspace {
            md.push_str(&format!("\n工作区：`{ws}`\n"));
        }
        // 人比 AI 更容易把"没写"读成"没干"，所以接力摘要也要把这件事说出来。
        let gaps = self.standing_gaps(&project_id, 5)?;
        if !gaps.is_empty() {
            md.push_str(&format!(
                "\n> 注意：这个项目有 {} 次会话改了工作区却没写记录（最近一次 {}，{}）。\n\
                 > 那不是「没进展」，是「没写」；补一条 `task_log` 之后就不再有这条提醒。\n",
                gaps.len(),
                gaps[0].1,
                short_local(&gaps[0].0)
            ));
        }

        Ok(json!({
            "project": { "id": project_id, "name": project.0, "status": project.1 },
            "task": task,
            "workspace": workspace,
            "gaps": gaps.len(),
            "markdown": md
        }))
    }

    /// 仍然成立的会话缺口：改了工作区却没写记录，且之后也没补过日志。
    /// 走廊、报告、状态文档、接力摘要、MCP 都用这一条规则，别各写一份。
    fn standing_gaps(&self, project_id: &str, limit: i64) -> TResult<Vec<(String, String, String)>> {
        let mut st = self.db.prepare(
            "SELECT s.closed_at, s.host, COALESCE(s.gap_reason, '') FROM t2_sessions s
             WHERE s.project_id=? AND s.gap=1 AND s.closed_at IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM t2_logs l
                               WHERE l.project_id=s.project_id AND l.at>s.closed_at)
             ORDER BY s.closed_at DESC LIMIT ?",
        )?;
        let rows = st.query_map(params![project_id, limit], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?))
        })?;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }

    fn recent_logs(&self, task_id: &str, limit: i64) -> TResult<Vec<Value>> {
        let mut st = self.db.prepare(
            "SELECT at,actor,summary FROM t2_logs WHERE task_id=? ORDER BY at DESC LIMIT ?",
        )?;
        let rows = st.query_map(params![task_id, limit], |r| {
            Ok(json!({
                "at": r.get::<_, String>(0)?,
                "actor": r.get::<_, String>(1)?,
                "summary": r.get::<_, String>(2)?,
            }))
        })?;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }

    /// Working-tree evidence for the primary workspace. Best effort and read-only: no git, no
    /// folder, or a non-repo directory yields `available:false` with a reason instead of zeros
    /// that would look like real data.
    fn evidence(&self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        let Some(dir) = self.primary_workspace(&project_id)? else {
            return Ok(json!({ "available": false, "reason": "这个项目还没有绑定工作区" }));
        };
        let native = if cfg!(windows) {
            dir.replace('/', "\\")
        } else {
            dir.clone()
        };
        if !std::path::Path::new(&native).is_dir() {
            return Ok(json!({
                "available": false, "workspace": dir, "reason": "工作区文件夹不存在"
            }));
        }
        let run = |args: &[&str]| -> Option<String> {
            let output = std::process::Command::new("git")
                .arg("-C")
                .arg(&native)
                .args(args)
                .output()
                .ok()?;
            if !output.status.success() {
                return None;
            }
            Some(String::from_utf8_lossy(&output.stdout).trim().to_string())
        };
        let Some(branch) = run(&["rev-parse", "--abbrev-ref", "HEAD"]) else {
            return Ok(json!({
                "available": false, "workspace": dir,
                "reason": "这个目录不是 git 仓库（或没装 git）"
            }));
        };
        let dirty = run(&["status", "--porcelain"])
            .map(|s| s.lines().filter(|l| !l.trim().is_empty()).count() as i64)
            .unwrap_or(0);
        let ahead = run(&["rev-list", "--count", "@{u}..HEAD"]).and_then(|v| v.parse::<i64>().ok());
        let last_commit = run(&["log", "-1", "--format=%h %s"]).unwrap_or_default();
        let last_commit_at = run(&["log", "-1", "--format=%cI"]).unwrap_or_default();
        Ok(json!({
            "available": true, "workspace": dir, "branch": branch,
            "dirty": dirty, "ahead": ahead,
            "last_commit": last_commit, "last_commit_at": last_commit_at
        }))
    }

    fn primary_workspace(&self, project_id: &str) -> TResult<Option<String>> {
        Ok(self
            .db
            .query_row(
                "SELECT path FROM t2_workspaces WHERE project_id=?
                 ORDER BY CASE role WHEN 'main' THEN 0 ELSE 1 END, path LIMIT 1",
                [project_id],
                |r| r.get::<_, String>(0),
            )
            .optional()?)
    }

    /// Open a folder in the OS file manager. Only folders bound to the project can be opened:
    /// this endpoint launches a process, so the path is never taken on trust.
    fn open_folder(&self, body: Value) -> TResult<Value> {
        let project_id = required_text(&body, "project_id")?;
        let requested = normalized_directory(body["path"].as_str().unwrap_or(""));
        let mut st = self
            .db
            .prepare("SELECT path FROM t2_workspaces WHERE project_id=?")?;
        let bound: Vec<String> = st
            .query_map([&project_id], |r| r.get::<_, String>(0))?
            .collect::<Result<_, _>>()?;
        let target = if requested.is_empty() {
            self.primary_workspace(&project_id)?.ok_or_else(|| {
                ApiError(400, "this project has no workspace to open".into())
            })?
        } else if bound.contains(&requested) {
            requested
        } else {
            return Err(ApiError(
                400,
                "only folders bound to this project can be opened".into(),
            ));
        };
        let native = if cfg!(windows) {
            target.replace('/', "\\")
        } else {
            target.clone()
        };
        if !std::path::Path::new(&native).is_dir() {
            return Err(ApiError(404, format!("folder does not exist: {target}")));
        }
        #[cfg(windows)]
        let result: TResult<Value> = {
            std::process::Command::new("explorer.exe")
                .arg(&native)
                .spawn()
                .map_err(|e| ApiError(500, format!("cannot open the folder: {e}")))?;
            Ok(json!({ "opened": true, "path": target }))
        };
        #[cfg(not(windows))]
        let result: TResult<Value> = {
            let _ = native;
            Err(ApiError(
                501,
                "opening a folder is only implemented on Windows".into(),
            ))
        };
        result
    }

    /// Rule-based aggregation for daily / weekly reports. No model, no invention.
    fn report(&self, body: Value) -> TResult<Value> {
        let from = body["from"].as_str().unwrap_or("").trim().to_string();
        let to = body["to"].as_str().unwrap_or("").trim().to_string();
        let project_id = text(&body, "project_id");
        for (label, value) in [("from", &from), ("to", &to)] {
            if !value.is_empty() && chrono::NaiveDate::parse_from_str(value, "%Y-%m-%d").is_err() {
                return Err(ApiError(400, format!("{label} must be YYYY-MM-DD")));
            }
        }
        let mut sql = String::from(
            "SELECT l.project_id,p.name,l.task_id,t.title,l.at,l.actor,l.summary,l.state_after,l.next_after
             FROM t2_logs l JOIN t2_tasks t ON t.id=l.task_id
             JOIN t2_projects p ON p.id=l.project_id WHERE 1=1",
        );
        let mut args: Vec<String> = Vec::new();
        if !project_id.is_empty() {
            sql.push_str(" AND l.project_id=?");
            args.push(project_id.clone());
        }
        if !from.is_empty() {
            sql.push_str(" AND substr(l.at,1,10)>=?");
            args.push(from.clone());
        }
        if !to.is_empty() {
            sql.push_str(" AND substr(l.at,1,10)<=?");
            args.push(to.clone());
        }
        sql.push_str(" ORDER BY l.at DESC");
        let mut st = self.db.prepare(&sql)?;
        let rows = st.query_map(rusqlite::params_from_iter(args.iter()), |r| {
            Ok(json!({
                "project_id": r.get::<_, String>(0)?,
                "project": r.get::<_, String>(1)?,
                "task_id": r.get::<_, String>(2)?,
                "task": r.get::<_, String>(3)?,
                "at": r.get::<_, String>(4)?,
                "actor": r.get::<_, String>(5)?,
                "summary": r.get::<_, String>(6)?,
                "state_after": r.get::<_, String>(7)?,
                "next_after": r.get::<_, String>(8)?,
            }))
        })?;
        let entries = rows.collect::<Result<Vec<_>, _>>()?;

        // 缺口也是这段区间里发生过的事：会话改了工作区、却没写任何记录。
        // 之后补了日志的缺口不算——那件事已经被记录了。
        let mut gap_sql = String::from(
            "SELECT s.project_id,p.name,s.host,s.closed_at,s.gap_reason
             FROM t2_sessions s JOIN t2_projects p ON p.id=s.project_id
             WHERE s.gap=1 AND s.closed_at IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM t2_logs l
                               WHERE l.project_id=s.project_id AND l.at>s.closed_at)",
        );
        let mut gap_args: Vec<String> = Vec::new();
        if !project_id.is_empty() {
            gap_sql.push_str(" AND s.project_id=?");
            gap_args.push(project_id);
        }
        if !from.is_empty() {
            gap_sql.push_str(" AND substr(s.closed_at,1,10)>=?");
            gap_args.push(from.clone());
        }
        if !to.is_empty() {
            gap_sql.push_str(" AND substr(s.closed_at,1,10)<=?");
            gap_args.push(to.clone());
        }
        gap_sql.push_str(" ORDER BY s.closed_at DESC");
        let gaps: Vec<Value> = {
            let mut gst = self.db.prepare(&gap_sql)?;
            let grows = gst.query_map(rusqlite::params_from_iter(gap_args.iter()), |r| {
                Ok(json!({
                    "project_id": r.get::<_, String>(0)?,
                    "project": r.get::<_, String>(1)?,
                    "host": r.get::<_, String>(2)?,
                    "at": r.get::<_, String>(3)?,
                    "reason": r.get::<_, Option<String>>(4)?,
                }))
            })?;
            grows.collect::<Result<Vec<_>, _>>()?
        };

        Ok(json!({
            "from": from, "to": to, "entries": entries, "gaps": gaps,
            "gaps_note": "days without entries are missing records, not missing work"
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn store() -> TaskStore {
        TaskStore::open_in_memory().unwrap()
    }
    fn project(s: &mut TaskStore, name: &str, paths: &[&str]) -> String {
        let workspaces: Vec<Value> = paths.iter().map(|p| json!({"path": p})).collect();
        s.route(
            "POST",
            "/api/v2/projects",
            json!({"name": name, "workspaces": workspaces}),
        )
        .unwrap()["id"]
            .as_str()
            .unwrap()
            .to_string()
    }
    fn task(s: &mut TaskStore, project_id: &str, title: &str) -> String {
        s.route(
            "POST",
            "/api/v2/tasks",
            json!({"project_id": project_id, "title": title, "goal": "why this exists"}),
        )
        .unwrap()["id"]
            .as_str()
            .unwrap()
            .to_string()
    }

    #[test]
    fn a_project_can_own_several_folders_and_resolve_picks_the_deepest() {
        let mut s = store();
        let id = project(
            &mut s,
            "App",
            &["E:\\Work\\App", "E:\\Work\\App\\crates\\core", "E:\\Work\\Docs"],
        );
        let listed = s.route("GET", "/api/v2/projects", json!({})).unwrap();
        assert_eq!(listed["projects"][0]["workspaces"].as_array().unwrap().len(), 3);

        let deep = s
            .route("POST", "/api/v2/resolve", json!({"cwd": "e:/work/app/crates/core/src"}))
            .unwrap();
        assert_eq!(deep["project_id"], id.as_str());
        assert_eq!(deep["workspace"], "e:/work/app/crates/core");

        let shallow = s
            .route("POST", "/api/v2/resolve", json!({"cwd": "E:/Work/App/tools"}))
            .unwrap();
        assert_eq!(shallow["workspace"], "e:/work/app");

        // A sibling folder with the same prefix is not inside the project.
        let sibling = s
            .route("POST", "/api/v2/resolve", json!({"cwd": "e:/work/app2"}))
            .unwrap();
        assert!(sibling["project_id"].is_null());
        assert_eq!(sibling["matched_by"].is_null(), true);

        let empty = s.route("POST", "/api/v2/resolve", json!({"cwd": "   "})).unwrap();
        assert!(empty["project_id"].is_null());
    }

    /// 同一台 Windows 机器上,界面里绑的目录和另一路传进来的 cwd 常常一个带 `\\?\` 扩展前缀、
    /// 一个不带。两者必须解析到同一个项目;老库里带前缀的存量绑定也要能认出来。
    #[test]
    fn a_windows_extended_prefix_does_not_hide_a_workspace() {
        let mut s = store();
        let id = project(&mut s, "App", &[r"\\?\E:\Work\App"]);
        let resolved = s
            .route("POST", "/api/v2/resolve", json!({"cwd": "E:/Work/App/src"}))
            .unwrap();
        assert_eq!(resolved["project_id"], id.as_str());
        assert_eq!(resolved["workspace"], "e:/work/app");

        // 存量行(旧版本写进去的带前缀路径):读出来比较前也要归一。
        let legacy = project(&mut s, "Legacy", &["e:/legacy/app"]);
        s.db.execute(
            "UPDATE t2_workspaces SET path=? WHERE project_id=?",
            params![r"\\?\e:\legacy\app", &legacy],
        )
        .unwrap();
        let resolved = s
            .route("POST", "/api/v2/resolve", json!({"cwd": "e:/legacy/app/x"}))
            .unwrap();
        assert_eq!(resolved["project_id"], legacy.as_str());
    }

    #[test]
    fn one_folder_belongs_to_one_project_only() {
        let mut s = store();
        let first = project(&mut s, "First", &["e:/work/shared"]);
        let err = s
            .route(
                "POST",
                "/api/v2/projects",
                json!({"name": "Second", "workspaces": [{"path": "E:\\Work\\Shared"}]}),
            )
            .unwrap_err();
        assert_eq!(err.0, 409, "a folder may not be claimed twice: {err:?}");
        assert!(err.1.contains(&first));
    }

    #[test]
    fn duplicate_project_names_are_refused_instead_of_silently_forked() {
        let mut s = store();
        project(&mut s, "App", &[]);
        let err = s
            .route("POST", "/api/v2/projects", json!({"name": "App"}))
            .unwrap_err();
        assert_eq!(err.0, 409);
    }

    #[test]
    fn a_task_needs_a_goal_and_a_log_needs_an_actor() {
        let mut s = store();
        let pid = project(&mut s, "App", &[]);
        let err = s
            .route(
                "POST",
                "/api/v2/tasks",
                json!({"project_id": pid, "title": "no goal"}),
            )
            .unwrap_err();
        assert_eq!(err.0, 400);
        let tid = task(&mut s, &pid, "one");
        let err = s
            .route(
                "POST",
                "/api/v2/log",
                json!({"task_id": tid, "summary": "did something"}),
            )
            .unwrap_err();
        assert_eq!(err.0, 400, "actor is what makes a log attributable");
    }

    #[test]
    fn done_requires_every_criterion_and_blocked_requires_a_blocker() {
        let mut s = store();
        let pid = project(&mut s, "App", &[]);
        let t = s
            .route(
                "POST",
                "/api/v2/tasks",
                json!({
                    "project_id": pid, "title": "ship", "goal": "release",
                    "done_criteria": [{"text": "tests green"}, {"text": "docs updated"}]
                }),
            )
            .unwrap();
        let tid = t["id"].as_str().unwrap().to_string();
        assert_eq!(t["state"], "todo");

        let err = s
            .route(
                "POST",
                "/api/v2/log",
                json!({"task_id": tid, "summary": "done", "actor": "claude-code", "state": "done"}),
            )
            .unwrap_err();
        assert_eq!(err.0, 400);
        assert!(err.1.contains("criterion"));

        let err = s
            .route(
                "POST",
                "/api/v2/log",
                json!({"task_id": tid, "summary": "stuck", "actor": "codex", "state": "blocked"}),
            )
            .unwrap_err();
        assert_eq!(err.0, 400);
        assert!(err.1.contains("blocker"));

        let ok = s
            .route(
                "POST",
                "/api/v2/log",
                json!({
                    "task_id": tid, "summary": "stuck on nexus access", "actor": "codex",
                    "state": "blocked", "blockers": ["no read-only account yet"],
                    "next_step": "ask for the account"
                }),
            )
            .unwrap();
        assert_eq!(ok["task"]["state"], "blocked");
        assert_eq!(ok["task"]["next_step"], "ask for the account");

        let version = ok["task"]["version"].as_i64().unwrap();
        let cleared = s
            .route(
                "POST",
                "/api/v2/tasks",
                json!({
                    "task_id": tid, "expected_version": version, "state": "done",
                    "blockers": [], "done_criteria": [{"text": "tests green", "done": true},
                                                      {"text": "docs updated", "done": true}]
                }),
            )
            .unwrap();
        assert_eq!(cleared["state"], "done");
    }

    #[test]
    fn updates_require_the_version_you_read() {
        let mut s = store();
        let pid = project(&mut s, "App", &[]);
        let tid = task(&mut s, &pid, "one");
        let err = s
            .route(
                "POST",
                "/api/v2/tasks",
                json!({"task_id": tid, "expected_version": 9, "title": "two"}),
            )
            .unwrap_err();
        assert_eq!(err.0, 409);
    }

    #[test]
    fn the_same_event_id_never_writes_twice() {
        let mut s = store();
        let pid = project(&mut s, "App", &[]);
        let tid = task(&mut s, &pid, "one");
        let body = json!({
            "task_id": tid, "summary": "wrote the DDL", "actor": "claude-code",
            "event_id": "host:session-1:stage-1", "next_step": "run the migration"
        });
        let first = s.route("POST", "/api/v2/log", body.clone()).unwrap();
        let second = s.route("POST", "/api/v2/log", body).unwrap();
        assert_eq!(first["log_id"], second["log_id"]);
        let logs = s
            .route("POST", "/api/v2/report", json!({}))
            .unwrap()["entries"]
            .as_array()
            .unwrap()
            .len();
        assert_eq!(logs, 1, "a retried hook must not duplicate the log");
    }

    #[test]
    fn report_groups_logs_by_day_and_keeps_blockers_visible() {
        let mut s = store();
        let pid = project(&mut s, "App", &[]);
        let tid = task(&mut s, &pid, "one");
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "first", "actor": "human"}),
        )
        .unwrap();
        let report = s
            .route("POST", "/api/v2/report", json!({"from": "2000-01-01"}))
            .unwrap();
        let entries = report["entries"].as_array().unwrap();
        assert_eq!(entries.len(), 1);
        assert_eq!(entries[0]["project"], "App");
        assert_eq!(entries[0]["task"], "one");
        assert!(report["gaps_note"].as_str().unwrap().contains("missing records"));
    }

    #[test]
    fn handoff_carries_the_next_step_the_blocker_and_the_folder_to_open() {
        let mut s = store();
        let pid = project(&mut s, "App", &["E:\\work\\app"]);
        let tid = s
            .route(
                "POST",
                "/api/v2/tasks",
                json!({"project_id": pid, "title": "one", "goal": "ship it"}),
            )
            .unwrap()["id"]
            .as_str()
            .unwrap()
            .to_string();
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "stuck", "actor": "codex", "state": "blocked",
                   "blockers": ["no access"], "next_step": "ask for access"}),
        )
        .unwrap();
        let handoff = s.route("POST", "/api/v2/handoff", json!({"project_id": pid})).unwrap();
        let md = handoff["markdown"].as_str().unwrap();
        assert!(md.contains("ship it"), "goal must survive the handoff: {md}");
        assert!(md.contains("ask for access"), "next step must survive: {md}");
        assert!(md.contains("no access"), "blockers must survive: {md}");
        assert_eq!(handoff["workspace"], "e:/work/app");
        assert!(md.contains("e:/work/app"), "the folder to open must be in the text: {md}");
    }

    #[test]
    fn evidence_says_why_it_has_nothing_instead_of_showing_zeros() {
        let mut s = store();
        let pid = project(&mut s, "App", &[]);
        let none = s.route("POST", "/api/v2/evidence", json!({"project_id": pid})).unwrap();
        assert_eq!(none["available"], false);
        assert!(none["reason"].as_str().unwrap().contains("工作区"));

        s.route(
            "POST",
            "/api/v2/projects/bind",
            json!({"project_id": pid, "path": "E:\\definitely\\not\\here"}),
        )
        .unwrap();
        let missing = s.route("POST", "/api/v2/evidence", json!({"project_id": pid})).unwrap();
        assert_eq!(missing["available"], false);
        assert!(missing["reason"].as_str().unwrap().contains("不存在"));
    }

    #[test]
    fn open_folder_never_launches_a_path_the_project_does_not_own() {
        let mut s = store();
        let pid = project(&mut s, "App", &[]);
        let err = s
            .route("POST", "/api/v2/open-folder", json!({"project_id": pid}))
            .unwrap_err();
        assert_eq!(err.0, 400, "no workspace means nothing to open");
        let err = s
            .route(
                "POST",
                "/api/v2/open-folder",
                json!({"project_id": pid, "path": "C:\\Windows"}),
            )
            .unwrap_err();
        assert_eq!(err.0, 400, "an unbound path must be refused before any spawn");

        // Bound but absent on disk: 404, and still no process started.
        s.route(
            "POST",
            "/api/v2/projects/bind",
            json!({"project_id": pid, "path": "E:\\definitely\\not\\here"}),
        )
        .unwrap();
        let err = s
            .route("POST", "/api/v2/open-folder", json!({"project_id": pid}))
            .unwrap_err();
        assert_eq!(err.0, 404);
    }

    #[test]
    fn adopt_appends_never_overwrites_and_dry_run_writes_nothing() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-adopt-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "Adopt", &[dir_s.as_str()]);
        std::fs::write(dir.join("AGENTS.md"), "existing content\n").unwrap();

        let body = json!({"project_id": pid, "api_url": "http://127.0.0.1:9999"});
        let mut dry = body.clone();
        dry["dry_run"] = json!(true);
        let plan = s.route("POST", "/api/v2/projects/adopt", dry).unwrap();
        assert_eq!(plan["dry_run"], true);
        assert!(
            plan["actions"].as_array().unwrap().iter().any(|a| a["file"] == "AGENTS.md" && a["status"] == "appended"),
            "dry_run 应报告将追加：{plan}"
        );
        assert!(!dir.join("CLAUDE.md").exists(), "dry_run 不能写盘");

        s.route("POST", "/api/v2/projects/adopt", body.clone()).unwrap();
        let agents = std::fs::read_to_string(dir.join("AGENTS.md")).unwrap();
        assert!(agents.starts_with("existing content"), "已有内容必须保留");
        assert!(agents.contains("task-center:begin"), "应追加带标记的接入段");
        assert!(dir.join("CLAUDE.md").exists(), "没有就新建");

        // 再跑一次：标记已存在 → 状态 exists，且不重复追加
        let again = s.route("POST", "/api/v2/projects/adopt", body).unwrap();
        let agents2 = std::fs::read_to_string(dir.join("AGENTS.md")).unwrap();
        assert_eq!(agents2.matches("task-center:begin").count(), 1, "不能重复追加");
        assert!(again["actions"].as_array().unwrap().iter().any(|a| a["file"] == "AGENTS.md" && a["status"] == "exists"));

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn adopt_refuses_a_project_without_workspace() {
        let mut s = store();
        let pid = project(&mut s, "Empty", &[]);
        let err = s
            .route("POST", "/api/v2/projects/adopt", json!({"project_id": pid, "api_url": "http://x"}))
            .unwrap_err();
        assert_eq!(err.0, 400);
        assert!(err.1.contains("bind a folder"));
    }

    #[test]
    fn task_lists_put_blocked_first_because_that_is_the_only_order_that_matters() {
        let mut s = store();
        let pid = project(&mut s, "App", &[]);
        let a = task(&mut s, &pid, "done already");
        let b = task(&mut s, &pid, "blocked one");
        let version = s
            .route("POST", "/api/v2/tasks/list", json!({"project_id": pid}))
            .unwrap()["tasks"][0]["version"]
            .as_i64()
            .unwrap();
        s.route(
            "POST",
            "/api/v2/tasks",
            json!({"task_id": a, "expected_version": version, "state": "abandoned"}),
        )
        .ok();
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": b, "summary": "stuck", "actor": "human", "state": "blocked",
                   "blockers": ["waiting on access"]}),
        )
        .unwrap();
        let listed = s.route("POST", "/api/v2/tasks/list", json!({"project_id": pid})).unwrap();
        assert_eq!(listed["tasks"][0]["id"], b.as_str());
    }

    /// 两条连接 = 两个写者，同一个库。要保证的是三件事：
    /// 1) 两个写者都落库、版本严格递增、谁也没覆盖谁（不是丢更新）；
    /// 2) 被状态机拒绝的写入一条日志都不留（事务全有或全无）；
    /// 3) 同一个 event_id 跨连接重试只写一条。
    #[test]
    fn two_writers_append_in_order_and_a_refused_write_leaves_no_log_row() {
        let dir = std::env::temp_dir().join(format!("gm-race-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let db = dir.join("tasks-v2.db");
        let mut a = TaskStore::open(&db).unwrap();
        let pid = project(&mut a, "Race", &[]);
        let tid = task(&mut a, &pid, "同一个任务");
        let mut b = TaskStore::open(&db).unwrap();

        b.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "B 写的", "actor": "codex",
                   "state": "doing", "next_step": "B 的下一步"}),
        )
        .unwrap();
        a.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "A 写的", "actor": "claude-code",
                   "state": "doing", "next_step": "A 的下一步"}),
        )
        .unwrap();

        let after = a.route("POST", "/api/v2/tasks/list", json!({"project_id": pid})).unwrap();
        assert_eq!(after["tasks"][0]["version"], 3, "两条写入 → 版本从 1 推到 3");
        assert_eq!(after["tasks"][0]["next_step"], "A 的下一步", "后写的赢，且没有 halfway 状态");
        let report = a.route("POST", "/api/v2/report", json!({})).unwrap();
        assert_eq!(report["entries"].as_array().unwrap().len(), 2, "两条日志都在：{report}");

        // 被状态机拒绝：blocked 没有 blocker。日志一行都不该留，版本也不该动。
        let err = b
            .route(
                "POST",
                "/api/v2/log",
                json!({"task_id": tid, "summary": "假装卡住", "actor": "codex", "state": "blocked"}),
            )
            .unwrap_err();
        assert_eq!(err.0, 400);
        let report2 = a.route("POST", "/api/v2/report", json!({})).unwrap();
        assert_eq!(report2["entries"].as_array().unwrap().len(), 2, "被拒的写入不能留日志");
        let again = a.route("POST", "/api/v2/tasks/list", json!({"project_id": pid})).unwrap();
        assert_eq!(again["tasks"][0]["version"], 3, "被拒的写入不能推进版本");

        // 同一个 event_id 由两个连接各写一次：只落一条，第二次拿到第一次的结果。
        let one = json!({"task_id": tid, "summary": "重试的一次", "actor": "dsh",
                         "state": "doing", "event_id": "race:evt"});
        let r1 = a.route("POST", "/api/v2/log", one.clone()).unwrap();
        let r2 = b.route("POST", "/api/v2/log", one).unwrap();
        assert_eq!(r1["log_id"], r2["log_id"], "同 event_id 必须返回同一份结果");
        let report3 = a.route("POST", "/api/v2/report", json!({})).unwrap();
        assert_eq!(report3["entries"].as_array().unwrap().len(), 3, "重试不新增日志");

        std::fs::remove_dir_all(&dir).ok();
    }

    /// 同样的证伪实验，针对 task_set：两个写者都拿着 v1，只有一个能成功。
    #[test]
    fn the_second_task_update_with_the_same_version_is_refused() {
        let dir = std::env::temp_dir().join(format!("gm-race2-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let db = dir.join("tasks-v2.db");
        let mut a = TaskStore::open(&db).unwrap();
        let pid = project(&mut a, "Race2", &[]);
        let tid = task(&mut a, &pid, "同一个任务");

        a.route(
            "POST",
            "/api/v2/tasks",
            json!({"task_id": tid, "expected_version": 1, "title": "A 改的"}),
        )
        .unwrap();
        let mut b = TaskStore::open(&db).unwrap();
        let err = b
            .route(
                "POST",
                "/api/v2/tasks",
                json!({"task_id": tid, "expected_version": 1, "title": "B 改的"}),
            )
            .unwrap_err();
        assert_eq!(err.0, 409, "同一个版本只能写一次：{err:?}");
        let listed = a.route("POST", "/api/v2/tasks/list", json!({"project_id": pid})).unwrap();
        assert_eq!(listed["tasks"][0]["title"], "A 改的");

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn importing_the_same_folder_twice_reuses_the_project_instead_of_forking() {
        let mut s = store();
        let base = std::env::temp_dir().join(format!("gm-imp-{}", uuid::Uuid::new_v4()));
        let repo = base.join("my-app");
        let other = base.join("other");
        std::fs::create_dir_all(&repo).unwrap();
        std::fs::create_dir_all(&other).unwrap();
        let repo_s = repo.to_str().unwrap().to_string();

        // dry_run 只回答会发生什么
        let dry = s
            .route("POST", "/api/v2/projects/import", json!({"path": repo_s, "dry_run": true}))
            .unwrap();
        assert_eq!(dry["status"], "would_create");
        assert_eq!(dry["name"], "my-app");
        let after_dry = s.route("GET", "/api/v2/projects", json!({})).unwrap();
        assert_eq!(after_dry["projects"].as_array().unwrap().len(), 0, "dry_run 不能建项目");

        let created = s.route("POST", "/api/v2/projects/import", json!({"path": repo_s})).unwrap();
        assert_eq!(created["status"], "created");
        assert_eq!(created["name"], "my-app");

        // 同一个文件夹再来一次：复用，不新建
        let again = s.route("POST", "/api/v2/projects/import", json!({"path": repo_s})).unwrap();
        assert_eq!(again["status"], "reused");
        assert_eq!(again["project_id"], created["project_id"]);
        assert_eq!(
            s.route("GET", "/api/v2/projects", json!({})).unwrap()["projects"]
                .as_array()
                .unwrap()
                .len(),
            1
        );

        // 重名：让人决定，不替人改名
        let conflict = s
            .route(
                "POST",
                "/api/v2/projects/import",
                json!({"path": other.to_str().unwrap(), "name": "my-app"}),
            )
            .unwrap();
        assert_eq!(conflict["status"], "needs_confirm");

        // 把父目录导进来会包住已有项目：同样要确认
        let overlap = s
            .route("POST", "/api/v2/projects/import", json!({"path": base.to_str().unwrap()}))
            .unwrap();
        assert_eq!(overlap["status"], "needs_confirm", "父目录包含已有工作区时必须确认：{overlap}");
        assert_eq!(overlap["overlapping"].as_array().unwrap().len(), 1);

        std::fs::remove_dir_all(&base).ok();
    }

    #[test]
    fn a_backup_round_trips_into_an_empty_store_and_refuses_a_used_one() {
        let mut src = store();
        let pid = project(&mut src, "Backup", &[]);
        let tid = task(&mut src, &pid, "备份我");
        src.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "一条日志", "actor": "human",
                   "state": "doing", "event_id": "bk:1"}),
        )
        .unwrap();
        let dump = src.route("GET", "/api/v2/backup", json!({})).unwrap();
        assert_eq!(dump["format"], "task-center-v2");
        assert_eq!(dump["schema_version"], 1);
        assert_eq!(dump["counts"]["t2_logs"], 1);
        assert_eq!(dump["counts"]["t2_events"], 1);

        let mut dst = store();
        let dry = dst
            .route("POST", "/api/v2/backup/restore", json!({"payload": dump.clone(), "dry_run": true}))
            .unwrap();
        assert_eq!(dry["status"], "would_restore");
        assert!(
            dst.route("POST", "/api/v2/tasks/list", json!({})).unwrap()["tasks"]
                .as_array()
                .unwrap()
                .is_empty(),
            "dry_run 不能写任何东西"
        );

        let ok = dst
            .route("POST", "/api/v2/backup/restore", json!({"payload": dump.clone()}))
            .unwrap();
        assert_eq!(ok["status"], "restored");
        let listed = dst.route("POST", "/api/v2/tasks/list", json!({"project_id": pid})).unwrap();
        assert_eq!(listed["tasks"][0]["title"], "备份我");
        let report = dst.route("POST", "/api/v2/report", json!({})).unwrap();
        assert_eq!(report["entries"][0]["summary"], "一条日志");

        // 恢复进非空库：必须拒绝，而不是合并或覆盖
        let again = dst.route("POST", "/api/v2/backup/restore", json!({"payload": dump}));
        assert_eq!(again.unwrap_err().0, 409);
    }

    #[test]
    fn a_corrupted_backup_is_refused_before_it_touches_the_store() {
        let mut s = store();
        let not_ours = json!({"format": "something-else", "schema_version": 1,
                              "counts": {}, "tables": {}});
        assert_eq!(
            s.route("POST", "/api/v2/backup/restore", json!({"payload": not_ours}))
                .unwrap_err()
                .0,
            400
        );
        let missing_tables = json!({"format": "task-center-v2", "schema_version": 1,
                                    "counts": {}, "tables": {}});
        assert_eq!(
            s.route("POST", "/api/v2/backup/restore", json!({"payload": missing_tables}))
                .unwrap_err()
                .0,
            400
        );

        let mut src = store();
        let pid = project(&mut src, "B", &[]);
        let _ = task(&mut src, &pid, "t");
        let mut dump = src.route("GET", "/api/v2/backup", json!({})).unwrap();
        dump["counts"]["t2_tasks"] = json!(99); // 声明的行数和实际不符
        let err = s
            .route("POST", "/api/v2/backup/restore", json!({"payload": dump}))
            .unwrap_err();
        assert_eq!(err.0, 400);
        assert!(err.1.contains("declares"), "{err:?}");
    }

    #[test]
    fn status_doc_is_generated_from_the_store_and_never_overwrites_a_hand_edit() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-doc-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "Doc", &[dir_s.as_str()]);
        let tid = task(&mut s, &pid, "写文档");
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "第一条记录", "actor": "human",
                   "state": "doing", "next_step": "导出文档"}),
        )
        .unwrap();

        // 还没有工作区文件时：missing
        let missing = s.route("POST", "/api/v2/project/drift", json!({"project_id": pid})).unwrap();
        assert_eq!(missing["status"], "missing");

        let out = s.route("POST", "/api/v2/project/export", json!({"project_id": pid})).unwrap();
        assert_eq!(out["status"], "created");
        let doc = dir.join(".task-center").join("status.md");
        assert!(doc.exists(), "文档应该写在 <工作区>/.task-center/status.md");
        let text = std::fs::read_to_string(&doc).unwrap();
        assert!(text.contains("# Doc · 项目状态"));
        assert!(text.contains("第一条记录"), "文档里要有最近的记录");
        assert!(text.contains("下一步：导出文档"));

        // 库没变 → clean；再导一次 → unchanged
        assert_eq!(
            s.route("POST", "/api/v2/project/drift", json!({"project_id": pid})).unwrap()["status"],
            "clean"
        );
        assert_eq!(
            s.route("POST", "/api/v2/project/export", json!({"project_id": pid})).unwrap()["status"],
            "unchanged"
        );

        // 人手改正文 → 必须被识别为 edited，且导出不覆盖它，只写 .new
        let hand_edited = text.replace("第一条记录", "我手改的一句");
        std::fs::write(&doc, &hand_edited).unwrap();
        let drift = s.route("POST", "/api/v2/project/drift", json!({"project_id": pid})).unwrap();
        assert_eq!(drift["status"], "edited");

        let again = s.route("POST", "/api/v2/project/export", json!({"project_id": pid})).unwrap();
        assert_eq!(again["status"], "edited");
        assert_eq!(
            std::fs::read_to_string(&doc).unwrap(),
            hand_edited,
            "手改的内容不能被覆盖"
        );
        assert!(doc.with_file_name("status.md.new").exists(), "新内容写到 .new");

        // 库里有了新进展 → 文档变 stale，但仍不算"被改过"
        let doc2 = std::fs::read_to_string(&out_file(&dir)).unwrap_or_default();
        let _ = doc2;
        std::fs::write(&doc, &text).unwrap(); // 恢复成我们生成的那份
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "第二条记录", "actor": "codex", "state": "doing"}),
        )
        .unwrap();
        let stale = s.route("POST", "/api/v2/project/drift", json!({"project_id": pid})).unwrap();
        assert_eq!(stale["status"], "stale", "库比文档新时必须标 stale：{stale}");

        std::fs::remove_dir_all(&dir).ok();
    }

    fn out_file(dir: &std::path::Path) -> std::path::PathBuf {
        dir.join(".task-center").join("status.md")
    }

    #[test]
    fn exporting_a_document_needs_a_workspace() {
        let mut s = store();
        let pid = project(&mut s, "NoFolder", &[]);
        assert_eq!(
            s.route("POST", "/api/v2/project/export", json!({"project_id": pid}))
                .unwrap_err()
                .0,
            400
        );
        assert_eq!(
            s.route("POST", "/api/v2/project/drift", json!({"project_id": pid}))
                .unwrap_err()
                .0,
            400
        );
    }

    #[test]
    fn unadopt_restores_what_adopt_wrote_and_leaves_edited_files_alone() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-undo-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "Undo", &[dir_s.as_str()]);
        std::fs::write(dir.join("AGENTS.md"), "原有内容\n").unwrap();

        let body = json!({"project_id": pid, "api_url": "http://127.0.0.1:9999"});
        s.route("POST", "/api/v2/projects/adopt", body).unwrap();
        assert!(std::fs::read_to_string(dir.join("AGENTS.md"))
            .unwrap()
            .contains("task-center:begin"));
        assert!(dir.join("CLAUDE.md").exists());

        // 接入之后人又改了 CLAUDE.md：撤销时不能碰它
        let edited = std::fs::read_to_string(dir.join("CLAUDE.md")).unwrap() + "\n我自己加的\n";
        std::fs::write(dir.join("CLAUDE.md"), &edited).unwrap();

        let dry = s
            .route("POST", "/api/v2/projects/unadopt", json!({"project_id": pid, "dry_run": true}))
            .unwrap();
        assert_eq!(dry["dry_run"], true);
        assert!(
            std::fs::read_to_string(dir.join("AGENTS.md")).unwrap().contains("task-center:begin"),
            "dry_run 不能动任何文件"
        );

        let res = s.route("POST", "/api/v2/projects/unadopt", json!({"project_id": pid})).unwrap();
        let acts = res["actions"].as_array().unwrap().to_vec();
        assert_eq!(
            std::fs::read_to_string(dir.join("AGENTS.md")).unwrap().trim(),
            "原有内容",
            "追加过的文件要恢复成原来的样子"
        );
        assert_eq!(
            std::fs::read_to_string(dir.join("CLAUDE.md")).unwrap(),
            edited,
            "被改过的文件不能被删或被覆盖"
        );
        assert!(acts.iter().any(|a| a["file"] == "CLAUDE.md" && a["status"] == "skipped"));

        // 再撤一次：没有可撤的了
        let again = s.route("POST", "/api/v2/projects/unadopt", json!({"project_id": pid})).unwrap();
        assert_eq!(again["actions"].as_array().unwrap().len(), 0);

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn a_session_that_changed_files_without_a_log_is_recorded_as_a_gap() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-sess-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "Sess", &[dir_s.as_str()]);

        let open = s
            .route("POST", "/api/v2/session/open", json!({"session_id": "s1", "host": "claude-code", "cwd": dir_s}))
            .unwrap();
        assert_eq!(open["project_id"], pid);

        // 会话期间改了文件，却没有写日志
        std::thread::sleep(std::time::Duration::from_millis(20));
        std::fs::write(dir.join("changed.txt"), "edited during the session").unwrap();
        let closed = s.route("POST", "/api/v2/session/close", json!({"session_id": "s1"})).unwrap();
        assert_eq!(closed["status"], "closed");
        assert_eq!(closed["gap"], true, "有产出没记录必须是缺口：{closed}");
        assert_eq!(closed["logs_during_session"], 0);
        assert!(closed["so"].as_str().unwrap().contains("没有写入任何记录"));

        // 重复 close 不重复记账
        let again = s.route("POST", "/api/v2/session/close", json!({"session_id": "s1"})).unwrap();
        assert_eq!(again["status"], "already_closed");

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn a_session_that_wrote_a_log_is_not_a_gap_and_unknown_sessions_are_not_invented() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-sess2-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "Sess2", &[dir_s.as_str()]);
        let tid = task(&mut s, &pid, "干点活");

        s.route("POST", "/api/v2/session/open", json!({"session_id": "s2", "host": "codex", "cwd": dir_s}))
            .unwrap();
        std::thread::sleep(std::time::Duration::from_millis(20));
        std::fs::write(dir.join("work.txt"), "did something").unwrap();
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "做了事并写了记录", "actor": "codex", "state": "doing"}),
        )
        .unwrap();
        let closed = s.route("POST", "/api/v2/session/close", json!({"session_id": "s2"})).unwrap();
        assert_eq!(closed["gap"], false, "有日志就不算缺口：{closed}");
        assert_eq!(closed["logs_during_session"], 1);

        let unknown = s.route("POST", "/api/v2/session/close", json!({"session_id": "never-opened"})).unwrap();
        assert_eq!(unknown["status"], "unknown");
        assert!(!unknown["so"].as_str().unwrap().is_empty());

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn a_gap_stops_counting_once_a_later_log_is_written() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-gap-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "Gap", &[dir_s.as_str()]);
        let tid = task(&mut s, &pid, "有产出");

        s.route("POST", "/api/v2/session/open", json!({"session_id": "g1", "host": "claude-code", "cwd": dir_s}))
            .unwrap();
        std::thread::sleep(std::time::Duration::from_millis(20));
        std::fs::write(dir.join("a.txt"), "work").unwrap();
        s.route("POST", "/api/v2/session/close", json!({"session_id": "g1"})).unwrap();

        let before = s.route("GET", "/api/v2/activity", json!({})).unwrap();
        let gaps = before["gaps"].as_array().unwrap();
        assert_eq!(gaps.len(), 1, "缺口应该出现在 activity 里：{before}");
        assert_eq!(gaps[0]["project_id"], pid);

        // 之后补一条日志：缺口不再成立
        std::thread::sleep(std::time::Duration::from_millis(20));
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "补记刚才干的事", "actor": "human", "state": "doing"}),
        )
        .unwrap();
        let after = s.route("GET", "/api/v2/activity", json!({})).unwrap();
        assert!(
            after["gaps"].as_array().unwrap().is_empty(),
            "补了日志就不该再报缺口：{after}"
        );
        assert_eq!(after["sessions"].as_array().unwrap().len(), 1, "会话记录本身要保留");

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn archiving_hides_a_project_without_touching_a_single_record() {
        let mut s = store();
        let pid = project(&mut s, "Archive", &[]);
        let tid = task(&mut s, &pid, "留着");
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "有记录", "actor": "human", "state": "doing"}),
        )
        .unwrap();

        s.route("POST", "/api/v2/projects/archive", json!({"project_id": pid})).unwrap();
        let after = s.route("GET", "/api/v2/projects", json!({})).unwrap();
        assert_eq!(after["projects"][0]["status"], "archived");
        let report = s.route("POST", "/api/v2/report", json!({})).unwrap();
        assert_eq!(report["entries"].as_array().unwrap().len(), 1, "归档不动任何日志");

        s.route("POST", "/api/v2/projects/unarchive", json!({"project_id": pid})).unwrap();
        let back = s.route("GET", "/api/v2/projects", json!({})).unwrap();
        assert_eq!(back["projects"][0]["status"], "active");
    }

    #[test]
    fn deleting_a_project_requires_the_word_and_removes_every_trace() {
        let mut s = store();
        let pid = project(&mut s, "Remove", &[]);
        let tid = task(&mut s, &pid, "会被删");
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "也会被删", "actor": "human", "state": "doing"}),
        )
        .unwrap();

        let refused = s
            .route("POST", "/api/v2/projects/remove", json!({"project_id": pid}))
            .unwrap_err();
        assert_eq!(refused.0, 400);
        assert!(refused.1.contains("confirm=DELETE"));
        assert_eq!(
            s.route("GET", "/api/v2/projects", json!({})).unwrap()["projects"]
                .as_array()
                .unwrap()
                .len(),
            1,
            "没确认就不能删"
        );

        let gone = s
            .route("POST", "/api/v2/projects/remove", json!({"project_id": pid, "confirm": "DELETE"}))
            .unwrap();
        assert_eq!(gone["status"], "removed");
        assert!(s.route("GET", "/api/v2/projects", json!({})).unwrap()["projects"]
            .as_array()
            .unwrap()
            .is_empty());
        assert!(s.route("POST", "/api/v2/tasks/list", json!({})).unwrap()["tasks"]
            .as_array()
            .unwrap()
            .is_empty());
        assert!(s.route("POST", "/api/v2/report", json!({})).unwrap()["entries"]
            .as_array()
            .unwrap()
            .is_empty());
    }

    #[test]
    fn the_report_lists_a_gap_as_an_event_until_it_is_written_up() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-rgap-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "RepGap", &[dir_s.as_str()]);
        let tid = task(&mut s, &pid, "有产出");

        s.route("POST", "/api/v2/session/open", json!({"session_id": "rg1", "host": "codex", "cwd": dir_s}))
            .unwrap();
        std::thread::sleep(std::time::Duration::from_millis(20));
        std::fs::write(dir.join("f.txt"), "work").unwrap();
        s.route("POST", "/api/v2/session/close", json!({"session_id": "rg1"})).unwrap();

        let report = s.route("POST", "/api/v2/report", json!({})).unwrap();
        let gaps = report["gaps"].as_array().unwrap();
        assert_eq!(gaps.len(), 1, "缺口要出现在报告里：{report}");
        assert_eq!(gaps[0]["host"], "codex");
        assert!(gaps[0]["reason"].as_str().unwrap().contains("没有写入任何记录"));
        assert!(report["entries"].as_array().unwrap().is_empty());

        // 补一条日志后，缺口不再算事件
        std::thread::sleep(std::time::Duration::from_millis(20));
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "补记", "actor": "human", "state": "doing"}),
        )
        .unwrap();
        let after = s.route("POST", "/api/v2/report", json!({})).unwrap();
        assert!(after["gaps"].as_array().unwrap().is_empty(), "补记之后不该再报缺口：{after}");
        assert_eq!(after["entries"].as_array().unwrap().len(), 1);

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn the_status_document_keeps_finished_and_dropped_apart() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-doc2-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "Doc2", &[dir_s.as_str()]);

        let done = task(&mut s, &pid, "做完的事");
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": done, "summary": "交付了", "actor": "human", "state": "done"}),
        )
        .unwrap();
        let dropped = task(&mut s, &pid, "放弃的事");
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": dropped, "summary": "不做了", "actor": "human", "state": "abandoned"}),
        )
        .unwrap();

        s.route("POST", "/api/v2/project/export", json!({"project_id": pid})).unwrap();
        let text = std::fs::read_to_string(dir.join(".task-center").join("status.md")).unwrap();
        assert!(text.contains("## 已完成（1）"), "要有单独的已完成段：{text}");
        assert!(text.contains("## 已放弃（1）"), "要有单独的已放弃段：{text}");
        assert!(text.contains("这些没有做完，是不做了"), "已放弃段要说清它不算完成");
        assert!(!text.contains("## 已结束"), "旧的混在一起的说法不该再出现");

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn the_status_document_names_the_sessions_that_left_nothing_behind() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-doc3-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "Doc3", &[dir_s.as_str()]);
        let tid = task(&mut s, &pid, "有产出");

        s.route("POST", "/api/v2/session/open", json!({"session_id": "d3", "host": "codex", "cwd": dir_s}))
            .unwrap();
        std::thread::sleep(std::time::Duration::from_millis(20));
        std::fs::write(dir.join("x.txt"), "work").unwrap();
        s.route("POST", "/api/v2/session/close", json!({"session_id": "d3"})).unwrap();

        s.route("POST", "/api/v2/project/export", json!({"project_id": pid})).unwrap();
        let doc = dir.join(".task-center").join("status.md");
        let text = std::fs::read_to_string(&doc).unwrap();
        assert!(text.contains("## 未写回的会话（1）"), "要列出没写回的会话：{text}");
        assert!(text.contains("codex"), "要写清是哪个宿主");
        assert!(text.contains("补一条 `task_log` 之后就自动"), "要说明怎么消掉：{text}");

        // 补记之后，这一段就该消失
        std::thread::sleep(std::time::Duration::from_millis(20));
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "补记了刚才那次会话", "actor": "human", "state": "doing"}),
        )
        .unwrap();
        s.route("POST", "/api/v2/project/export", json!({"project_id": pid})).unwrap();
        let after = std::fs::read_to_string(&doc).unwrap();
        assert!(!after.contains("## 未写回的会话"), "补记后不该再列：{after}");
        assert!(after.contains("补记了刚才那次会话"));

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn the_handoff_says_when_the_history_has_an_unwritten_session() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-ho-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "Ho", &[dir_s.as_str()]);
        let tid = task(&mut s, &pid, "要接力");

        let before = s.route("POST", "/api/v2/handoff", json!({"project_id": pid})).unwrap();
        assert!(!before["markdown"].as_str().unwrap().contains("没写记录"), "没缺口就别提");
        assert_eq!(before["gaps"], 0);

        s.route("POST", "/api/v2/session/open", json!({"session_id": "ho", "host": "codex", "cwd": dir_s}))
            .unwrap();
        std::thread::sleep(std::time::Duration::from_millis(20));
        std::fs::write(dir.join("y.txt"), "work").unwrap();
        s.route("POST", "/api/v2/session/close", json!({"session_id": "ho"})).unwrap();

        let after = s.route("POST", "/api/v2/handoff", json!({"project_id": pid})).unwrap();
        let md = after["markdown"].as_str().unwrap();
        assert!(md.contains("没写记录"), "接力摘要要提到没写回的会话：{md}");
        assert!(md.contains("codex"), "要写清是哪个宿主");
        assert_eq!(after["gaps"], 1);

        std::thread::sleep(std::time::Duration::from_millis(20));
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "补记", "actor": "human", "state": "doing"}),
        )
        .unwrap();
        let clean = s.route("POST", "/api/v2/handoff", json!({"project_id": pid})).unwrap();
        assert!(!clean["markdown"].as_str().unwrap().contains("没写记录"), "补记后不再提醒");
        assert_eq!(clean["gaps"], 0);

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn activity_says_how_many_records_came_after_each_session_not_who_wrote_them() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-wb-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "WB", &[dir_s.as_str()]);
        let tid = task(&mut s, &pid, "活");

        // 会话一：改了文件、没写
        s.route("POST", "/api/v2/session/open", json!({"session_id": "wb1", "host": "codex", "cwd": dir_s}))
            .unwrap();
        std::thread::sleep(std::time::Duration::from_millis(20));
        std::fs::write(dir.join("a.txt"), "x").unwrap();
        s.route("POST", "/api/v2/session/close", json!({"session_id": "wb1"})).unwrap();

        let act = s.route("GET", "/api/v2/activity", json!({})).unwrap();
        let wb1 = act["sessions"].as_array().unwrap().iter().find(|s| s["id"] == "wb1").cloned().unwrap();
        assert_eq!(wb1["gap"], true);
        assert_eq!(wb1["logs_after"], 0, "还没有任何后续记录");

        // 会话二期间写了一条记录：只影响"之后有几条"，不声称归因
        std::thread::sleep(std::time::Duration::from_millis(20));
        s.route("POST", "/api/v2/session/open", json!({"session_id": "wb2", "host": "codex", "cwd": dir_s}))
            .unwrap();
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "写了记录", "actor": "codex", "state": "doing"}),
        )
        .unwrap();
        s.route("POST", "/api/v2/session/close", json!({"session_id": "wb2"})).unwrap();

        let act2 = s.route("GET", "/api/v2/activity", json!({})).unwrap();
        let list = act2["sessions"].as_array().unwrap();
        let wb1b = list.iter().find(|s| s["id"] == "wb1").unwrap();
        assert_eq!(wb1b["logs_after"], 1, "之后这个项目多了一条记录");
        assert!(act2["gaps"].as_array().unwrap().is_empty(), "按既有规则缺口不再成立");

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn adoption_status_tracks_what_is_actually_on_disk() {
        let mut s = store();
        let dir = std::env::temp_dir().join(format!("gm-adst-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let pid = project(&mut s, "AdSt", &[dir_s.as_str()]);

        let before = s.route("POST", "/api/v2/projects/adoption", json!({"project_id": pid})).unwrap();
        assert_eq!(before["adopted"], false, "还没接入");
        assert_eq!(before["doc"], false);

        s.route(
            "POST",
            "/api/v2/projects/adopt",
            json!({"project_id": pid, "api_url": "http://127.0.0.1:1"}),
        )
        .unwrap();
        let after = s.route("POST", "/api/v2/projects/adoption", json!({"project_id": pid})).unwrap();
        assert_eq!(after["adopted"], true, "接入后应显示已接入");
        let claude = after["files"].as_array().unwrap().iter()
            .find(|f| f["file"] == "CLAUDE.md").cloned().unwrap();
        assert_eq!(claude["ours"], true, "文件带我们的标记段");

        s.route("POST", "/api/v2/project/export", json!({"project_id": pid})).unwrap();
        let with_doc = s.route("POST", "/api/v2/projects/adoption", json!({"project_id": pid})).unwrap();
        assert_eq!(with_doc["doc"], true, "生成文档后 doc=true");

        s.route("POST", "/api/v2/projects/unadopt", json!({"project_id": pid})).unwrap();
        let gone = s.route("POST", "/api/v2/projects/adoption", json!({"project_id": pid})).unwrap();
        assert_eq!(gone["adopted"], false, "撤销后不再显示已接入");

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn unbinding_a_workspace_keeps_every_task_and_says_when_none_are_left() {
        let base = std::env::temp_dir().join(format!("gm-unbind-{}", uuid::Uuid::new_v4()));
        let a = base.join("a");
        let b = base.join("b");
        std::fs::create_dir_all(&a).unwrap();
        std::fs::create_dir_all(&b).unwrap();
        let mut s = store();
        let pid = project(&mut s, "Unbind", &[a.to_str().unwrap(), b.to_str().unwrap()]);
        let tid = task(&mut s, &pid, "活");
        s.route(
            "POST",
            "/api/v2/log",
            json!({"task_id": tid, "summary": "有记录", "actor": "human", "state": "doing"}),
        )
        .unwrap();

        let one = s
            .route("POST", "/api/v2/workspaces/remove", json!({"project_id": pid, "path": a.to_str().unwrap()}))
            .unwrap();
        assert_eq!(one["remaining"], 1);
        assert_eq!(s.route("POST", "/api/v2/tasks/list", json!({})).unwrap()["tasks"].as_array().unwrap().len(), 1);
        assert_eq!(
            s.route("POST", "/api/v2/report", json!({})).unwrap()["entries"].as_array().unwrap().len(),
            1,
            "解绑不动任何记录"
        );

        let last = s
            .route("POST", "/api/v2/workspaces/remove", json!({"project_id": pid, "path": b.to_str().unwrap()}))
            .unwrap();
        assert_eq!(last["remaining"], 0);
        assert!(last["so"].as_str().unwrap().contains("按目录认项目会失效"));

        let missing = s
            .route("POST", "/api/v2/workspaces/remove", json!({"project_id": pid, "path": a.to_str().unwrap()}))
            .unwrap_err();
        assert_eq!(missing.0, 404);

        std::fs::remove_dir_all(&base).ok();
    }

    #[test]
    fn a_project_can_be_renamed_but_not_onto_an_existing_name() {
        let mut s = store();
        let a = project(&mut s, "旧名字", &[]);
        let _b = project(&mut s, "占着的名字", &[]);

        let renamed = s
            .route("POST", "/api/v2/projects/rename", json!({"project_id": a, "name": "新名字"}))
            .unwrap();
        assert_eq!(renamed["name"], "新名字");
        let names: Vec<String> = s
            .route("GET", "/api/v2/projects", json!({}))
            .unwrap()["projects"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| p["name"].as_str().unwrap_or("").to_string())
            .collect();
        assert!(names.contains(&"新名字".to_string()));

        let clash = s
            .route("POST", "/api/v2/projects/rename", json!({"project_id": a, "name": "占着的名字"}))
            .unwrap_err();
        assert_eq!(clash.0, 409);
        assert!(clash.1.contains("already exists"));

        let blank = s
            .route("POST", "/api/v2/projects/rename", json!({"project_id": a, "name": "   "}))
            .unwrap_err();
        assert_eq!(blank.0, 400);
    }

    #[test]
    fn same_dir_sees_through_windows_path_spellings() {
        assert!(same_dir(Path::new(r"\\?\C:\Users\x\GraphMemory\workspace-v1"), Path::new("c:/users/x/graphmemory/workspace-v1/")));
        assert!(!same_dir(Path::new(r"C:\a\one"), Path::new(r"C:\a\two")));
    }

    #[test]
    fn the_doctor_flags_a_data_directory_that_is_not_the_default_one() {
        let dir = std::env::temp_dir().join(format!("gm-datadir-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let mut s = TaskStore::open(&dir.join("tasks-v2.db")).unwrap();
        let doc = s.route("GET", "/api/v2/doctor", json!({})).unwrap();
        let check = doc["checks"]
            .as_array()
            .unwrap()
            .iter()
            .find(|c| c["key"] == "data_dir")
            .cloned()
            .expect("体检里要有一条数据目录检查");
        assert_eq!(check["level"], "warn", "临时目录不是默认库，应当提醒");
        let detail = check["detail"].as_str().unwrap_or("");
        assert!(detail.contains("启动器"), "要说清两边分别是什么：{detail}");
        assert!(check["fix"].as_str().unwrap_or("").contains("GM_SERVICE_DIR"), "要给出怎么对齐");
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn adopt_refreshes_an_outdated_block_without_touching_anything_else() {
        let dir = std::env::temp_dir().join(format!("gm-refresh-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir_s = dir.to_str().unwrap().to_string();
        let mut s = store();
        let pid = project(&mut s, "Refresh", &[dir_s.as_str()]);
        let agents = dir.join("AGENTS.md");

        // 用户自己的内容
        std::fs::write(&agents, "# 我的项目\n\n自己的说明，不许动。\n").unwrap();
        let first = s
            .route("POST", "/api/v2/projects/adopt", json!({"project_id": pid, "api_url": "http://127.0.0.1:1"}))
            .unwrap();
        let st = |res: &Value, f: &str| -> String {
            res["actions"].as_array().unwrap().iter()
                .find(|a| a["file"] == f).unwrap()["status"].as_str().unwrap().to_string()
        };
        assert_eq!(st(&first, "AGENTS.md"), "appended");

        // 模拟"我们的段落是旧版本"：把标记段换成一段过时文案
        let text = std::fs::read_to_string(&agents).unwrap();
        let start = text.find(ADOPT_MARKER_BEGIN).unwrap();
        let end = text[start..].find(ADOPT_MARKER_END).unwrap() + start + ADOPT_MARKER_END.len();
        // 保留两个标记，只把里面的文案换成旧的——真实的"文档过期"就是这样
        let outdated = format!(
            "{}{}旧的接入说明（缺状态词汇）{}{}",
            &text[..start],
            ADOPT_MARKER_BEGIN,
            ADOPT_MARKER_END,
            &text[end..]
        );
        std::fs::write(&agents, &outdated).unwrap();

        // 再接入：应当"更新"而不是"已存在"，且段外内容一字不改
        let again = s
            .route("POST", "/api/v2/projects/adopt", json!({"project_id": pid, "api_url": "http://127.0.0.1:1"}))
            .unwrap();
        assert_eq!(st(&again, "AGENTS.md"), "updated", "旧段落应被刷新");
        let after = std::fs::read_to_string(&agents).unwrap();
        assert!(after.contains("状态只有五个"), "新段落内容应当写进去：{after}");
        assert!(!after.contains("旧的接入说明"), "旧段落应当被替换");
        assert!(after.starts_with("# 我的项目\n\n自己的说明，不许动。"), "段外内容必须原样保留");
        assert!(after.contains(ADOPT_MARKER_END));

        // 第三次：已经是最新，什么都不写
        let third = s
            .route("POST", "/api/v2/projects/adopt", json!({"project_id": pid, "api_url": "http://127.0.0.1:1"}))
            .unwrap();
        assert_eq!(st(&third, "AGENTS.md"), "exists");

        // 撤销：还原到我们第一次动它之前的样子（而不是"旧段落"那一版）
        s.route("POST", "/api/v2/projects/unadopt", json!({"project_id": pid})).unwrap();
        let restored = std::fs::read_to_string(&agents).unwrap();
        assert!(restored.contains("自己的说明"), "撤销后用户内容还在");
        assert!(!restored.contains("host-hook.ps1"), "撤销后我们的段落应当没了");

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn importing_v1_daily_records_keeps_the_date_and_leaves_memories_alone() {
        let dir = std::env::temp_dir().join(format!("gm-v1imp-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        {
            let v1 = Connection::open(dir.join("work-memory.db")).unwrap();
            v1.execute_batch(
                "CREATE TABLE work_projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,directory TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL);
                 CREATE TABLE work_memories(id TEXT PRIMARY KEY,memory_scope TEXT NOT NULL,project_id TEXT,body TEXT NOT NULL);",
            )
            .unwrap();
            v1.execute(
                "INSERT INTO work_projects VALUES('vp1','远期项目','', '2026-01-01T00:00:00Z')",
                [],
            )
            .unwrap();
            for (id, body) in [
                // 真实 v1 的形状：每日记录嵌在 work_log 里
                ("m1", json!({"title":"t1","content":"c1","work_log":{"date":"2026-03-04","utc_offset":"+08:00","status":"in_progress","outcome":"写完 DDL"}}).to_string()),
                ("m2", json!({"title":"t2","content":"c2","work_log":{"date":"2026-03-05","utc_offset":"+08:00","status":"blocked","outcome":"复现崩溃"}}).to_string()),
                // 没有工作日志的记忆：不迁
                ("m3", json!({"title":"一条记忆","content":"不是每日记录"}).to_string()),
                // v1 自己标了撤回：不迁
                ("m4", json!({"title":"t4","content":"c4","retracted_at":"2026-04-01T00:00:00Z","work_log":{"date":"2026-03-06","utc_offset":"+08:00","status":"completed","outcome":"这条被撤回了"}}).to_string()),
            ] {
                v1.execute(
                    "INSERT INTO work_memories VALUES(?,'project','vp1',?)",
                    params![id, body],
                )
                .unwrap();
            }
        }

        let mut s = TaskStore::open(&dir.join("tasks-v2.db")).unwrap();
        let pid = project(&mut s, "远期项目", &[]);

        let dry = s
            .route("POST", "/api/v2/import/v1-logs", json!({"project_id": pid, "dry_run": true}))
            .unwrap();
        assert_eq!(dry["daily_records"], 2);
        assert_eq!(dry["memories_not_migrated"], 1, "记忆不该被当成每日记录");
        assert_eq!(dry["retracted"], 1, "v1 撤回的不迁");
        assert_eq!(dry["imported"], 2);
        assert_eq!(
            s.route("POST", "/api/v2/tasks/list", json!({})).unwrap()["tasks"].as_array().unwrap().len(),
            0,
            "预览不建任务、不写日志"
        );

        let real = s
            .route("POST", "/api/v2/import/v1-logs", json!({"project_id": pid}))
            .unwrap();
        assert_eq!(real["imported"], 2);

        let entries = s.route("POST", "/api/v2/report", json!({})).unwrap()["entries"].clone();
        let ats: Vec<String> = entries
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["at"].as_str().unwrap_or("").to_string())
            .collect();
        assert!(ats.iter().any(|a| a == "2026-03-04T12:00:00+08:00"), "日期保留、时刻是当天中午：{ats:?}");
        assert!(
            entries
                .as_array()
                .unwrap()
                .iter()
                .all(|e| e["summary"].as_str().unwrap_or("").starts_with("〔v1·仅日期〕")),
            "摘要必须标出精度"
        );
        assert!(
            entries.as_array().unwrap().iter().all(|e| e["actor"] == "v1-migration"),
            "来源必须写清楚"
        );

        let again = s
            .route("POST", "/api/v2/import/v1-logs", json!({"project_id": pid}))
            .unwrap();
        assert_eq!(again["imported"], 0, "重复导入不该产生第二条");

        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn importing_a_missing_folder_is_refused_and_creates_nothing() {
        let mut s = store();
        let missing = std::env::temp_dir().join(format!("gm-nope-{}", uuid::Uuid::new_v4()));
        let err = s
            .route(
                "POST",
                "/api/v2/projects/import",
                json!({"path": missing.to_str().unwrap()}),
            )
            .unwrap_err();
        assert_eq!(err.0, 400);
        assert!(err.1.contains("not a folder"), "{err:?}");
    }
}
