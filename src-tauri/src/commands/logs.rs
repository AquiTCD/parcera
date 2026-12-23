use crate::log_query::{self, LogFilter, LogPage};
use crate::logging::{sink, LogRecord};
use std::path::PathBuf;
use tauri_plugin_dialog::DialogExt;

fn log_dir() -> Result<PathBuf, String> {
    sink().dir().ok_or_else(|| "ログの保存先がまだ準備できていません".to_string())
}

/// File reads run off the async runtime: a day's log can be large.
async fn blocking<T: Send + 'static>(
    work: impl FnOnce() -> std::io::Result<T> + Send + 'static,
) -> Result<T, String> {
    tokio::task::spawn_blocking(work)
        .await
        .map_err(|e| e.to_string())?
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn get_log_history() -> Result<Vec<LogRecord>, String> {
    Ok(sink().history())
}

#[tauri::command]
pub async fn list_log_dates() -> Result<Vec<String>, String> {
    let dir = log_dir()?;
    blocking(move || Ok(log_query::dates(&dir))).await
}

#[tauri::command]
pub async fn read_logs(
    date: String,
    filter: LogFilter,
    before: Option<usize>,
    limit: usize,
) -> Result<LogPage, String> {
    let dir = log_dir()?;
    blocking(move || log_query::read(&dir, &date, &filter, before, limit)).await
}

/// Saves the matching records where the user chooses. None if they cancelled.
#[tauri::command]
pub async fn export_logs(
    app_handle: tauri::AppHandle,
    date: String,
    filter: LogFilter,
) -> Result<Option<usize>, String> {
    let dir = log_dir()?;
    let dialog = app_handle
        .dialog()
        .file()
        .set_file_name(format!("parcera-log-{date}.jsonl"));
    let Some(target) = tokio::task::spawn_blocking(move || dialog.blocking_save_file())
        .await
        .map_err(|e| e.to_string())?
    else {
        return Ok(None);
    };
    let target = target.into_path().map_err(|e| e.to_string())?;
    blocking(move || log_query::export(&dir, &date, &filter, &target).map(Some)).await
}
