//! Experimental headless runtime with an explicitly selected data directory.
use crate::{
    engine::GraphEngine,
    static_server::{self, EngineHandle, ModelState},
};
use anyhow::{Context, Result};
use std::{
    net::TcpListener,
    path::Path,
    sync::{Arc, Mutex},
    time::Duration,
};

pub fn run(data_dir: &Path, port: u16, web_root: Option<&Path>) -> Result<()> {
    std::fs::create_dir_all(data_dir).context("create service data directory")?;
    let data_dir = data_dir
        .canonicalize()
        .context("resolve service data directory")?;
    // SQLite holds an OS-backed exclusive lock, released on exit or crash.
    let guard = rusqlite::Connection::open(data_dir.join("service-lock.sqlite"))?;
    guard.busy_timeout(Duration::ZERO)?;
    guard
        .execute_batch("BEGIN EXCLUSIVE;")
        .context("another service owns this data directory")?;
    // Never open the legacy desktop database during this experimental stage.
    let engine = GraphEngine::new(
        data_dir
            .join("service-graph.db")
            .to_str()
            .context("data directory is not UTF-8")?,
    )?;
    let listener = TcpListener::bind(("127.0.0.1", port)).context("bind local service port")?;
    let port = listener.local_addr()?.port();
    // 界面要用「可复制的 hook 配置」，所以把仓库里的脚本路径一起报出去。
    // 只从自身 exe 位置推：target/debug/x.exe → 上四级就是仓库根。找不到就报 null，不猜。
    let hook_script = std::env::current_exe()
        .ok()
        .and_then(|p| {
            p.parent()
                .and_then(|d| d.parent())
                .and_then(|d| d.parent())
                .and_then(|d| d.parent())
                .map(|root| root.join("scripts").join("host-hook.ps1"))
        })
        .filter(|p| p.is_file())
        .map(|p| p.display().to_string());
    let info = serde_json::json!({"protocol_version":1,"instance_id":uuid::Uuid::new_v4().to_string(),
        "pid":std::process::id(),"data_dir":data_dir,"api_url":format!("http://127.0.0.1:{port}"),
        "mode":"keyword-only","experimental":true,"hook_script":hook_script});
    let temporary = data_dir.join("service.json.tmp");
    std::fs::write(&temporary, serde_json::to_vec_pretty(&info)?)?;
    std::fs::rename(&temporary, data_dir.join("service.json")).context("publish discovery")?;
    let mut state = ModelState::new();
    state.service_info = Some(Arc::new(info.clone()));
    state.memory_store = Some(Arc::new(Mutex::new(
        crate::memory_store::MemoryStore::open_with_tasks(
            &data_dir.join("work-memory.db"),
            Some(&data_dir.join("tasks-v2.db")),
        )
        .map_err(|e| anyhow::anyhow!("{}", e.1))?,
    )));
    println!("{}", info);
    let handle = EngineHandle {
        engine: Arc::new(Mutex::new(engine)),
    };
    let result = match web_root {
        Some(root) => {
            let root = root
                .canonicalize()
                .with_context(|| format!("resolve web root {}", root.display()))?;
            static_server::serve_api_with_root(listener, root, state, handle)
        }
        None => static_server::serve_api(listener, state, handle),
    };
    drop(guard);
    result.context("service listener stopped")
}
