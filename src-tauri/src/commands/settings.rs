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
        let restart_required = notify_python_reload(port, &settings_clone).await;
        if settings_clone["twitch"]["enabled"].as_bool() == Some(true) {
            if let Some(tokens) = token_store.load() {
                if !is_python_twitch_initialized(port).await {
                    log::info!("[Twitch] Enabled in settings with saved tokens; initializing Python backend...");
                    crate::twitch::oauth::sync_tokens_with_python(port, &tokens).await;
                }
            }
        }
        let _ = app_clone.emit("python-reload-done", restart_required);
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

async fn notify_python_reload(port: u16, settings: &Value) -> bool {
    let url = python_url(port, "/config/reload");
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        .build()
        .unwrap_or_default();
    if let Ok(resp) = client.post(&url).json(settings).send().await {
        if let Ok(body) = resp.json::<Value>().await {
            return body
                .get("restart_required")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
        }
    }
    false
}

#[cfg(test)]
mod tests {
    use crate::settings_store::parse_default_yaml;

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
