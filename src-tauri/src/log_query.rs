//! Reading the log files back for the viewer: by day, filtered, newest page first.

use crate::logging::LogRecord;
use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::VecDeque;
use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Write};
use std::path::{Path, PathBuf};

pub const MAX_PAGE: usize = 1000;

#[derive(Debug, Clone, Default, Deserialize)]
pub struct LogFilter {
    /// "review" (what was said and done), "investigate" (plus why, and
    /// integrations) or "all".
    #[serde(default)]
    pub preset: String,
    #[serde(default)]
    pub warnings_only: bool,
    #[serde(default)]
    pub category: Option<String>,
}

impl LogFilter {
    pub fn matches(&self, record: &LogRecord) -> bool {
        let visible = record.data.get("visible").and_then(Value::as_bool) == Some(true);
        // Asking for warnings means all of them: none belong to the review view.
        let preset = match self.preset.as_str() {
            _ if self.warnings_only => true,
            "review" => visible,
            "investigate" => visible || matches!(record.cat.as_str(), "trace" | "integration"),
            _ => true,
        };
        let level = !self.warnings_only
            || matches!(record.level.as_str(), "WARNING" | "ERROR" | "CRITICAL");
        let category = self.category.as_deref().map_or(true, |c| record.cat == c);
        preset && level && category
    }
}

#[derive(Debug, Serialize)]
pub struct LogPage {
    /// Oldest first.
    pub records: Vec<LogRecord>,
    /// Pass as `before` to get the page preceding this one.
    pub next_before: Option<usize>,
}

fn log_file(dir: &Path, date: &str) -> io::Result<PathBuf> {
    // Parsed rather than joined as given: the date comes from the web view.
    let date = NaiveDate::parse_from_str(date, "%Y-%m-%d")
        .map_err(|e| io::Error::new(io::ErrorKind::InvalidInput, e))?;
    Ok(dir.join(format!("{}.jsonl", date.format("%Y-%m-%d"))))
}

/// Days that have a log, newest first.
pub fn dates(dir: &Path) -> Vec<String> {
    let mut dates: Vec<String> = fs::read_dir(dir)
        .into_iter()
        .flatten()
        .flatten()
        .filter_map(|entry| {
            let name = entry.file_name().into_string().ok()?;
            let date = name.strip_suffix(".jsonl")?;
            NaiveDate::parse_from_str(date, "%Y-%m-%d").ok()?;
            Some(date.to_string())
        })
        .collect();
    dates.sort_unstable_by(|a, b| b.cmp(a));
    dates
}

/// Calls `found` with the line number and record of every match. Streams the file;
/// a line that is not a record (cut off by a crash) is skipped.
fn each_match(
    dir: &Path,
    date: &str,
    filter: &LogFilter,
    mut found: impl FnMut(usize, LogRecord) -> io::Result<()>,
) -> io::Result<()> {
    let reader = BufReader::new(File::open(log_file(dir, date)?)?);
    for (index, line) in reader.split(b'\n').enumerate() {
        if let Ok(record) = serde_json::from_slice::<LogRecord>(&line?) {
            if filter.matches(&record) {
                found(index, record)?;
            }
        }
    }
    Ok(())
}

/// The last `limit` matches before line `before` (the end of the file if None).
pub fn read(
    dir: &Path,
    date: &str,
    filter: &LogFilter,
    before: Option<usize>,
    limit: usize,
) -> io::Result<LogPage> {
    let limit = limit.clamp(1, MAX_PAGE);
    let end = before.unwrap_or(usize::MAX);
    let mut page: VecDeque<(usize, LogRecord)> = VecDeque::with_capacity(limit);
    let mut more = false;
    each_match(dir, date, filter, |index, record| {
        if index < end {
            if page.len() == limit {
                page.pop_front();
                more = true;
            }
            page.push_back((index, record));
        }
        Ok(())
    })?;
    let next_before = if more { page.front().map(|p| p.0) } else { None };
    Ok(LogPage { records: page.into_iter().map(|p| p.1).collect(), next_before })
}

/// Writes every match as JSON lines and returns how many there were.
pub fn export(dir: &Path, date: &str, filter: &LogFilter, target: &Path) -> io::Result<usize> {
    if is_log_file(dir, target) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "ログファイル自体には書き出せません",
        ));
    }
    // Written aside and moved into place, so a failure leaves the target as it was.
    let mut part = target.as_os_str().to_owned();
    part.push(".part");
    let part = PathBuf::from(part);
    let written = write_matches(dir, date, filter, &part)
        .and_then(|count| fs::rename(&part, target).map(|()| count));
    if written.is_err() {
        let _ = fs::remove_file(&part);
    }
    written
}

fn is_log_file(dir: &Path, path: &Path) -> bool {
    let in_dir = path
        .parent()
        .and_then(|parent| parent.canonicalize().ok())
        .is_some_and(|parent| dir.canonicalize().is_ok_and(|dir| dir == parent));
    in_dir && path.extension().is_some_and(|e| e.eq_ignore_ascii_case("jsonl"))
        && path
            .file_stem()
            .and_then(|stem| stem.to_str())
            .is_some_and(|stem| NaiveDate::parse_from_str(stem, "%Y-%m-%d").is_ok())
}

fn write_matches(dir: &Path, date: &str, filter: &LogFilter, target: &Path) -> io::Result<usize> {
    let mut out = io::BufWriter::new(File::create(target)?);
    let mut count = 0;
    each_match(dir, date, filter, |_, record| {
        serde_json::to_writer(&mut out, &record)?;
        out.write_all(b"\n")?;
        count += 1;
        Ok(())
    })?;
    out.flush()?;
    Ok(count)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(level: &str, cat: &str, msg: &str, visible: bool) -> String {
        let mut record = LogRecord::new(level, cat, "test", msg);
        if visible {
            record.data.insert("visible".into(), Value::Bool(true));
        }
        serde_json::to_string(&record).unwrap()
    }

    fn sample() -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        let lines = [
            record("INFO", "conversation", "said", true),
            record("INFO", "trace", "ignored", false),
            record("INFO", "integration", "raid", false),
            record("WARNING", "lifecycle", "slow", false),
            "{\"ts\": \"cut off".to_string(),
            record("INFO", "conversation", "reply", true),
        ];
        fs::write(dir.path().join("2026-12-02.jsonl"), lines.join("\n")).unwrap();
        fs::write(dir.path().join("2026-12-01.jsonl"), "").unwrap();
        fs::write(dir.path().join("notes.txt"), "").unwrap();
        dir
    }

    fn messages(dir: &Path, preset: &str) -> Vec<String> {
        let filter = LogFilter { preset: preset.into(), ..Default::default() };
        let page = read(dir, "2026-12-02", &filter, None, 100).unwrap();
        page.records.into_iter().map(|r| r.msg).collect()
    }

    #[test]
    fn lists_days_newest_first() {
        assert_eq!(dates(sample().path()), ["2026-12-02", "2026-12-01"]);
    }

    #[test]
    fn each_preset_shows_more_than_the_one_before() {
        let dir = sample();
        assert_eq!(messages(dir.path(), "review"), ["said", "reply"]);
        assert_eq!(messages(dir.path(), "investigate"), ["said", "ignored", "raid", "reply"]);
        assert_eq!(messages(dir.path(), "all"), ["said", "ignored", "raid", "slow", "reply"]);
    }

    #[test]
    fn filters_by_level_and_category() {
        let dir = sample();
        let warnings = LogFilter { warnings_only: true, ..Default::default() };
        assert_eq!(read(dir.path(), "2026-12-02", &warnings, None, 9).unwrap().records.len(), 1);
        let trace = LogFilter { category: Some("trace".into()), ..Default::default() };
        assert_eq!(read(dir.path(), "2026-12-02", &trace, None, 9).unwrap().records[0].msg, "ignored");
    }

    #[test]
    fn pages_backwards_from_the_newest() {
        let dir = sample();
        let all = LogFilter::default();
        let newest = read(dir.path(), "2026-12-02", &all, None, 2).unwrap();
        assert_eq!(newest.records.iter().map(|r| &r.msg).collect::<Vec<_>>(), ["slow", "reply"]);
        let older = read(dir.path(), "2026-12-02", &all, newest.next_before, 2).unwrap();
        assert_eq!(older.records.iter().map(|r| &r.msg).collect::<Vec<_>>(), ["ignored", "raid"]);
        let oldest = read(dir.path(), "2026-12-02", &all, older.next_before, 2).unwrap();
        assert_eq!(oldest.records.len(), 1);
        assert_eq!(oldest.next_before, None);
    }

    #[test]
    fn exports_only_what_matches() {
        let dir = sample();
        let target = dir.path().join("out.jsonl");
        let filter = LogFilter { preset: "review".into(), ..Default::default() };
        assert_eq!(export(dir.path(), "2026-12-02", &filter, &target).unwrap(), 2);
        assert_eq!(fs::read_to_string(target).unwrap().lines().count(), 2);
    }

    #[test]
    fn warnings_show_in_every_view() {
        let dir = sample();
        let filter = LogFilter { preset: "review".into(), warnings_only: true, ..Default::default() };
        assert_eq!(read(dir.path(), "2026-12-02", &filter, None, 9).unwrap().records[0].msg, "slow");
    }

    #[test]
    fn a_failed_export_leaves_an_earlier_one_alone() {
        let dir = sample();
        let target = dir.path().join("out.jsonl");
        fs::write(&target, "earlier").unwrap();
        assert!(export(dir.path(), "2026-11-30", &LogFilter::default(), &target).is_err());
        assert_eq!(fs::read_to_string(target).unwrap(), "earlier");
    }

    #[test]
    fn a_log_file_cannot_be_exported_over() {
        let dir = sample();
        let source = dir.path().join("2026-12-02.jsonl");
        let before = fs::read(&source).unwrap();
        assert!(export(dir.path(), "2026-12-02", &LogFilter::default(), &source).is_err());
        assert_eq!(fs::read(source).unwrap(), before);
    }

    #[test]
    fn a_date_that_is_a_path_is_refused() {
        let dir = sample();
        assert!(read(dir.path(), "../2026-12-02", &LogFilter::default(), None, 9).is_err());
    }
}
