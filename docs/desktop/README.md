# NeuronVault Desktop — Developer Guide

NeuronVault can run as both a **browser-served web app** (existing dev mode) and a
**native desktop application** via Tauri. This document covers desktop setup, dev
workflows, and production build steps.

---

## Architecture

```
NeuronVault.exe  (Tauri shell — ~5 MB native binary)
  │
  ├── WebView2   (renders React UI — same code as browser mode)
  │     └── http://127.0.0.1:<dynamic_port>
  │
  └── Sidecar: neuronvault-server.exe  (PyInstaller-bundled FastAPI)
        ├── Discovers a free port at startup
        ├── Announces "PORT=<n>" to stdout (read by Tauri shell)
        └── Serves: FastAPI REST + WebSocket + static UI files
```

The frontend auto-detects whether it is running inside Tauri via
`window.__TAURI_INTERNALS__` and adjusts API/WS URLs accordingly.

---

## Prerequisites

### 1. Install Rust (required for Tauri build)

```powershell
winget install Rustlang.Rustup
# Restart terminal, then:
rustup target add x86_64-pc-windows-msvc
rustup component add rust-src
```

Verify: `rustc --version` — should show `rustc 1.77+`

### 2. Install WebView2 Runtime (Windows)

WebView2 is pre-installed on Windows 10/11. If missing:
https://developer.microsoft.com/en-us/microsoft-edge/webview2/

### 3. Install Visual Studio Build Tools (Windows)

Required for Rust/Tauri compilation on Windows:
https://visualstudio.microsoft.com/visual-cpp-build-tools/

Select: "Desktop development with C++" workload.

### 4. Install Python + backend dependencies

```powershell
pip install -e ".[dev,vector,embeddings]"
pip install pyinstaller   # for sidecar build only
```

---

## Development Workflows

### Browser Dev Mode (existing — no Rust needed)

```powershell
# Terminal 1: backend
uvicorn neuronvault.main:app --reload --port 8000

# Terminal 2: frontend
cd ui && npm run dev
# → http://localhost:5173
```

### Tauri Dev Mode (after Rust installed)

In Tauri dev mode, the Rust shell opens a native window that loads the Vite dev server.
The Python backend must be started separately — no sidecar is launched in debug builds.

```powershell
# Terminal 1: backend (same as above)
uvicorn neuronvault.main:app --reload --port 8000

# Terminal 2: Tauri dev (opens native desktop window)
cd ui && npm run dev:tauri
```

The Tauri window will hot-reload when you change React files (same as browser dev mode).
Rust code changes require a Tauri restart.

---

## Production Build

### Step 1: Build the Python sidecar

```powershell
python scripts/build_sidecar.py
```

This produces:
```
ui/src-tauri/binaries/neuronvault-server-x86_64-pc-windows-msvc.exe
```

Options:
```powershell
python scripts/build_sidecar.py --clean     # clean PyInstaller cache first
python scripts/build_sidecar.py --onedir    # directory output (faster startup)
```

### Step 2: Build the Tauri desktop installer

```powershell
cd ui && npm run build:tauri
```

This:
1. Runs `npm run build` (Vite bundles the React frontend into `ui/dist/`)
2. Compiles the Rust shell
3. Bundles frontend + sidecar into a Windows installer (`.msi`) and/or portable (`.exe`)

Output location: `ui/src-tauri/target/release/bundle/`

---

## File Structure

```
nurovault/
  src/
    neuronvault/
      main.py                    # FastAPI app (browser mode entry point)
      desktop_server.py          # Sidecar entry point (dynamic port + stdout protocol)
  scripts/
    build_sidecar.py             # PyInstaller build automation
  ui/
    package.json                 # Added: @tauri-apps/api, @tauri-apps/cli, tauri scripts
    vite.config.js               # Added: clearScreen:false, strictPort:false, envPrefix
    src/
      main.jsx                   # Added: initTauriBackendPort() on startup
      lib/
        tauri.js                 # NEW: isTauri, getApiBaseUrl, getWsUrl, pickFolder, etc.
      hooks/
        useWebSocket.js          # Updated: dynamic WS URL via getWsUrl()
      views/
        WorkspacesView.jsx       # Updated: native "📁 Browse" folder picker button
    src-tauri/
      Cargo.toml                 # Tauri + plugins (shell, dialog, notification, fs)
      tauri.conf.json            # App config (window, sidecar, bundle, icons)
      capabilities/
        default.json             # Permission grants for Tauri v2
      build.rs                   # Tauri build codegen
      src/
        main.rs                  # Entry point (5 lines)
        lib.rs                   # Sidecar lifecycle, commands, tray
```

---

## Tauri Commands (Frontend → Rust)

All commands are invoked via `@tauri-apps/api/core`'s `invoke()`:

| Command | Args | Returns | Description |
|---|---|---|---|
| `get_backend_port` | — | `number \| null` | Backend sidecar port |
| `pick_folder` | — | `string \| null` | Native OS folder dialog |
| `show_notification` | `title, body` | `void` | OS desktop notification |

---

## Context Detection

```js
import { isTauri } from './lib/tauri.js'

if (isTauri()) {
  // Native desktop features available
} else {
  // Browser fallbacks
}
```

---

## Backend Port Protocol

In production (Tauri), the sidecar communicates its port via stdout:

```
# sidecar stdout line 1:
PORT=8742

# sidecar stdout line 2:
READY
```

Tauri reads these lines asynchronously, stores the port in `AppState`, emits
a `backend-ready` event to the frontend, and navigates the window to
`http://127.0.0.1:8742`.

The frontend calls `get_backend_port` on startup via `initTauriBackendPort()` to
set `window.__NEURONVAULT_PORT__` which `getApiBaseUrl()` and `getWsUrl()` read.

---

## Troubleshooting

### "rustc not found"
Install Rust: `winget install Rustlang.Rustup` and restart your terminal.

### "sidecar not found" at runtime
Build the sidecar first: `python scripts/build_sidecar.py`
Verify the binary exists at: `ui/src-tauri/binaries/neuronvault-server-x86_64-pc-windows-msvc.exe`

### WebSocket disconnects in Tauri window
Check that `window.__NEURONVAULT_PORT__` is set before the first connection attempt.
`initTauriBackendPort()` handles this — ensure it's called before `useWebSocket`.

### "missing icon" build error
Generate icons from a source PNG (1024x1024):
```powershell
cd ui && npx @tauri-apps/cli@2 icon path/to/icon.png
```

### Backend port conflict
Set `NEURONVAULT_PORT=9000` environment variable to change the preferred port.
The sidecar will fall back to an OS-assigned free port if the preferred one is taken.
