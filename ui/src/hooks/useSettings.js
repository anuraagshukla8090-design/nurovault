/**
 * useSettings — settings CRUD hooks
 * ====================================
 * React Query hooks for GET /api/v1/settings and PATCH /api/v1/settings.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client.js'

// ── API calls ─────────────────────────────────────────────────────────────────

export const settingsApi = {
  get:     ()       => api.get('/settings'),
  patch:   (body)   => api.patch('/settings', body),
  testLlm: (body)   => api.post('/settings/test-llm', body),
}

// ── Hooks ─────────────────────────────────────────────────────────────────────

/** Fetch current settings snapshot. */
export function useSettings() {
  return useQuery({
    queryKey: ['settings'],
    queryFn: settingsApi.get,
    staleTime: 30_000,
  })
}

/** Patch settings at runtime. Invalidates the settings cache on success. */
export function usePatchSettings() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body) => settingsApi.patch(body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['settings'] }),
  })
}

/** Test LLM connectivity without mutating settings. */
export function useTestLlmConnection() {
  return useMutation({
    mutationFn: (body) => settingsApi.testLlm(body),
  })
}
