use crate::types::{LogEntry, LogManager};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter};
#[cfg(not(debug_assertions))]
use tauri::Manager;
use tauri_plugin_shell::ShellExt;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};

const MAX_RESTARTS: u32 = 5;
/// A process that ran this long is not part of a crash loop.
const STABLE_UPTIME: Duration = Duration::from_secs(60);
/// Must exceed Python's own worst case (graceful wait plus engine stop).
pub const SHUTDOWN_TIMEOUT: Duration = Duration::from_secs(10);

/// Set once the app is exiting, so the dying process is not restarted.
static SHUTTING_DOWN: AtomicBool = AtomicBool::new(false);

/// Resolved paths for the Python sidecar process.
#[derive(Clone)]
pub struct SidecarPaths {
    pub python: String,
    pub script: String,
    /// Set to PYTHONPATH in production (None in dev where .venv handles deps).
    pub pythonpath: Option<String>,
}

pub struct SidecarManager {
    log_manager: Arc<LogManager>,
    config_path: String,
    port: u16,
    paths: SidecarPaths,
    restart_count: Arc<Mutex<u32>>,
    /// Holds the live Python child so it can be killed on app exit.
    pub child_store: Arc<Mutex<Option<CommandChild>>>,
}

impl SidecarManager {
    pub fn new(
        log_manager: Arc<LogManager>,
        config_path: String,
        port: u16,
        paths: SidecarPaths,
        child_store: Arc<Mutex<Option<CommandChild>>>,
    ) -> Self {
        Self {
            log_manager,
            config_path,
            port,
            paths,
            restart_count: Arc::new(Mutex::new(0)),
            child_store,
        }
    }

    pub async fn start(&self, app: AppHandle) {
        self.evict_port_occupant().await;
        self.spawn_python(app).await;
    }

    /// Kill any process currently bound to our port.
    /// macOS/Linux: lsof. Windows: netstat + taskkill.
    /// Ignores errors — if nothing is there, that's fine.
    #[cfg(not(target_os = "windows"))]
    async fn evict_port_occupant(&self) {
        let port = self.port;
        let result = tokio::task::spawn_blocking(move || {
            std::process::Command::new("sh")
                // Listeners only: connected clients such as OBS must survive.
                .args(["-c", &format!("lsof -ti tcp:{port} -sTCP:LISTEN | xargs kill -9 2>/dev/null; exit 0")])
                .status()
        }).await;
        if result.is_ok() {
            tokio::time::sleep(tokio::time::Duration::from_millis(600)).await;
        }
    }

    #[cfg(target_os = "windows")]
    async fn evict_port_occupant(&self) {
        let port = self.port;
        let result = tokio::task::spawn_blocking(move || -> std::io::Result<()> {
            let output = std::process::Command::new("netstat")
                .args(["-ano"])
                .output()?;
            let stdout = String::from_utf8_lossy(&output.stdout);
            for line in stdout.lines() {
                let parts: Vec<&str> = line.split_whitespace().collect();
                // netstat -ano columns: Proto, Local, Foreign, State, PID
                if parts.len() >= 5
                    && parts[1].ends_with(&format!(":{port}"))
                    && parts[3] == "LISTENING"
                {
                    if let Some(pid) = parts.last() {
                        let _ = std::process::Command::new("taskkill")
                            .args(["/F", "/PID", pid])
                            .status();
                    }
                    break;
                }
            }
            Ok(())
        }).await;
        if result.is_ok() {
            tokio::time::sleep(tokio::time::Duration::from_millis(600)).await;
        }
    }

    async fn spawn_python(&self, app: AppHandle) {
        let python_path = self.paths.python.clone();
        let script_path = self.paths.script.clone();
        let pythonpath = self.paths.pythonpath.clone();
        let config_path = self.config_path.clone();
        let log_manager = self.log_manager.clone();
        let restart_count = self.restart_count.clone();
        let child_store = self.child_store.clone();
        let port = self.port;
        let paths = self.paths.clone();
        let app_clone = app.clone();

        log::info!("[Sidecar] Starting Python: {python_path} {script_path}");
        log::info!("[Sidecar] Config: {config_path}");

        let mut cmd = app
            .shell()
            .command(&python_path)
            .args([&script_path])
            .env("PARCERA_CONFIG_PATH", &config_path)
            .env("PYTHONUNBUFFERED", "1")
            // Lets Python exit by itself if the app dies without running its exit handler.
            .env("PARCERA_PARENT_PID", std::process::id().to_string());

        if let Some(ref pp) = pythonpath {
            cmd = cmd.env("PYTHONPATH", pp);
        }

        let result = cmd.spawn();

        match result {
            Ok((mut rx, child)) => {
                // Store the child handle so the app can kill it on exit.
                *child_store.lock().unwrap() = Some(child);
                let started = Instant::now();

                // Emit to frontend after 2s for Twitch sync
                let sync_app = app_clone.clone();
                tokio::spawn(async move {
                    tokio::time::sleep(tokio::time::Duration::from_secs(2)).await;
                    let _ = sync_app.emit("sidecar-ready", ());
                });

                // Stream stdout/stderr to LogManager, frontend, and terminal
                while let Some(event) = rx.recv().await {
                    match event {
                        CommandEvent::Stdout(line) => {
                            let text = String::from_utf8_lossy(&line).to_string();
                            #[cfg(debug_assertions)]
                            eprintln!("[Python] {}", text.trim_end());
                            let entry = LogEntry::new("stdout", &text);
                            log_manager.add("stdout", &text);
                            let _ = app_clone.emit("sidecar-log", &entry);
                        }
                        CommandEvent::Stderr(line) => {
                            let text = String::from_utf8_lossy(&line).to_string();
                            let is_info = text.contains("INFO:")
                                || text.contains("[USER]:")
                                || text.contains("[AI]:")
                                || text.contains("Application startup complete")
                                || text.contains("Uvicorn running");
                            let source = if is_info { "stdout" } else { "stderr" };
                            #[cfg(debug_assertions)]
                            eprintln!("[Python] {}", text.trim_end());
                            let entry = LogEntry::new(source, &text);
                            log_manager.add(source, &text);
                            let _ = app_clone.emit("sidecar-log", &entry);
                        }
                        CommandEvent::Error(e) => {
                            log::error!("[Sidecar] Process error: {e}");
                        }
                        CommandEvent::Terminated(status) => {
                            log::warn!(
                                "[Sidecar] Python exited with code {:?}",
                                status.code
                            );
                            break;
                        }
                        _ => {}
                    }
                }

                // Forget the reaped child: its PID may be reused by an unrelated process,
                // which the exit handler would then signal.
                child_store.lock().unwrap().take();

                if SHUTTING_DOWN.load(Ordering::SeqCst) {
                    return;
                }

                // Process exited — attempt restart with backoff
                let count = {
                    let mut c = restart_count.lock().unwrap();
                    *c = next_restart_count(*c, started.elapsed());
                    *c
                };

                if count <= MAX_RESTARTS {
                    let delay_ms = restart_delay_ms(count);
                    log::warn!(
                        "[Sidecar] Restarting ({count}/{MAX_RESTARTS}) in {delay_ms}ms…"
                    );
                    tokio::time::sleep(tokio::time::Duration::from_millis(delay_ms)).await;
                    if SHUTTING_DOWN.load(Ordering::SeqCst) {
                        return;
                    }

                    let mgr = SidecarManager {
                        log_manager: log_manager.clone(),
                        config_path: config_path.clone(),
                        port,
                        paths,
                        restart_count: restart_count.clone(),
                        child_store: child_store.clone(),
                    };
                    Box::pin(mgr.spawn_python(app_clone)).await;
                } else {
                    log::error!("[Sidecar] Max restarts reached. Python engine stopped.");
                }
            }
            Err(e) => {
                log::error!("[Sidecar] Failed to spawn Python: {e}");
            }
        }
    }
}

// ── Path resolution helpers ────────────────────────────────────────────────

/// Path to the Python binary inside a bundled resource directory.
/// macOS/Linux standalone: python-runtime/bin/python
/// Windows standalone: python-runtime/python.exe (no bin/ subdirectory)
#[cfg(not(target_os = "windows"))]
pub fn python_bin_path(resource_dir: &Path) -> PathBuf {
    resource_dir.join("python-runtime").join("bin").join("python")
}

#[cfg(target_os = "windows")]
pub fn python_bin_path(resource_dir: &Path) -> PathBuf {
    resource_dir.join("python-runtime").join("python.exe")
}

/// Path to run_server.py inside a bundled resource directory.
pub fn server_script_path(resource_dir: &Path) -> PathBuf {
    resource_dir.join("python_src").join("run_server.py")
}

/// Path to site-packages inside a bundled resource directory.
pub fn site_packages_path(resource_dir: &Path) -> PathBuf {
    resource_dir.join("site-packages")
}

/// Resolve sidecar paths from the app handle.
/// Dev: project-local .venv. Prod: bundled resources via resource_dir().
pub fn resolve_paths(app: &AppHandle) -> SidecarPaths {
    #[cfg(debug_assertions)]
    {
        let _ = app;
        let root = project_root();
        SidecarPaths {
            python: root.join(".venv").join("bin").join("python").to_string_lossy().into_owned(),
            script: root.join("src").join("run_server.py").to_string_lossy().into_owned(),
            pythonpath: None,
        }
    }
    #[cfg(not(debug_assertions))]
    {
        let resource_dir = app.path().resource_dir()
            .expect("[Sidecar] resource_dir unavailable in production build");
        SidecarPaths {
            python: python_bin_path(&resource_dir).to_string_lossy().into_owned(),
            script: server_script_path(&resource_dir).to_string_lossy().into_owned(),
            pythonpath: Some(site_packages_path(&resource_dir).to_string_lossy().into_owned()),
        }
    }
}

/// Returns the project root directory (parent of src-tauri/).
#[cfg(debug_assertions)]
fn project_root() -> PathBuf {
    // CARGO_MANIFEST_DIR points to src-tauri/ at compile time
    let manifest_dir = env!("CARGO_MANIFEST_DIR");
    PathBuf::from(manifest_dir)
        .parent()
        .expect("src-tauri must have a parent directory")
        .to_path_buf()
}

/// Restart attempt number after a process that lived for `uptime`.
pub fn next_restart_count(previous: u32, uptime: Duration) -> u32 {
    if uptime >= STABLE_UPTIME {
        1
    } else {
        previous.saturating_add(1)
    }
}

/// Stop restarting the sidecar; call before terminating it on app exit.
pub fn begin_shutdown() {
    SHUTTING_DOWN.store(true, Ordering::SeqCst);
}

/// Send SIGTERM so the process can clean up, and SIGKILL it after `timeout`.
/// Returns true if it exited by itself.
#[cfg(unix)]
pub fn terminate_gracefully(pid: u32, timeout: Duration) -> bool {
    let signal = |name: &str| {
        std::process::Command::new("kill")
            .args([name, &pid.to_string()])
            .stderr(std::process::Stdio::null())
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
    };

    signal("-TERM");
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if !signal("-0") {
            return true;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    signal("-KILL");
    false
}

/// Windows has no SIGTERM equivalent here; the caller kills the process.
#[cfg(not(unix))]
pub fn terminate_gracefully(_pid: u32, _timeout: Duration) -> bool {
    false
}

/// Compute the restart delay (ms) using exponential backoff capped at 30s.
pub fn restart_delay_ms(count: u32) -> u64 {
    1000u64.saturating_mul(2u64.saturating_pow(count)).min(30_000)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::types::LogManager;

    // ── Pure logic tests (no process spawning) ────────────────────────────────

    #[test]
    fn restart_delay_grows_exponentially() {
        assert_eq!(restart_delay_ms(1), 2_000);
        assert_eq!(restart_delay_ms(2), 4_000);
        assert_eq!(restart_delay_ms(3), 8_000);
        assert_eq!(restart_delay_ms(4), 16_000);
        assert_eq!(restart_delay_ms(5), 30_000); // capped at 30s
    }

    #[test]
    fn restart_count_accumulates_across_quick_crashes() {
        let mut count = 0;
        for _ in 0..6 {
            count = next_restart_count(count, Duration::from_secs(5));
        }
        assert!(count > MAX_RESTARTS, "a crash loop must stop, got {count}");
    }

    #[test]
    fn restart_count_starts_over_after_a_stable_run() {
        assert_eq!(next_restart_count(4, STABLE_UPTIME), 1);
    }

    #[cfg(unix)]
    fn spawn_reaped(script: &str) -> (u32, std::thread::JoinHandle<std::process::ExitStatus>) {
        let mut child = std::process::Command::new("sh").args(["-c", script]).spawn().unwrap();
        let pid = child.id();
        let waiter = std::thread::spawn(move || child.wait().unwrap());
        std::thread::sleep(Duration::from_millis(300));
        (pid, waiter)
    }

    #[test]
    #[cfg(unix)]
    fn terminate_gracefully_lets_the_process_exit_on_sigterm() {
        use std::os::unix::process::ExitStatusExt;
        let (pid, waiter) = spawn_reaped("exec sleep 30");
        assert!(terminate_gracefully(pid, Duration::from_secs(5)));
        assert_eq!(waiter.join().unwrap().signal(), Some(15));
    }

    #[test]
    #[cfg(unix)]
    fn terminate_gracefully_kills_a_process_that_ignores_sigterm() {
        use std::os::unix::process::ExitStatusExt;
        let (pid, waiter) = spawn_reaped("trap '' TERM; exec sleep 30");
        assert!(!terminate_gracefully(pid, Duration::from_millis(500)));
        assert_eq!(waiter.join().unwrap().signal(), Some(9));
    }

    #[test]
    fn restart_delay_caps_at_30s() {
        assert_eq!(restart_delay_ms(10), 30_000);
        assert_eq!(restart_delay_ms(100), 30_000);
    }

    #[test]
    #[cfg(not(target_os = "windows"))]
    fn python_bin_path_resolves_correctly() {
        let dir = PathBuf::from("/resources");
        let p = python_bin_path(&dir);
        assert!(p.to_string_lossy().ends_with("python-runtime/bin/python"), "got: {}", p.display());
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn python_bin_path_resolves_correctly() {
        let dir = PathBuf::from("C:\\resources");
        let p = python_bin_path(&dir);
        assert!(p.to_string_lossy().ends_with("python-runtime\\python.exe"), "got: {}", p.display());
    }

    #[test]
    fn server_script_path_resolves_correctly() {
        let dir = PathBuf::from("/resources");
        let p = server_script_path(&dir);
        assert!(p.to_string_lossy().ends_with("python_src/run_server.py"), "got: {}", p.display());
    }

    #[test]
    fn site_packages_path_resolves_correctly() {
        let dir = PathBuf::from("/resources");
        let p = site_packages_path(&dir);
        assert!(p.to_string_lossy().ends_with("site-packages"), "got: {}", p.display());
    }

    #[test]
    fn project_root_contains_src_tauri() {
        let root = project_root();
        assert!(root.join("src-tauri").exists(), "root: {}", root.display());
    }

    #[test]
    fn sidecar_manager_constructs() {
        let paths = SidecarPaths {
            python: "/tmp/python".into(),
            script: "/tmp/run_server.py".into(),
            pythonpath: None,
        };
        let mgr = SidecarManager::new(
            Arc::new(LogManager::new()),
            "/tmp/test-config.json".into(),
            8676,
            paths,
            Arc::new(Mutex::new(None)),
        );
        assert_eq!(*mgr.restart_count.lock().unwrap(), 0);
    }

    #[test]
    fn sidecar_paths_clones() {
        let paths = SidecarPaths {
            python: "/usr/bin/python".into(),
            script: "/app/run_server.py".into(),
            pythonpath: Some("/app/site-packages".into()),
        };
        let clone = paths.clone();
        assert_eq!(clone.python, paths.python);
        assert_eq!(clone.pythonpath, paths.pythonpath);
    }

    // ── Integration tests (require running Tauri app + Python) ───────────────

    #[test]
    #[ignore = "requires Tauri app handle and Python venv"]
    fn sidecar_starts_python_process() {
        // Verified manually via `mise run tauri-dev`
    }
}
