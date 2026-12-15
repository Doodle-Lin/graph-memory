//! Instance discovery shared by the MCP transport and the hook CLI.
//!
//! Both binaries must talk to the *same* local service, otherwise a hook writes into a different
//! work library than the one the desktop and the agent read. Keeping one implementation here is
//! the only way to keep that guarantee when the discovery rules change.

/// Explicit address (`GM_API_URL`), legacy port file, or the historical default port.
///
/// Legacy behaviour is preserved on purpose: hosts already configured with `GM_API_URL` keep
/// working, and a machine without a managed service still resolves to the old port file.
pub fn api_base() -> String {
    if let Ok(u) = std::env::var("GM_API_URL") {
        if !u.is_empty() {
            return u.trim_end_matches('/').to_string();
        }
    }
    if let Some(home) = std::env::var("USERPROFILE").or_else(|_| std::env::var("HOME")).ok() {
        let port_file = std::path::PathBuf::from(&home).join(".graph-memory/port");
        if let Ok(port) = std::fs::read_to_string(&port_file) {
            let port = port.trim();
            if !port.is_empty() {
                return format!("http://127.0.0.1:{}", port);
            }
        }
    }
    "http://127.0.0.1:9121".to_string()
}

/// The managed library this machine installs by default.
pub fn default_managed_dir() -> Option<std::path::PathBuf> {
    let local = std::env::var("LOCALAPPDATA").ok()?;
    Some(std::path::PathBuf::from(local).join("GraphMemory").join("workspace-v1"))
}

/// Opt-in managed discovery through `GM_SERVICE_DIR`, falling back to the machine's default managed
/// library and then to [`api_base`].
///
/// The default fallback is what makes a bare `gm` work from any terminal: without it the CLI used
/// the historical port and reported "memory service unavailable" while a perfectly healthy managed
/// service was running.
///
/// The instance is trusted only after `/api/service` reports the same `instance_id`,
/// `protocol_version` and `data_dir` as the discovery file, so a stale file cannot redirect a
/// hook into someone else's database.
pub fn managed_api_base() -> Result<String, String> {
    // An explicit address always wins: tests and isolated runs point GM_API_URL at their own service
    // and must never be re-routed into the machine-wide library by the fallback below.
    if let Ok(url) = std::env::var("GM_API_URL") {
        if !url.trim().is_empty() {
            return Ok(url.trim_end_matches('/').to_string());
        }
    }
    let directory = match std::env::var("GM_SERVICE_DIR") {
        Ok(p) if !p.trim().is_empty() => std::path::PathBuf::from(p),
        _ => match default_managed_dir() {
            Some(dir) if dir.join("service.json").is_file() => dir,
            _ => return Ok(api_base()),
        },
    };
    let probe = || -> Option<String> {
        let info: serde_json::Value =
            serde_json::from_slice(&std::fs::read(directory.join("service.json")).ok()?).ok()?;
        let url = info["api_url"].as_str()?;
        let parsed = reqwest::Url::parse(url).ok()?;
        if parsed.scheme() != "http" || parsed.host_str() != Some("127.0.0.1") {
            return None;
        }
        let client = reqwest::blocking::Client::builder()
            .timeout(std::time::Duration::from_millis(700))
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .ok()?;
        let live: serde_json::Value = client.get(format!("{url}/api/service")).send().ok()?.json().ok()?;
        if live["instance_id"] != info["instance_id"] || live["protocol_version"] != 1 {
            return None;
        }
        let live_dir = std::path::PathBuf::from(live["data_dir"].as_str()?).canonicalize().ok()?;
        if live_dir != directory.canonicalize().ok()? {
            return None;
        }
        Some(url.to_string())
    };
    if let Some(url) = probe() {
        return Ok(url);
    }
    // Start the service that ships next to this binary when no explicit one is configured, so a
    // terminal command does not need the user to know about GM_SERVICE_EXE.
    let executable = std::env::var("GM_SERVICE_EXE").ok().or_else(|| {
        let sibling = std::env::current_exe().ok()?.parent()?.join("graph-memory-service.exe");
        sibling.is_file().then(|| sibling.to_string_lossy().to_string())
    })
    .ok_or_else(|| "Service unavailable; start the desktop app once, or set GM_SERVICE_EXE".to_string())?;
    let mut command = std::process::Command::new(executable);
    command
        .arg("--data-dir")
        .arg(&directory)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    // The background service must not inherit the caller's transport pipe handles: a hook (or an
    // MCP host) that keeps a pipe open would otherwise wait forever for the service to exit.
    #[cfg(windows)]
    unsafe {
        #[link(name = "kernel32")]
        extern "system" {
            fn GetStdHandle(kind: u32) -> *mut std::ffi::c_void;
            fn SetHandleInformation(handle: *mut std::ffi::c_void, mask: u32, flags: u32) -> i32;
        }
        for kind in [-10i32, -11, -12] {
            let handle = GetStdHandle(kind as u32);
            if !handle.is_null() && handle as isize != -1 {
                SetHandleInformation(handle, 1, 0);
            }
        }
    }
    let mut child = command
        .spawn()
        .map_err(|e| format!("Cannot start memory service: {e}"))?;
    for _ in 0..100 {
        if let Some(url) = probe() {
            return Ok(url);
        }
        if let Some(status) = child.try_wait().map_err(|e| e.to_string())? {
            return Err(format!("Memory service exited: {status}"));
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    Err("Memory service startup timed out; no memory operation was confirmed".into())
}
