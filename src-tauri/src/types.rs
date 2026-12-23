use serde::{Deserialize, Serialize};

#[derive(Debug, Serialize, Deserialize)]
pub struct OpResult {
    pub success: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub restart_required: Option<bool>,
}

impl OpResult {
    pub fn ok() -> Self {
        Self { success: true, error: None, restart_required: None }
    }
    pub fn err(msg: impl Into<String>) -> Self {
        Self { success: false, error: Some(msg.into()), restart_required: None }
    }
    pub fn ok_with_restart(restart: bool) -> Self {
        Self { success: true, error: None, restart_required: if restart { Some(true) } else { None } }
    }
}

#[derive(Debug, Serialize, Deserialize)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct TwitchUser {
    pub display_name: String,
    pub login: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct TwitchStatus {
    pub initialized: bool,
    pub user: Option<TwitchUser>,
    pub session_id: Option<String>,
    #[serde(default)]
    pub missing_subscriptions: Vec<String>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn op_result_ok_has_success_true() {
        let r = OpResult::ok();
        assert!(r.success);
        assert!(r.error.is_none());
    }

    #[test]
    fn op_result_err_has_success_false() {
        let r = OpResult::err("oops");
        assert!(!r.success);
        assert_eq!(r.error.as_deref(), Some("oops"));
    }
}
