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

// ── Chat ───────────────────────────────────────────────────────────────────

export const chatApi = {
  send: (workspaceId, { message, session_id = null }) =>
    api.post(`/workspaces/${workspaceId}/chat`, { message, session_id }),

  history: (workspaceId, sessionId, limit = 50) =>
    api.get(`/workspaces/${workspaceId}/chat/history?session_id=${sessionId}&limit=${limit}`),
}

// ── Agent ──────────────────────────────────────────────────────────────────

export const agentApi = {
  createSession: (workspaceId) =>
    api.post(`/workspaces/${workspaceId}/agent/sessions`, {}),

  plan: (workspaceId, { goal, agent_session_id = null }) =>
    api.post(`/workspaces/${workspaceId}/agent/plan`, { goal, agent_session_id }),

  listPlans: (workspaceId, { status, limit = 30, offset = 0 } = {}) => {
    const params = new URLSearchParams({ limit, offset })
    if (status) params.set('status', status)
    return api.get(`/workspaces/${workspaceId}/agent/plans?${params}`)
  },

  getPlan: (workspaceId, planId) =>
    api.get(`/workspaces/${workspaceId}/agent/plans/${planId}`),

  approve: (workspaceId, planId, { override_limit = false } = {}) =>
    api.post(`/workspaces/${workspaceId}/agent/plans/${planId}/approve`, { override_limit }),

  execute: (workspaceId, planId) =>
    api.post(`/workspaces/${workspaceId}/agent/plans/${planId}/execute`, {}),

  cancel: (workspaceId, planId, { reason = 'user_cancelled' } = {}) =>
    api.post(`/workspaces/${workspaceId}/agent/plans/${planId}/cancel`, { reason }),

  replan: (workspaceId, planId, { updated_goal, constraints = {} } = {}) =>
    api.post(`/workspaces/${workspaceId}/agent/plans/${planId}/replan`, { updated_goal, constraints }),

  getUndoList: (workspaceId, planId) =>
    api.get(`/workspaces/${workspaceId}/agent/plans/${planId}/undo`),

  undoStep: (workspaceId, planId, stepId) =>
    api.post(`/workspaces/${workspaceId}/agent/plans/${planId}/undo/${stepId}`, {}),

  listTools: (workspaceId) =>
    api.get(`/workspaces/${workspaceId}/agent/tools`),
}

// ── Scheduler ─────────────────────────────────────────────────────────────────

export const schedulerApi = {
  // Jobs
  createJob: (workspaceId, body) =>
    api.post(`/workspaces/${workspaceId}/scheduler/jobs`, body),

  listJobs: (workspaceId, { status, limit = 50, offset = 0 } = {}) => {
    const params = new URLSearchParams({ limit, offset })
    if (status) params.set('job_status', status)
    return api.get(`/workspaces/${workspaceId}/scheduler/jobs?${params}`)
  },

  getJob: (workspaceId, jobId) =>
    api.get(`/workspaces/${workspaceId}/scheduler/jobs/${jobId}`),

  updateJob: (workspaceId, jobId, body) =>
    api.put(`/workspaces/${workspaceId}/scheduler/jobs/${jobId}`, body),

  deleteJob: (workspaceId, jobId) =>
    api.delete(`/workspaces/${workspaceId}/scheduler/jobs/${jobId}`),

  pauseJob: (workspaceId, jobId) =>
    api.post(`/workspaces/${workspaceId}/scheduler/jobs/${jobId}/pause`, {}),

  resumeJob: (workspaceId, jobId) =>
    api.post(`/workspaces/${workspaceId}/scheduler/jobs/${jobId}/resume`, {}),

  triggerJob: (workspaceId, jobId) =>
    api.post(`/workspaces/${workspaceId}/scheduler/jobs/${jobId}/trigger`, {}),

  listRuns: (workspaceId, jobId, { limit = 50, offset = 0 } = {}) =>
    api.get(`/workspaces/${workspaceId}/scheduler/jobs/${jobId}/runs?limit=${limit}&offset=${offset}`),

  listAllRuns: (workspaceId, { limit = 50 } = {}) =>
    api.get(`/workspaces/${workspaceId}/scheduler/runs?limit=${limit}`),

  // Rules
  createRule: (workspaceId, body) =>
    api.post(`/workspaces/${workspaceId}/scheduler/rules`, body),

  listRules: (workspaceId) =>
    api.get(`/workspaces/${workspaceId}/scheduler/rules`),

  deleteRule: (workspaceId, ruleId) =>
    api.delete(`/workspaces/${workspaceId}/scheduler/rules/${ruleId}`),

  // Suggestions
  listSuggestions: (workspaceId, { include_dismissed = false, limit = 20 } = {}) =>
    api.get(`/workspaces/${workspaceId}/scheduler/suggestions?include_dismissed=${include_dismissed}&limit=${limit}`),

  dismissSuggestion: (workspaceId, suggestionId) =>
    api.post(`/workspaces/${workspaceId}/scheduler/suggestions/${suggestionId}/dismiss`, {}),

  acceptSuggestion: (workspaceId, suggestionId) =>
    api.post(`/workspaces/${workspaceId}/scheduler/suggestions/${suggestionId}/accept`, {}),
}
