/**
 * tauri.js — Tauri / Browser context abstraction
 * ================================================
 * Provides a unified API for capabilities that differ between:
 *   - Tauri desktop context (native OS features available)
 *   - Browser context (fallback to web equivalents or graceful no-ops)
 *
 * IMPORTANT: All functions in this module are safe to call in both contexts.
 * They never throw — browser context returns sensible fallbacks.
 *
 * Usage:
 *   import { isTauri, pickFolder, getApiBaseUrl, showDesktopNotification } from '../lib/tauri.js'
 *
 *   if (isTauri()) {
 *     // Desktop-specific UX
 *   }
 */

// ── Context detection ─────────────────────────────────────────────────────────

/**
 * Returns true when running inside a Tauri desktop window.
 * Uses the presence of __TAURI_INTERNALS__ which Tauri injects into the webview.
 */
export function isTauri() {
  return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window
}

// ── Backend URL resolution ────────────────────────────────────────────────────

/**
 * Returns the base URL for backend API requests.
 *
 * In Tauri production:
 *   - The backend port is injected by lib.rs via window.__NEURONVAULT_PORT__
 *   - Returns "http://127.0.0.1:<port>" so fetch() hits the sidecar directly
 *
 * In browser dev mode:
 *   - Returns "" (empty string) so all /api/* requests go through Vite's proxy
 *
 * In Tauri dev mode:
 *   - Vite dev server is used (devUrl in tauri.conf.json), proxy works normally
 *   - Returns "" — proxy handles routing
 */
export function getApiBaseUrl() {
  if (typeof window !== 'undefined' && window.__NEURONVAULT_PORT__) {
    return `http://127.0.0.1:${window.__NEURONVAULT_PORT__}`
  }
  return ''
}

/**
 * Returns the WebSocket URL for the live event feed.
 *
 * In Tauri production:
 *   - Returns "ws://127.0.0.1:<port>/ws/events"
 *
 * In browser:
 *   - Returns derived URL from location.host (handles both http and https)
 */
export function getWsUrl() {
  if (typeof window !== 'undefined' && window.__NEURONVAULT_PORT__) {
    return `ws://127.0.0.1:${window.__NEURONVAULT_PORT__}/ws/events`
  }
  const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${protocol}://${window.location.host}/ws/events`
}

// ── Native folder picker ──────────────────────────────────────────────────────

/**
 * Open a native OS folder picker dialog.
 *
 * In Tauri: uses tauri-plugin-dialog → native OS folder browser
 * In browser: returns null (caller should show a text input instead)
 *
 * @returns {Promise<string|null>} Selected folder path, or null if cancelled/browser
 */
export async function pickFolder() {
  if (!isTauri()) return null

  try {
    const { invoke } = await import('@tauri-apps/api/core')
    return await invoke('pick_folder')
  } catch (err) {
    console.warn('pickFolder failed:', err)
    return null
  }
}

// ── Desktop notifications ─────────────────────────────────────────────────────

/**
 * Send a desktop OS notification.
 *
 * In Tauri: uses tauri-plugin-notification → native OS notification
 * In browser: uses the Web Notifications API (requires user permission)
 *
 * @param {string} title — Notification title
 * @param {string} body — Notification body text
 */
export async function showDesktopNotification(title, body) {
  if (isTauri()) {
    try {
      const { invoke } = await import('@tauri-apps/api/core')
      await invoke('show_notification', { title, body })
    } catch (err) {
      console.warn('showDesktopNotification (Tauri) failed:', err)
    }
    return
  }

  // Browser fallback — Web Notifications API
  if ('Notification' in window) {
    if (Notification.permission === 'granted') {
      new Notification(title, { body, icon: '/favicon.svg' })
    } else if (Notification.permission !== 'denied') {
      const permission = await Notification.requestPermission()
      if (permission === 'granted') {
        new Notification(title, { body, icon: '/favicon.svg' })
      }
    }
  }
}

// ── Backend port injection (called by Tauri shell) ────────────────────────────

/**
 * Listen for the 'backend-ready' event from Tauri and store the port.
 * This is called once during app startup from main.jsx in Tauri context.
 *
 * The port is written to window.__NEURONVAULT_PORT__ so getApiBaseUrl()
 * and getWsUrl() can read it synchronously.
 */
export async function initTauriBackendPort() {
  if (!isTauri()) return

  try {
    const { listen } = await import('@tauri-apps/api/event')
    const { invoke } = await import('@tauri-apps/api/core')

    // Check if port is already available (sidecar started before frontend)
    const port = await invoke('get_backend_port')
    if (port) {
      window.__NEURONVAULT_PORT__ = port
      return
    }

    // Otherwise, wait for the backend-ready event
    const unlisten = await listen('backend-ready', (event) => {
      window.__NEURONVAULT_PORT__ = event.payload
      unlisten()
    })
  } catch (err) {
    console.warn('initTauriBackendPort failed:', err)
  }
}

// ── Tauri window controls ─────────────────────────────────────────────────────

/**
 * Minimize the native desktop window.
 * No-op in browser context.
 */
export async function minimizeWindow() {
  if (!isTauri()) return
  try {
    const { getCurrentWindow } = await import('@tauri-apps/api/window')
    await getCurrentWindow().minimize()
  } catch {}
}

/**
 * Close the native desktop window (triggers CloseRequested event in Rust).
 * No-op in browser context.
 */
export async function closeWindow() {
  if (!isTauri()) return
  try {
    const { getCurrentWindow } = await import('@tauri-apps/api/window')
    await getCurrentWindow().close()
  } catch {}
}

// ── Phase 16: Desktop packaging + first-run ───────────────────────────────────

/**
 * Return the application version string from tauri.conf.json.
 * In browser: returns 'dev'.
 */
export async function getAppVersion() {
  if (!isTauri()) return 'dev'
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    return await invoke('get_app_version')
  } catch {
    return 'unknown'
  }
}

/**
 * Return the user data directory path (AppData/NeuronVault on Windows).
 * In browser: returns null.
 */
export async function getDataDir() {
  if (!isTauri()) return null
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    return await invoke('get_data_dir')
  } catch {
    return null
  }
}

/**
 * Open a file path in the OS file explorer (Windows Explorer, Finder, etc.)
 * No-op in browser context.
 * @param {string} path — Absolute path to open
 */
export async function openInExplorer(path) {
  if (!isTauri()) return
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    await invoke('open_in_explorer', { path })
  } catch (err) {
    console.warn('openInExplorer failed:', err)
  }
}

/**
 * Kill the backend sidecar and restart the entire Tauri application.
 * No-op in browser context.
 */
export async function restartApp() {
  if (!isTauri()) return
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    await invoke('restart_app')
  } catch (err) {
    console.warn('restartApp failed:', err)
  }
}

/**
 * Get the current sidecar process status.
 * @returns {{ running: boolean, port: number|null, uptime_secs: number }}
 */
export async function getSidecarStatus() {
  if (!isTauri()) return { running: false, port: null, uptime_secs: 0 }
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    return await invoke('get_sidecar_status')
  } catch {
    return { running: false, port: null, uptime_secs: 0 }
  }
}
