/**
 * NeuronVault API Endpoints
 * =========================
 * All API calls in one place — views and hooks import from here, never from
 * the client directly. Keeps the API surface visible and easy to audit.
 */

import { api } from './client.js'

// ── System ─────────────────────────────────────────────────────────────────

export const systemApi = {
  health: () => api.get('/system/health'),
  info:   () => api.get('/system/info'),
}

// ── Workspaces ─────────────────────────────────────────────────────────────

export const workspacesApi = {
  list: (limit = 50, offset = 0) =>
    api.get(`/workspaces?limit=${limit}&offset=${offset}`),

  get: (workspaceId) =>
    api.get(`/workspaces/${workspaceId}`),

  create: ({ name, root_path, description = '', icon = '' }) =>
    api.post('/workspaces', { name, root_path, description, icon }),

  scan: (workspaceId) =>
    api.post(`/workspaces/${workspaceId}/scan`, {}),
}

// ── File Nodes ─────────────────────────────────────────────────────────────

export const fileNodesApi = {
  list: (workspaceId, { limit = 100, offset = 0 } = {}) =>
    api.get(`/workspaces/${workspaceId}/files?limit=${limit}&offset=${offset}`),
}

// ── Search ─────────────────────────────────────────────────────────────────

export const searchApi = {
  search: (workspaceId, { query, limit = 20 }) =>
    api.post(`/workspaces/${workspaceId}/search`, { query, limit }),
}

// ── Intelligence ───────────────────────────────────────────────────────────

export const intelligenceApi = {
  analyzeFile: (workspaceId, { file_id, neighbor_limit = 10, max_suggestions = 5 }) =>
    api.post(`/workspaces/${workspaceId}/intelligence/analyze`, {
      file_id, neighbor_limit, max_suggestions,
    }),

  conventions: (workspaceId) =>
    api.get(`/workspaces/${workspaceId}/intelligence/conventions`),
}

// ── Organization Intelligence ──────────────────────────────────────────────

export const organizationApi = {
  analyze: (workspaceId, { group_threshold = 0.65, min_embedded_files = 5, force_refresh = false } = {}) =>
    api.post(`/workspaces/${workspaceId}/organization/analyze`, {
      group_threshold, min_embedded_files, force_refresh,
    }),

  insights: (workspaceId) =>
    api.get(`/workspaces/${workspaceId}/organization/insights`),

  groups: (workspaceId, { exclude_singletons = false, min_size = 1, limit = 50, offset = 0 } = {}) =>
    api.get(
      `/workspaces/${workspaceId}/organization/groups` +
      `?exclude_singletons=${exclude_singletons}&min_size=${min_size}&limit=${limit}&offset=${offset}`
    ),

  duplicates: (workspaceId) =>
    api.get(`/workspaces/${workspaceId}/organization/duplicates`),

  recommendations: (workspaceId, { priority, type } = {}) => {
    const params = new URLSearchParams()
    if (priority) priority.forEach(p => params.append('priority', p))
    if (type)     type.forEach(t => params.append('type', t))
    const qs = params.toString() ? `?${params}` : ''
    return api.get(`/workspaces/${workspaceId}/organization/recommendations${qs}`)
  },
}

// ── Rename Workflow ────────────────────────────────────────────────────────

export const renameApi = {
  groupedSuggestions: (workspaceId, { min_confidence = 0.50, max_files = 50 } = {}) =>
    api.get(
      `/workspaces/${workspaceId}/rename/suggestions/grouped` +
      `?min_confidence=${min_confidence}&max_files=${max_files}`
    ),

  createSession: (workspaceId, { file_ids, min_confidence = 0.50 }) =>
    api.post(`/workspaces/${workspaceId}/rename/sessions`, { file_ids, min_confidence }),

  getSession: (workspaceId, sessionId) =>
    api.get(`/workspaces/${workspaceId}/rename/sessions/${sessionId}`),

  preview: (workspaceId, sessionId) =>
    api.post(`/workspaces/${workspaceId}/rename/sessions/${sessionId}/preview`, {}),

  commit: (workspaceId, sessionId, operationIds = null) =>
    api.post(`/workspaces/${workspaceId}/rename/sessions/${sessionId}/commit`,
      operationIds ? { operation_ids: operationIds } : {}
    ),

  abandon: (workspaceId, sessionId) =>
    api.delete(`/workspaces/${workspaceId}/rename/sessions/${sessionId}`),

  history: (workspaceId, { session_id, file_id, limit = 20 } = {}) => {
    const params = new URLSearchParams({ limit })
    if (session_id) params.set('session_id', session_id)
    if (file_id)    params.set('file_id', file_id)
    return api.get(`/workspaces/${workspaceId}/rename/history?${params}`)
  },

  undo: (workspaceId, recordId) =>
    api.post(`/workspaces/${workspaceId}/rename/undo/${recordId}`, {}),
}
