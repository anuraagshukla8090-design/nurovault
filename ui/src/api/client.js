/**
 * NeuronVault API Client
 * ======================
 * Typed fetch wrapper for all backend REST calls.
 *
 * Design rules:
 * - All requests go through `request()` — single place for auth, error, base URL
 * - Errors are thrown as `ApiError` with { status, message, details }
 * - JSON only — no multipart, no form-data needed in Phase 5
 * - Base URL is inferred from Vite proxy (empty string = same origin)
 */

const BASE = '/api/v1'

export class ApiError extends Error {
  constructor(status, message, details = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.details = details
  }
}

/**
 * Core request helper.
 * @template T
 * @param {string} path
 * @param {RequestInit} [options]
 * @returns {Promise<T>}
 */
async function request(path, options = {}) {
  const url = `${BASE}${path}`
  const res = await fetch(url, {
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers ?? {}),
    },
    ...options,
  })

  if (!res.ok) {
    let detail = null
    try { detail = await res.json() } catch {}
    // Extract message from standard FastAPI validation, custom NeuronVaultError, or fallback
    let msg = `HTTP ${res.status}`
    if (detail?.error?.message) {
      msg = detail.error.message
    } else if (typeof detail?.detail === 'string') {
      msg = detail.detail
    } else if (Array.isArray(detail?.detail) && detail.detail.length > 0) {
      msg = detail.detail[0].msg
    } else if (detail?.message) {
      msg = detail.message
    }
    throw new ApiError(res.status, msg, detail)
  }

  // 204 No Content
  if (res.status === 204) return null

  return res.json()
}

// ── Convenience methods ────────────────────────────────────────────────────

export const api = {
  get:    (path) => request(path, { method: 'GET' }),
  post:   (path, body) => request(path, { method: 'POST', body: JSON.stringify(body) }),
  delete: (path) => request(path, { method: 'DELETE' }),
  patch:  (path, body) => request(path, { method: 'PATCH', body: JSON.stringify(body) }),
}
