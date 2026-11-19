//! Hook client: record one work log without MCP and without asking a model to cooperate.
//!
//! Hosts run this from their own hook (for example Claude Code's `Stop`), so it must be fast,
//! bounded and quiet: one attribution request plus one write, 3 second timeout each, exit codes a
//! shell script can branch on, and nothing on stdout unless asked.
//!
//! Exit codes: 0 written (or dry run), 2 bad arguments, 3 service or HTTP failure, 4 the service
//! rejected the event id (same id, different content).

use graph_memory_lib::hook_log::{self, HookRecord};
use graph_memory_lib::service_discovery::managed_api_base;
use serde_json::{json, Value};
use std::time::Duration;

const HELP: &str = "\
graph-memory-cli log --host <host> --session <id> --outcome <text> [options]

Writes one work_log record for a finished task milestone. The project is resolved from --cwd via
the service's attribution endpoint; when no project matches, the record goes to the inbox project
and says 项目待确认 in its own text instead of guessing.

  --host <name>        Required. Where the work happened (claude-code, codex, dsh, ...).
  --session <id>       Required. The host session id, so records stay traceable.
  --outcome <text>     Required. What actually happened.
  --cwd <dir>          Working directory; used for project attribution.
  --project <id>       Skip attribution and write to this project.
  --status <status>    in_progress (default) | completed | blocked | planned.
  --next <text>        Next step; repeatable, order preserved.
  --title <text>       Defaults to the first outcome line.
  --date <YYYY-MM-DD>  Defaults to today, local calendar.
  --offset <+HH:MM>    Defaults to the machine's current offset.
  --dry-run            Print the request body and write nothing.
  --json               Print the service response instead of a summary.
";

struct Options {
    host: String,
    session: String,
    outcome: String,
    cwd: Option<String>,
    project: Option<String>,
    status: String,
    next: Vec<String>,
    title: Option<String>,
    date: String,
    offset: String,
    dry_run: bool,
    json: bool,
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(&args) {
        Ok(code) => std::process::exit(code),
        Err((code, message)) => {
            eprintln!("{message}");
            std::process::exit(code);
        }
    }
}

fn run(args: &[String]) -> Result<i32, (i32, String)> {
    let Some(command) = args.first() else {
        print!("{HELP}");
        return Ok(2);
    };
    match command.as_str() {
        "log" => log_command(&args[1..]),
        "--help" | "-h" | "help" => {
            print!("{HELP}");
            Ok(0)
        }
        other => Err((2, format!("unknown command {other:?}; the only command is `log`"))),
    }
}

fn log_command(args: &[String]) -> Result<i32, (i32, String)> {
    let mut options = Options {
        host: String::new(),
        session: String::new(),
        outcome: String::new(),
        cwd: None,
        project: None,
        status: "in_progress".into(),
        next: Vec::new(),
        title: None,
        date: hook_log::today_local(),
        offset: hook_log::local_offset_string(),
        dry_run: false,
        json: false,
    };
    let mut index = 0;
    while index < args.len() {
        let flag = args[index].as_str();
        let take = |index: usize| -> Result<&String, (i32, String)> {
            args.get(index + 1)
                .ok_or((2, format!("{flag} needs a value")))
        };
        match flag {
            "--host" => { options.host = take(index)?.clone(); index += 2; }
            "--session" => { options.session = take(index)?.clone(); index += 2; }
            "--outcome" => { options.outcome = take(index)?.clone(); index += 2; }
            "--cwd" => { options.cwd = Some(take(index)?.clone()); index += 2; }
            "--project" => { options.project = Some(take(index)?.clone()); index += 2; }
            "--status" => { options.status = take(index)?.clone(); index += 2; }
            "--next" => { options.next.push(take(index)?.clone()); index += 2; }
            "--title" => { options.title = Some(take(index)?.clone()); index += 2; }
            "--date" => { options.date = take(index)?.clone(); index += 2; }
            "--offset" => { options.offset = take(index)?.clone(); index += 2; }
            "--dry-run" => { options.dry_run = true; index += 1; }
            "--json" => { options.json = true; index += 1; }
            "--help" | "-h" => { print!("{HELP}"); return Ok(0); }
            other => return Err((2, format!("unknown option {other:?}; run `graph-memory-cli log --help`"))),
        }
    }
    hook_log::validate(
        &options.host,
        &options.session,
        &options.outcome,
        &options.status,
        &options.date,
        &options.offset,
    )
    .map_err(|e| (2, e))?;

    let base = managed_api_base().map_err(|e| (3, e))?;
    let client = reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(3))
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .map_err(|e| (3, format!("cannot build HTTP client: {e}")))?;

    let (project, needs_review) = match options.project.clone() {
        Some(id) => {
            let needs_review = id == graph_memory_lib::memory_store::INBOX_PROJECT_ID;
            (id, needs_review)
        }
        None => resolve_project(&client, &base, options.cwd.as_deref())?,
    };
    let record = HookRecord {
        host: &options.host,
        session: &options.session,
        project: &project,
        date: &options.date,
        offset: &options.offset,
        status: &options.status,
        outcome: &options.outcome,
        next_steps: &options.next,
        title: options.title.as_deref(),
        cwd: options.cwd.as_deref(),
        needs_review,
    };
    let body = record.body();
    if options.dry_run {
        let text = serde_json::to_string_pretty(&body).unwrap_or_default();
        println!("{text}");
        return Ok(0);
    }

    let response = client
        .post(format!("{base}/api/v1/memories"))
        .json(&body)
        .send()
        .map_err(|e| (3, format!("memory service unavailable: {e}")))?;
    let status = response.status();
    let text = response.text().unwrap_or_default();
    if status == reqwest::StatusCode::CONFLICT {
        return Err((
            4,
            format!(
                "the service rejected this event id ({}): {text}\nReusing an event id with different content is refused; nothing was overwritten.",
                record.event_id()
            ),
        ));
    }
    if !status.is_success() {
        return Err((3, format!("memory service returned {status}: {text}")));
    }
    if options.json {
        println!("{text}");
        return Ok(0);
    }
    let saved: Value = serde_json::from_str(&text).unwrap_or(json!({}));
    let memory_id = saved["memory"]["id"].as_str().unwrap_or("-");
    let note = if needs_review { "（项目待确认，已进收件箱）" } else { "" };
    println!(
        "saved work_log {memory_id} project={project} date={} status={}{note} event={}",
        options.date,
        options.status,
        record.event_id()
    );
    Ok(0)
}

/// cwd -> project through the service's own attribution; unmatched folders go to the inbox.
fn resolve_project(
    client: &reqwest::blocking::Client,
    base: &str,
    cwd: Option<&str>,
) -> Result<(String, bool), (i32, String)> {
    let inbox = || -> Result<(String, bool), (i32, String)> {
        let response = client
            .post(format!("{base}/api/v1/projects/inbox"))
            .json(&json!({}))
            .send()
            .map_err(|e| (3, format!("memory service unavailable: {e}")))?;
        if !response.status().is_success() {
            return Err((3, format!("cannot obtain the inbox project: {}", response.status())));
        }
        let body: Value = response.json().unwrap_or(json!({}));
        let id = body["id"]
            .as_str()
            .unwrap_or(graph_memory_lib::memory_store::INBOX_PROJECT_ID)
            .to_string();
        Ok((id, true))
    };
    let Some(cwd) = cwd.filter(|c| !c.trim().is_empty()) else {
        return inbox();
    };
    let response = client
        .post(format!("{base}/api/v1/attribution"))
        .json(&json!({"cwd": cwd}))
        .send()
        .map_err(|e| (3, format!("memory service unavailable: {e}")))?;
    if !response.status().is_success() {
        return Err((3, format!("attribution failed: {}", response.status())));
    }
    let body: Value = response.json().unwrap_or(json!({}));
    match body["project"]["id"].as_str() {
        Some(id) if !id.is_empty() => Ok((id.to_string(), false)),
        _ => inbox(),
    }
}
