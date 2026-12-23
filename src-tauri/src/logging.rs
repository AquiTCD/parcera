//! The single writer of the app log: one JSON object per line, one file per day.
//!
//! Python prints records to stdout and Rust's own `log::` calls arrive through
//! `log::Log`; both pass the redactor before they reach the file, the in-memory
//! history, the UI or the dev terminal.

use chrono::{Local, NaiveDate, SecondsFormat};
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::cell::Cell;
use std::collections::VecDeque;
use std::fs::{self, File, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};

pub const MAX_LOG_HISTORY: usize = 1000;
pub const DEFAULT_RETENTION_DAYS: u64 = 30;
pub const MAX_TOTAL_BYTES: u64 = 500 * 1024 * 1024;
/// Shorter values would blank out ordinary words.
const MIN_SECRET_LEN: usize = 8;
const MASK: &str = "***";

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LogRecord {
    pub ts: String,
    pub level: String,
    pub cat: String,
    pub src: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub uid: Option<String>,
    pub msg: String,
    #[serde(default, skip_serializing_if = "Map::is_empty")]
    pub data: Map<String, Value>,
}

impl LogRecord {
    pub fn new(level: &str, cat: &str, src: &str, msg: impl Into<String>) -> Self {
        Self {
            ts: Local::now().to_rfc3339_opts(SecondsFormat::Millis, false),
            level: level.into(),
            cat: cat.into(),
            src: src.into(),
            uid: None,
            msg: msg.into(),
            data: Map::new(),
        }
    }

    /// A line from the sidecar. Anything that is not a record (a traceback printed
    /// before logging is set up, a native library warning) is kept as `external`.
    pub fn from_sidecar_line(line: &str, is_stderr: bool) -> Option<Self> {
        let line = line.trim_end();
        if line.trim().is_empty() {
            return None;
        }
        if line.starts_with('{') {
            if let Ok(record) = serde_json::from_str::<LogRecord>(line) {
                return Some(record);
            }
        }
        let level = if is_stderr { "WARNING" } else { "INFO" };
        Some(Self::new(level, "external", "python", strip_ansi(line)))
    }
}

fn strip_ansi(text: &str) -> String {
    static ANSI: OnceLock<Regex> = OnceLock::new();
    ANSI.get_or_init(|| Regex::new(r"\x1b\[[0-9;]*[A-Za-z]").unwrap())
        .replace_all(text, "")
        .into_owned()
}

fn patterns() -> &'static [Regex] {
    static PATTERNS: OnceLock<Vec<Regex>> = OnceLock::new();
    PATTERNS.get_or_init(|| {
        [
            r#"(?i)(\b(?:key|api_key|apikey|access_token|refresh_token|client_secret)=)[^&\s"']+"#,
            r#"(?i)((?:api_key|client_secret|access_token|refresh_token)["']?\s*:\s*["'])[^"']+"#,
            r#"(?i)(oauth:)[a-z0-9]+"#,
            r#"(?i)(authorization["']?\s*[:=]\s*["']?(?:(?:bearer|oauth|basic|token)\s+)?)[^\s"',}]+"#,
            r#"(?i)(\bbearer\s+)[a-z0-9._~+/\-]{8,}=*"#,
        ]
        .iter()
        .map(|p| Regex::new(p).expect("redaction pattern"))
        .collect()
    })
}

fn is_secret_key(key: &str) -> bool {
    matches!(key, "api_key" | "client_secret" | "access_token" | "refresh_token")
}

#[derive(Default)]
pub struct Redactor {
    values: Vec<String>,
}

impl Redactor {
    pub fn add(&mut self, value: &str) {
        if value.len() >= MIN_SECRET_LEN && !self.values.iter().any(|v| v == value) {
            self.values.push(value.to_string());
            // Longest first: replacing a prefix of a longer secret would expose the rest.
            self.values.sort_by_key(|v| std::cmp::Reverse(v.len()));
        }
    }

    /// Register every secret-named string anywhere in a settings tree.
    pub fn add_from(&mut self, settings: &Value) {
        match settings {
            Value::Object(map) => {
                for (key, value) in map {
                    match value.as_str() {
                        Some(s) if is_secret_key(key) => self.add(s),
                        _ => self.add_from(value),
                    }
                }
            }
            Value::Array(items) => items.iter().for_each(|v| self.add_from(v)),
            _ => {}
        }
    }

    pub fn text(&self, text: &str) -> String {
        let mut out = text.to_string();
        for value in &self.values {
            if out.contains(value.as_str()) {
                out = out.replace(value.as_str(), MASK);
            }
        }
        for pattern in patterns() {
            if pattern.is_match(&out) {
                out = pattern.replace_all(&out, format!("${{1}}{MASK}").as_str()).into_owned();
            }
        }
        out
    }

    fn value(&self, value: &mut Value) {
        match value {
            Value::String(s) => *s = self.text(s),
            Value::Array(items) => items.iter_mut().for_each(|v| self.value(v)),
            Value::Object(map) => self.map(map),
            _ => {}
        }
    }

    fn map(&self, map: &mut Map<String, Value>) {
        for (key, value) in map.iter_mut() {
            if is_secret_key(key) && value.as_str().is_some_and(|s| !s.is_empty()) {
                *value = Value::String(MASK.into());
            } else {
                self.value(value);
            }
        }
    }

    pub fn record(&self, record: &mut LogRecord) {
        record.msg = self.text(&record.msg);
        self.map(&mut record.data);
    }
}

fn file_name(date: NaiveDate) -> String {
    format!("{}.jsonl", date.format("%Y-%m-%d"))
}

/// The day a file name stands for, only for names exactly as `file_name` writes them.
fn file_date(name: &str) -> Option<NaiveDate> {
    let stem = name.strip_suffix(".jsonl")?;
    let date = NaiveDate::parse_from_str(stem, "%Y-%m-%d").ok()?;
    (file_name(date) == name).then_some(date)
}

/// Delete expired days, then the oldest days until the total fits.
/// `retention_days` 0 keeps every age. Today's file is never deleted.
pub fn cleanup(dir: &Path, today: NaiveDate, retention_days: u64, max_total_bytes: u64) {
    let Ok(entries) = fs::read_dir(dir) else { return };
    let mut files: Vec<(NaiveDate, PathBuf, u64)> = entries
        .filter_map(|e| e.ok())
        .filter_map(|e| {
            let date = file_date(e.file_name().to_str()?)?;
            let size = e.metadata().ok()?.len();
            Some((date, e.path(), size))
        })
        .collect();
    files.sort_by_key(|f| f.0);

    let mut total: u64 = files.iter().map(|f| f.2).sum();
    for (date, path, size) in files {
        if date >= today {
            continue;
        }
        let expired = retention_days > 0 && (today - date).num_days() >= retention_days as i64;
        if (expired || total > max_total_bytes) && fs::remove_file(&path).is_ok() {
            total -= size;
        }
    }
}

type Listener = Arc<dyn Fn(&LogRecord) + Send + Sync>;

#[derive(Default)]
struct SinkState {
    redactor: Redactor,
    history: VecDeque<LogRecord>,
    dir: Option<PathBuf>,
    file: Option<(NaiveDate, File)>,
    retention_days: u64,
    listener: Option<Listener>,
}

impl SinkState {
    fn append(&mut self, record: &LogRecord) {
        let Some(dir) = self.dir.clone() else { return };
        let today = Local::now().date_naive();
        if self.file.as_ref().map(|f| f.0) != Some(today) {
            cleanup(&dir, today, self.retention_days, MAX_TOTAL_BYTES);
            self.file = OpenOptions::new()
                .create(true)
                .append(true)
                .open(dir.join(file_name(today)))
                .ok()
                .map(|f| (today, f));
        }
        if let (Some((_, file)), Ok(mut line)) = (self.file.as_mut(), serde_json::to_string(record)) {
            line.push('\n');
            // A full disk must not take the app down.
            let _ = file.write_all(line.as_bytes());
        }
    }
}

#[derive(Default)]
pub struct LogSink {
    state: Mutex<SinkState>,
}

impl LogSink {
    pub fn new() -> Self {
        Self::default()
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, SinkState> {
        self.state.lock().unwrap_or_else(|p| p.into_inner())
    }

    /// Start writing files. Records received before this are written first.
    pub fn attach(&self, dir: PathBuf, retention_days: u64) {
        let mut state = self.lock();
        if fs::create_dir_all(&dir).is_err() {
            return;
        }
        state.retention_days = retention_days;
        state.dir = Some(dir);
        state.file = None;
        let mut earlier = std::mem::take(&mut state.history);
        for record in earlier.iter_mut() {
            state.redactor.record(record);
            state.append(record);
        }
        state.history = earlier;
    }

    pub fn set_retention_days(&self, days: u64) {
        let mut state = self.lock();
        if state.retention_days != days {
            state.retention_days = days;
            if let Some(dir) = state.dir.as_ref() {
                cleanup(dir, Local::now().date_naive(), days, MAX_TOTAL_BYTES);
            }
        }
    }

    /// Called with every redacted record, outside the sink's lock.
    pub fn set_listener(&self, listener: impl Fn(&LogRecord) + Send + Sync + 'static) {
        self.lock().listener = Some(Arc::new(listener));
    }

    pub fn register_secrets(&self, settings: &Value) {
        self.lock().redactor.add_from(settings);
    }

    pub fn register_secret(&self, value: &str) {
        self.lock().redactor.add(value);
    }

    /// Redact, keep and publish a record. Returns it as stored.
    pub fn write(&self, mut record: LogRecord) -> LogRecord {
        let listener = {
            let mut state = self.lock();
            state.redactor.record(&mut record);
            if state.history.len() >= MAX_LOG_HISTORY {
                state.history.pop_front();
            }
            state.history.push_back(record.clone());
            state.append(&record);
            state.listener.clone()
        };
        #[cfg(debug_assertions)]
        eprintln!("{} {:<7} [{}] {}: {}", record.ts, record.level, record.cat, record.src, record.msg);
        if let Some(listener) = listener {
            thread_local!(static PUBLISHING: Cell<bool> = const { Cell::new(false) });
            // Publishing may log, which must not publish again.
            if !PUBLISHING.replace(true) {
                listener(&record);
                PUBLISHING.set(false);
            }
        }
        record
    }

    /// Where the files are, once attached.
    pub fn dir(&self) -> Option<PathBuf> {
        self.lock().dir.clone()
    }

    pub fn history(&self) -> Vec<LogRecord> {
        self.lock().history.iter().cloned().collect()
    }
}

/// The app-wide sink.
pub fn sink() -> &'static LogSink {
    static SINK: OnceLock<LogSink> = OnceLock::new();
    SINK.get_or_init(LogSink::new)
}

pub fn retention_days(settings: &Value) -> u64 {
    settings["log_retention_days"].as_u64().unwrap_or(DEFAULT_RETENTION_DAYS)
}

struct RustLogger;

impl log::Log for RustLogger {
    fn enabled(&self, metadata: &log::Metadata) -> bool {
        // Everything of ours; libraries only from info up.
        metadata.target().starts_with("parcera") || metadata.level() <= log::Level::Info
    }

    fn log(&self, entry: &log::Record) {
        if self.enabled(entry.metadata()) {
            let level = match entry.level() {
                log::Level::Error => "ERROR",
                log::Level::Warn => "WARNING",
                log::Level::Info => "INFO",
                log::Level::Debug | log::Level::Trace => "DEBUG",
            };
            sink().write(LogRecord::new(level, "lifecycle", entry.target(), entry.args().to_string()));
        }
    }

    fn flush(&self) {}
}

/// Route `log::` calls into the sink. Call before the first log line.
pub fn install() {
    if log::set_logger(&RustLogger).is_ok() {
        log::set_max_level(log::LevelFilter::Debug);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use tempfile::tempdir;

    fn day(s: &str) -> NaiveDate {
        s.parse().unwrap()
    }

    fn names(dir: &Path) -> Vec<String> {
        let mut names: Vec<String> = fs::read_dir(dir)
            .unwrap()
            .map(|e| e.unwrap().file_name().into_string().unwrap())
            .collect();
        names.sort();
        names
    }

    #[test]
    fn redacts_registered_values_and_known_patterns() {
        let mut redactor = Redactor::default();
        redactor.add_from(&json!({"llm": {"providers": {"gemini": {"api_key": "AIzaDummySecret123"}}}}));
        for line in [
            "failed with AIzaDummySecret123",
            "GET https://x/y?key=abcdef123456&a=1",
            "url access_token=zzz999zzz999",
            "PASS oauth:abc123def456",
            "Authorization: Bearer tok.en-value_123",
            r#"{'refresh_token': 'r3fr3sh-value'}"#,
        ] {
            let out = redactor.text(line);
            assert!(out.contains(MASK), "not masked: {out}");
            for secret in ["AIzaDummy", "abcdef123456", "zzz999", "abc123def", "tok.en-value", "r3fr3sh"] {
                assert!(!out.contains(secret), "leaked {secret}: {out}");
            }
        }
    }

    #[test]
    fn empty_and_short_values_are_not_registered() {
        let mut redactor = Redactor::default();
        redactor.add_from(&json!({"a": {"api_key": ""}, "b": {"api_key": "a"}}));
        assert_eq!(redactor.text("a normal line"), "a normal line");
    }

    #[test]
    fn a_secret_that_prefixes_another_does_not_expose_the_rest() {
        let mut redactor = Redactor::default();
        redactor.add("abcdefgh12");
        redactor.add("abcdefgh12-the-rest");
        assert_eq!(redactor.text("is abcdefgh12-the-rest"), "is ***");
    }

    #[test]
    fn redacts_data_fields() {
        let redactor = Redactor::default();
        let mut record = LogRecord::new("INFO", "config", "t", "saved");
        record.data = json!({"api_key": "short", "nested": ["key=abcdefgh"], "n": 1})
            .as_object()
            .unwrap()
            .clone();
        redactor.record(&mut record);
        assert_eq!(Value::Object(record.data), json!({"api_key": "***", "nested": ["key=***"], "n": 1}));
    }

    #[test]
    fn sidecar_record_lines_are_kept_as_they_are() {
        let line = r#"{"ts":"2026-01-01T00:00:00.000+09:00","level":"DEBUG","cat":"trace","src":"core.x","uid":"u1","msg":"hi","data":{"visible":true}}"#;
        let record = LogRecord::from_sidecar_line(line, false).unwrap();
        assert_eq!(record.cat, "trace");
        assert_eq!(record.uid.as_deref(), Some("u1"));
        assert_eq!(record.data["visible"], json!(true));
    }

    #[test]
    fn other_sidecar_lines_are_wrapped_as_external() {
        for line in ["Traceback (most recent call last):", "{not json", r#"{"other":1}"#] {
            let record = LogRecord::from_sidecar_line(line, true).unwrap();
            assert_eq!(record.cat, "external");
            assert_eq!(record.level, "WARNING");
            assert_eq!(record.msg, line);
        }
        assert_eq!(LogRecord::from_sidecar_line("\x1b[1;36mhi\x1b[0m\n", false).unwrap().msg, "hi");
        assert!(LogRecord::from_sidecar_line("  \n", false).is_none());
    }

    #[test]
    fn writes_one_redacted_json_line_per_record_including_earlier_ones() {
        let dir = tempdir().unwrap();
        let sink = LogSink::new();
        sink.write(LogRecord::new("INFO", "lifecycle", "t", "before attach secret-value-123"));
        sink.register_secret("secret-value-123");
        sink.attach(dir.path().to_path_buf(), 30);
        assert!(!sink.history()[0].msg.contains("secret-value-123"));
        sink.write(LogRecord::new("INFO", "lifecycle", "t", "after\nattach secret-value-123"));

        let path = dir.path().join(file_name(Local::now().date_naive()));
        let text = fs::read_to_string(path).unwrap();
        let records: Vec<LogRecord> = text.lines().map(|l| serde_json::from_str(l).unwrap()).collect();
        assert_eq!(records.len(), 2);
        assert!(!text.contains("secret-value-123"));
    }

    #[test]
    fn listener_receives_redacted_records_and_may_log() {
        let sink = Arc::new(LogSink::new());
        sink.register_secret("secret-value-123");
        let seen = Arc::new(Mutex::new(Vec::new()));
        let (inner_sink, inner_seen) = (Arc::downgrade(&sink), seen.clone());
        sink.set_listener(move |r| {
            inner_seen.lock().unwrap().push(r.msg.clone());
            if let Some(sink) = inner_sink.upgrade() {
                sink.write(LogRecord::new("INFO", "lifecycle", "t", "from listener"));
            }
        });
        sink.write(LogRecord::new("INFO", "lifecycle", "t", "secret-value-123"));
        assert_eq!(*seen.lock().unwrap(), vec![MASK.to_string()]);
        assert_eq!(sink.history().len(), 2);
    }

    #[test]
    fn history_is_capped() {
        let sink = LogSink::new();
        for i in 0..MAX_LOG_HISTORY + 10 {
            sink.write(LogRecord::new("INFO", "lifecycle", "t", format!("{i}")));
        }
        assert_eq!(sink.history().len(), MAX_LOG_HISTORY);
    }

    #[test]
    fn cleanup_removes_only_expired_log_files() {
        let dir = tempdir().unwrap();
        for name in ["2026-01-01.jsonl", "2026-03-02.jsonl", "2026-03-31.jsonl", "notes.jsonl", "2026-1-1.jsonl"] {
            fs::write(dir.path().join(name), "x").unwrap();
        }
        cleanup(dir.path(), day("2026-03-31"), 30, MAX_TOTAL_BYTES);
        assert_eq!(names(dir.path()), ["2026-03-02.jsonl", "2026-03-31.jsonl", "2026-1-1.jsonl", "notes.jsonl"]);
    }

    #[test]
    fn retention_zero_keeps_old_files() {
        let dir = tempdir().unwrap();
        fs::write(dir.path().join("2020-01-01.jsonl"), "x").unwrap();
        cleanup(dir.path(), day("2026-03-31"), 0, MAX_TOTAL_BYTES);
        assert_eq!(names(dir.path()), ["2020-01-01.jsonl"]);
    }

    #[test]
    fn size_limit_removes_oldest_first_but_never_today() {
        let dir = tempdir().unwrap();
        for name in ["2026-03-29.jsonl", "2026-03-30.jsonl", "2026-03-31.jsonl"] {
            fs::write(dir.path().join(name), "0123456789").unwrap();
        }
        cleanup(dir.path(), day("2026-03-31"), 0, 20);
        assert_eq!(names(dir.path()), ["2026-03-30.jsonl", "2026-03-31.jsonl"]);
        cleanup(dir.path(), day("2026-03-31"), 0, 1);
        assert_eq!(names(dir.path()), ["2026-03-31.jsonl"]);
    }

    #[test]
    fn retention_defaults_to_30_days() {
        assert_eq!(retention_days(&json!({})), 30);
        assert_eq!(retention_days(&json!({"log_retention_days": 0})), 0);
    }
}
