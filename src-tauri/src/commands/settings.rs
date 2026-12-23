use crate::logging;
use crate::python_client::python_url;
use crate::settings_store::parse_default_yaml;
use crate::types::OpResult;
use crate::AppState;
use serde_json::Value;
use std::time::Duration;
use tauri::{Emitter, State};

#[tauri::command]
pub async fn get_settings(state: State<'_, AppState>) -> Result<Value, String> {
    let store = state.settings.lock().map_err(|e| e.to_string())?;
    Ok(store.get_all())
}

#[tauri::command]
pub async fn get_default_settings() -> Result<Value, String> {
    parse_default_yaml()
}

#[tauri::command]
pub async fn reload_settings(state: State<'_, AppState>) -> Result<Value, String> {
    let mut store = state.settings.lock().map_err(|e| e.to_string())?;
    store.load()?;
    Ok(store.get_all())
}

#[tauri::command]
pub async fn save_settings(
    state: State<'_, AppState>,
    app_handle: tauri::AppHandle,
    settings: Value,
) -> Result<OpResult, String> {
    // Registered before anything can echo a newly entered key.
    apply_log_settings(&settings);
    let port = {
        let mut store = state.settings.lock().map_err(|e| e.to_string())?;
        store.set_all(settings.clone());
        store.save()?;
        store.get_port()
    };

    let _ = app_handle.emit("settings-changed", &settings);

    // Disk save is complete. Notify Python in the background so the save
    // response is not blocked by Python startup time or a slow reload.
    let settings_clone = settings.clone();
    let app_clone = app_handle.clone();
    let token_store = state.twitch_tokens.clone();
    tauri::async_runtime::spawn(async move {
        let reload_error = notify_python_reload(port, &settings_clone).await;
        if settings_clone["twitch"]["enabled"].as_bool() == Some(true) {
            if let Some(tokens) = token_store.load() {
                if !is_python_twitch_initialized(port).await {
                    log::info!("[Twitch] Enabled in settings with saved tokens; initializing Python backend...");
                    crate::twitch::oauth::sync_tokens_with_python(port, &tokens).await;
                }
            }
        }
        // Empty when everything was applied (or a newer save took over).
        let _ = app_clone.emit("python-reload-done", reload_error);
    });

    Ok(OpResult::ok())
}

#[tauri::command]
pub async fn update_setting(
    state: State<'_, AppState>,
    app_handle: tauri::AppHandle,
    key: String,
    value: Value,
) -> Result<OpResult, String> {
    let (all_settings, port) = {
        let mut store = state.settings.lock().map_err(|e| e.to_string())?;
        store.set(&key, value);
        store.save()?;
        (store.get_all(), store.get_port())
    };

    apply_log_settings(&all_settings);
    let _ = app_handle.emit("settings-changed", &all_settings);

    let settings_for_bg = all_settings.clone();
    tauri::async_runtime::spawn(async move {
        notify_python_reload(port, &settings_for_bg).await;
    });

    Ok(OpResult::ok())
}

fn apply_log_settings(settings: &Value) {
    logging::sink().register_secrets(settings);
    logging::sink().set_retention_days(logging::retention_days(settings));
}

async fn is_python_twitch_initialized(port: u16) -> bool {
    let url = python_url(port, "/twitch/status");
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(3))
        .build()
        .unwrap_or_default();
    if let Ok(resp) = client.get(&url).send().await {
        if let Ok(body) = resp.json::<Value>().await {
            return body
                .get("initialized")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
        }
    }
    false
}

/// Opens the settings window at startup when speech models still need downloading.
pub async fn open_settings_if_setup_needed(app_handle: tauri::AppHandle, port: u16) {
    let url = python_url(port, "/speech/setup");
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        .build()
        .unwrap_or_default();
    // The sidecar takes a while to answer, longer on a first launch.
    for _ in 0..120 {
        if let Ok(response) = client.get(&url).send().await {
            if let Ok(body) = response.json::<Value>().await {
                // Anything else (such as a 404 from an old server still on the port) is retried.
                if let Some(needed) = setup_needed(&body) {
                    if needed {
                        let _ = crate::commands::preferences::open_preference_window(app_handle).await;
                    }
                    return;
                }
            }
        }
        tokio::time::sleep(Duration::from_secs(1)).await;
    }
    log::warn!("Gave up checking the speech setup: the server did not answer.");
}

fn setup_needed(body: &Value) -> Option<bool> {
    body.get("needed").and_then(Value::as_bool)
}

/// Asks the server to apply saved settings and returns what it could not apply.
async fn notify_python_reload(port: u16, settings: &Value) -> String {
    let url = python_url(port, "/config/reload");
    // Starting a new engine can take minutes. Callers run this in the background.
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(600))
        .build()
        .unwrap_or_default();
    if let Ok(resp) = client.post(&url).json(settings).send().await {
        if let Ok(body) = resp.json::<Value>().await {
            return reload_error(&body);
        }
    }
    // The server is not up yet; it reads the saved file when it starts.
    String::new()
}

fn reload_error(body: &Value) -> String {
    if body.get("status").and_then(Value::as_str) != Some("error") {
        return String::new();
    }
    body.get("message")
        .and_then(Value::as_str)
        .unwrap_or("unknown error")
        .to_string()
}

#[tauri::command]
pub fn restart_app(app_handle: tauri::AppHandle) {
    app_handle.request_restart();
}

#[cfg(test)]
mod tests {
    use crate::settings_store::parse_default_yaml;

    #[test]
    fn only_a_failed_reload_reports_a_message() {
        use super::reload_error;
        assert_eq!(reload_error(&serde_json::json!({"status": "ok"})), "");
        assert_eq!(reload_error(&serde_json::json!({"status": "superseded"})), "");
        assert_eq!(
            reload_error(&serde_json::json!({"status": "error", "message": "TTS: busy"})),
            "TTS: busy"
        );
    }

    #[test]
    fn the_settings_window_opens_only_when_setup_is_needed() {
        use super::setup_needed;
        assert_eq!(setup_needed(&serde_json::json!({"needed": true})), Some(true));
        assert_eq!(setup_needed(&serde_json::json!({"needed": false})), Some(false));
        assert_eq!(setup_needed(&serde_json::json!({"detail": "Not Found"})), None);
    }

    #[test]
    fn default_settings_is_valid_json_object() {
        let v = parse_default_yaml().unwrap();
        assert!(v.is_object());
    }

    #[test]
    fn default_settings_has_required_top_level_keys() {
        let v = parse_default_yaml().unwrap();
        for key in &["log_retention_days", "llm","stt", "tts", "app", "avatars"] {
            assert!(v.get(*key).is_some(), "missing key: {key}");
        }
    }
}
