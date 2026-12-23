use crate::logging::{sink, LogRecord};

#[tauri::command]
pub async fn get_log_history() -> Result<Vec<LogRecord>, String> {
    Ok(sink().history())
}
