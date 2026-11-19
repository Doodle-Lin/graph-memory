//! Pure helpers for hook-driven work logs.
//!
//! The hook CLI is only an argument parser plus HTTP; everything that decides *what* gets written
//! lives here so it can be unit tested without a service, a host, or a network.

use chrono::{Datelike, Local};
use serde_json::{json, Value};

/// One work-log write produced by a host hook.
pub struct HookRecord<'a> {
    pub host: &'a str,
    pub session: &'a str,
    /// Resolved project id, or [`crate::memory_store::INBOX_PROJECT_ID`] when nothing matched.
    pub project: &'a str,
    pub date: &'a str,
    pub offset: &'a str,
    pub status: &'a str,
    pub outcome: &'a str,
    pub next_steps: &'a [String],
    pub title: Option<&'a str>,
    pub cwd: Option<&'a str>,
    /// True when the folder matched no project, so the record must say so in its own text.
    pub needs_review: bool,
}

/// Local UTC offset as `+HH:MM`/`-HH:MM`, the only shape `work_log.utc_offset` accepts.
pub fn local_offset_string() -> String {
    let now = Local::now();
    let seconds = now.offset().local_minus_utc();
    let sign = if seconds < 0 { '-' } else { '+' };
    let seconds = seconds.abs();
    format!("{sign}{:02}:{:02}", seconds / 3600, (seconds % 3600) / 60)
}

/// Today in the machine's own calendar, strict `YYYY-MM-DD`.
pub fn today_local() -> String {
    let now = Local::now();
    format!("{:04}-{:02}-{:02}", now.year(), now.month(), now.day())
}

/// Stable id for one milestone of one session.
///
/// Retrying the same call must reuse the same id (the service replays the original result), while a
/// different outcome — or another host, session, project or day — has to produce a new record.
pub fn event_id(host: &str, session: &str, project: &str, date: &str, outcome: &str) -> String {
    use sha2::{Digest, Sha256};
    let digest = Sha256::digest(outcome.trim().as_bytes());
    let hex: String = digest.iter().take(4).map(|b| format!("{b:02x}")).collect();
    format!("wl1:{host}:{session}:{project}:{date}:{hex}")
}

/// Reject what the service would reject, but with a message a hook author can act on.
pub fn validate(host: &str, session: &str, outcome: &str, status: &str, date: &str, offset: &str) -> Result<(), String> {
    if host.trim().is_empty() {
        return Err("--host is required (for example claude-code, codex, dsh)".into());
    }
    if session.trim().is_empty() {
        return Err("--session is required; use the host's session id so records stay traceable".into());
    }
    if outcome.trim().is_empty() {
        return Err("--outcome is required; a work log with no outcome is not written".into());
    }
    if !crate::work_log::STATUSES.contains(&status) {
        return Err(format!(
            "--status must be one of {:?}, got {status:?}",
            crate::work_log::STATUSES
        ));
    }
    crate::work_log::WorkLog::validate_date(date)?;
    let bytes = offset.as_bytes();
    let shaped = bytes.len() == 6
        && matches!(bytes[0], b'+' | b'-')
        && bytes[1..3].iter().all(u8::is_ascii_digit)
        && bytes[3] == b':'
        && bytes[4..6].iter().all(u8::is_ascii_digit);
    if !shaped {
        return Err(format!("--offset must be strict +HH:MM, got {offset:?}"));
    }
    Ok(())
}

impl HookRecord<'_> {
    pub fn event_id(&self) -> String {
        event_id(self.host, self.session, self.project, self.date, self.outcome)
    }

    /// Request body for `POST /api/v1/memories`.
    ///
    /// An unresolved folder is stated in the record itself (`项目待确认`), never hidden behind an
    /// innocent-looking project, and the working directory is kept so the attribution can be
    /// corrected later.
    pub fn body(&self) -> Value {
        let mut content = String::new();
        if self.needs_review {
            content.push_str("项目待确认（目录未匹配任何项目）。\n");
        }
        content.push_str(self.outcome.trim());
        if let Some(cwd) = self.cwd.filter(|c| !c.trim().is_empty()) {
            content.push_str(&format!("\n\n工作目录：{}", cwd.trim()));
        }
        let title = self
            .title
            .map(|t| t.trim().to_string())
            .filter(|t| !t.is_empty())
            .unwrap_or_else(|| {
                let line = self
                    .outcome
                    .lines()
                    .find(|l| !l.trim().is_empty())
                    .unwrap_or("工作日志")
                    .trim();
                if line.chars().count() <= 40 {
                    line.to_string()
                } else {
                    line.chars().take(40).collect::<String>() + "…"
                }
            });
        json!({
            "memory_scope": "project",
            "project_id": self.project,
            "event_id": self.event_id(),
            "kind": "work_log",
            "title": title,
            "content": content,
            "source": format!("{}:{}", self.host, self.session),
            "evidence_type": "tool_result",
            "work_log": {
                "date": self.date,
                "utc_offset": self.offset,
                "status": self.status,
                "outcome": self.outcome.trim(),
                "next_steps": self.next_steps,
            }
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record<'a>(outcome: &'a str, next: &'a [String]) -> HookRecord<'a> {
        HookRecord {
            host: "claude-code",
            session: "s-1",
            project: "p-1",
            date: "2026-11-19",
            offset: "+08:00",
            status: "in_progress",
            outcome,
            next_steps: next,
            title: None,
            cwd: Some("E:/work/app"),
            needs_review: false,
        }
    }

    #[test]
    fn event_id_is_stable_per_milestone_and_changes_with_any_input() {
        let base = event_id("claude-code", "s-1", "p-1", "2026-11-19", "修好了构建");
        assert_eq!(base, event_id("claude-code", "s-1", "p-1", "2026-11-19", "  修好了构建  "));
        for other in [
            event_id("codex", "s-1", "p-1", "2026-11-19", "修好了构建"),
            event_id("claude-code", "s-2", "p-1", "2026-11-19", "修好了构建"),
            event_id("claude-code", "s-1", "p-2", "2026-11-19", "修好了构建"),
            event_id("claude-code", "s-1", "p-1", "2026-11-20", "修好了构建"),
            event_id("claude-code", "s-1", "p-1", "2026-11-19", "修好了测试"),
        ] {
            assert_ne!(base, other, "event id collided: {base}");
        }
        assert!(base.starts_with("wl1:claude-code:s-1:p-1:2026-11-19:"));
    }

    #[test]
    fn validation_rejects_what_the_service_would_reject() {
        let ok = validate("claude-code", "s-1", "推进", "in_progress", "2026-11-19", "+08:00");
        assert_eq!(ok, Ok(()));
        assert!(validate("", "s-1", "推进", "in_progress", "2026-11-19", "+08:00").is_err());
        assert!(validate("h", " ", "推进", "in_progress", "2026-11-19", "+08:00").is_err());
        assert!(validate("h", "s", "  ", "in_progress", "2026-11-19", "+08:00").is_err());
        assert!(validate("h", "s", "推进", "done", "2026-11-19", "+08:00").is_err());
        assert!(validate("h", "s", "推进", "in_progress", "2026-02-30", "+08:00").is_err());
        assert!(validate("h", "s", "推进", "in_progress", "2026-11-19", "8:00").is_err());
    }

    #[test]
    fn body_states_doubt_and_keeps_the_folder() {
        let next = vec!["补桌面列表".to_string()];
        let body = record("推进看板", &next).body();
        assert_eq!(body["project_id"], "p-1");
        assert_eq!(body["kind"], "work_log");
        assert_eq!(body["work_log"]["status"], "in_progress");
        assert_eq!(body["work_log"]["next_steps"][0], "补桌面列表");
        assert_eq!(body["content"], "推进看板\n\n工作目录：E:/work/app");
        assert_eq!(body["source"], "claude-code:s-1");
        assert!(!body["content"].as_str().unwrap().contains("项目待确认"));

        let mut unresolved = record("推进看板", &[]);
        unresolved.project = crate::memory_store::INBOX_PROJECT_ID;
        unresolved.needs_review = true;
        unresolved.cwd = None;
        let body = unresolved.body();
        assert_eq!(body["project_id"], "inbox");
        assert!(body["content"].as_str().unwrap().starts_with("项目待确认"));
        assert!(!body["content"].as_str().unwrap().contains("工作目录"));
    }

    #[test]
    fn title_falls_back_to_the_first_outcome_line() {
        let long = "一".repeat(60);
        let mut r = record(&long, &[]);
        let title = r.body()["title"].as_str().unwrap().to_string();
        assert_eq!(title.chars().count(), 41, "long titles must be truncated with an ellipsis");
        assert!(title.ends_with('…'));
        r.title = Some("  自定义标题  ".into());
        assert_eq!(r.body()["title"], "自定义标题");
        r.title = Some("   ".into());
        let blank = "第一行\n第二行";
        let r2 = record(blank, &[]);
        assert_eq!(r2.body()["title"], "第一行");
    }

    #[test]
    fn local_offset_matches_the_required_shape() {
        let offset = local_offset_string();
        validate("h", "s", "推进", "in_progress", &today_local(), &offset).unwrap();
    }
}
