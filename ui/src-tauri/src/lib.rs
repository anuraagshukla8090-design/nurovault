// NeuronVault — Tauri Desktop Shell
// ===================================
// Core app logic: sidecar lifecycle, Tauri commands, system tray.
//
// Architecture:
//   1. App starts → launch neuronvault-server sidecar
//   2. Read stdout until "PORT=XXXX" line → store port in AppState
//   3. Set window URL to http://127.0.0.1:{port}
//   4. On window close → kill sidecar → exit
//
// Commands exposed to frontend (via invoke):
//   get_backend_port  → u16
//   pick_folder       → Option<String>
//   show_notification → ()
//
// Tray:
//   "Open NeuronVault" → show + focus window
//   "Quit"             → kill sidecar + exit

use std::sync::{Arc, Mutex};
use std::io::{BufRead, BufReader};

use tauri::{
    AppHandle, Manager, State, Emitter,
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_shell::ShellExt;
use tauri_plugin_shell::process::CommandChild;

// ── App state ────────────────────────────────────────────────────────────────

/// Shared application state threaded through all Tauri commands.
pub struct AppState {
    /// Port the FastAPI backend sidecar is listening on.
    pub backend_port: Arc<Mutex<Option<u16>>>,
    /// Handle to the running sidecar process (for clean kill on exit).
    pub sidecar_child: Arc<Mutex<Option<CommandChild>>>,
    /// Unix timestamp of when the sidecar was launched (for uptime reporting).
    pub startup_time: Arc<Mutex<Option<std::time::Instant>>>,
}

impl AppState {
    fn new() -> Self {
        Self {
            backend_port: Arc::new(Mutex::new(None)),
            sidecar_child: Arc::new(Mutex::new(None)),
            startup_time: Arc::new(Mutex::new(None)),
        }
    }
}

// ── Tauri commands ────────────────────────────────────────────────────────────

/// Return the port the backend sidecar is listening on.
/// The frontend calls this once on startup to build API/WS URLs.
#[tauri::command]
fn get_backend_port(state: State<'_, AppState>) -> Option<u16> {
    *state.backend_port.lock().unwrap()
}

/// Open a native OS folder picker dialog and return the selected path.
/// Returns None if the user cancels.
#[tauri::command]
async fn pick_folder(app: AppHandle) -> Option<String> {
    app.dialog()
        .file()
        .set_title("Select Workspace Folder")
        .blocking_pick_folder()
        .map(|p| p.to_string())
}

/// Send an OS desktop notification.
/// Used by the frontend to surface cognition / rename events.
#[tauri::command]
async fn show_notification(app: AppHandle, title: String, body: String) {
    use tauri_plugin_notification::NotificationExt;
    let _ = app
        .notification()
        .builder()
        .title(&title)
        .body(&body)
        .show();
}

/// Return the app version string from tauri.conf.json.
#[tauri::command]
fn get_app_version(app: AppHandle) -> String {
    app.package_info().version.to_string()
}

/// Return the user data directory path (AppData/NeuronVault on Windows).
#[tauri::command]
fn get_data_dir(app: AppHandle) -> String {
    app.path()
        .app_data_dir()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_else(|_| String::from("unknown"))
}

/// Open a path in the OS file explorer (Windows Explorer, Finder, etc.).
#[tauri::command]
async fn open_in_explorer(path: String) {
    #[cfg(target_os = "windows")]
    { let _ = std::process::Command::new("explorer").arg(&path).spawn(); }
    #[cfg(target_os = "macos")]
    { let _ = std::process::Command::new("open").arg(&path).spawn(); }
    #[cfg(target_os = "linux")]
    { let _ = std::process::Command::new("xdg-open").arg(&path).spawn(); }
}

/// Kill the sidecar and restart the entire Tauri application.
#[tauri::command]
async fn restart_app(app: AppHandle, state: State<'_, AppState>) {
    kill_sidecar(&app);
    app.restart();
}

/// Return the current sidecar status (running, port, uptime).
#[tauri::command]
fn get_sidecar_status(state: State<'_, AppState>) -> serde_json::Value {
    let port = *state.backend_port.lock().unwrap();
    let uptime_secs = state.startup_time.lock().unwrap()
        .map(|t| t.elapsed().as_secs())
        .unwrap_or(0);
    serde_json::json!({
        "running": port.is_some(),
        "port": port,
        "uptime_secs": uptime_secs,
    })
}

// ── Sidecar lifecycle ─────────────────────────────────────────────────────────

/// Launch the neuronvault-server sidecar and wait for the port announcement.
///
/// Protocol: sidecar writes "PORT=<n>\n" as its first stdout line.
/// We read until that line is found (blocking), then store the port and
/// navigate the main window to the backend URL.
fn launch_sidecar(app: &AppHandle) -> Result<(), String> {
    let shell = app.shell();

    let (mut rx, child) = shell
        .sidecar("neuronvault-server")
        .map_err(|e| format!("sidecar not found: {e}"))?
        .spawn()
        .map_err(|e| format!("sidecar spawn failed: {e}"))?;

    // Store child handle so we can kill it on exit
    let state = app.state::<AppState>();
    *state.sidecar_child.lock().unwrap() = Some(child);

    // Read stdout asynchronously until PORT= line found
    let app_clone = app.clone();
    tauri::async_runtime::spawn(async move {
        use tauri_plugin_shell::process::CommandEvent;

        let state = app_clone.state::<AppState>();
        let mut port_found = false;

        while let Some(event) = rx.recv().await {
            match event {
                CommandEvent::Stdout(line) => {
                    let text = String::from_utf8_lossy(&line);
                    let trimmed = text.trim();

                    if !port_found {
                        if let Some(port_str) = trimmed.strip_prefix("PORT=") {
                            if let Ok(port) = port_str.parse::<u16>() {
                                *state.backend_port.lock().unwrap() = Some(port);
                                *state.startup_time.lock().unwrap() = Some(std::time::Instant::now());
                                port_found = true;

                                // Notify the frontend so it can update its API base URL
                                let _ = app_clone.emit("backend-ready", port);

                                // Navigate the main window to the backend
                                if let Some(window) = app_clone.get_webview_window("main") {
                                    let url = format!("http://127.0.0.1:{port}");
                                    let _ = window.navigate(url.parse().unwrap());
                                }

                                log::info!("NeuronVault backend ready on port {port}");
                            }
                        }
                    }
                }
                CommandEvent::Stderr(line) => {
                    let text = String::from_utf8_lossy(&line);
                    log::debug!("[backend] {}", text.trim());
                }
                CommandEvent::Error(e) => {
                    log::error!("sidecar error: {e}");
                    break;
                }
                CommandEvent::Terminated(status) => {
                    log::warn!("sidecar terminated: {:?}", status);
                    break;
                }
                _ => {}
            }
        }
    });

    Ok(())
}

/// Kill the sidecar process cleanly.
fn kill_sidecar(app: &AppHandle) {
    let state = app.state::<AppState>();
    if let Some(child) = state.sidecar_child.lock().unwrap().take() {
        let _ = child.kill();
    }
}

// ── System tray ───────────────────────────────────────────────────────────────

fn setup_tray(app: &AppHandle) -> Result<(), tauri::Error> {
    let open = MenuItem::with_id(app, "open", "Open NeuronVault", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &quit])?;

    TrayIconBuilder::new()
        .menu(&menu)
        .tooltip("NeuronVault")
        // Use the app icon — loaded from tauri.conf.json bundle.icon
        .icon(app.default_window_icon().unwrap().clone())
        .on_menu_event(|app, event| match event.id.as_ref() {
            "open" => {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.show();
                    let _ = window.set_focus();
                }
            }
            "quit" => {
                kill_sidecar(app);
                app.exit(0);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            // Double-click on tray icon → show window
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                let app = tray.app_handle();
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.show();
                    let _ = window.set_focus();
                }
            }
        })
        .build(app)?;

    Ok(())
}

// ── App entry point ───────────────────────────────────────────────────────────

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_fs::init())
        .manage(AppState::new())
        .invoke_handler(tauri::generate_handler![
            get_backend_port,
            pick_folder,
            show_notification,
            get_app_version,
            get_data_dir,
            open_in_explorer,
            restart_app,
            get_sidecar_status,
        ])
        .setup(|app| {
            // System tray
            setup_tray(app.handle())?;

            // In production: launch the Python sidecar
            // In dev mode: backend is expected to be running separately
            #[cfg(not(debug_assertions))]
            {
                if let Err(e) = launch_sidecar(app.handle()) {
                    eprintln!("Failed to launch backend sidecar: {e}");
                    // Don't panic — let the window open so the user can see an error
                }
            }

            // In debug mode: backend URL is the Vite dev server's proxy target
            #[cfg(debug_assertions)]
            {
                log::info!("Debug mode: backend sidecar not launched — connect to http://127.0.0.1:8000 manually");
            }

            Ok(())
        })
        .on_window_event(|window, event| {
            // On main window close: kill sidecar + hide to tray (or exit)
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                // In production: kill sidecar on close
                #[cfg(not(debug_assertions))]
                {
                    kill_sidecar(window.app_handle());
                    // Exit the process — don't just hide to tray on close
                    window.app_handle().exit(0);
                }

                // In debug: just close the window, leave backend running
                #[cfg(debug_assertions)]
                {
                    let _ = window.destroy();
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running NeuronVault");
}
