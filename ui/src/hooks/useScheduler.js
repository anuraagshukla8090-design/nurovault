/**
 * useScheduler — React Query hooks for the Long-Running Agent Runtime
 * ====================================================================
 * Wraps all scheduler REST endpoints with caching, mutations, and polling.
 */

import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { schedulerApi } from '../api/endpoints.js'

// ── Query keys ────────────────────────────────────────────────────────────────

export const schedulerKeys = {
  all:         (wsId) => ['scheduler', wsId],
  jobs:        (wsId, status) => ['scheduler', wsId, 'jobs', status],
  job:         (wsId, jobId) => ['scheduler', wsId, 'jobs', jobId],
  runs:        (wsId, jobId) => ['scheduler', wsId, 'runs', jobId],
  allRuns:     (wsId) => ['scheduler', wsId, 'runs'],
  rules:       (wsId) => ['scheduler', wsId, 'rules'],
  suggestions: (wsId) => ['scheduler', wsId, 'suggestions'],
}

// ── Queries ────────────────────────────────────────────────────────────────────

export function useScheduledJobs(workspaceId, { status } = {}) {
  return useQuery({
    queryKey: schedulerKeys.jobs(workspaceId, status),
    queryFn: () => schedulerApi.listJobs(workspaceId, { status }),
    enabled: !!workspaceId,
    staleTime: 15_000,
  })
}

export function useJobRuns(workspaceId, jobId) {
  return useQuery({
    queryKey: schedulerKeys.runs(workspaceId, jobId),
    queryFn: () => schedulerApi.listRuns(workspaceId, jobId),
    enabled: !!workspaceId && !!jobId,
    staleTime: 10_000,
  })
}

export function useAllRuns(workspaceId, { limit = 20 } = {}) {
  return useQuery({
    queryKey: schedulerKeys.allRuns(workspaceId),
    queryFn: () => schedulerApi.listAllRuns(workspaceId, { limit }),
    enabled: !!workspaceId,
    staleTime: 15_000,
  })
}

export function useMonitoringRules(workspaceId) {
  return useQuery({
    queryKey: schedulerKeys.rules(workspaceId),
    queryFn: () => schedulerApi.listRules(workspaceId),
    enabled: !!workspaceId,
    staleTime: 30_000,
  })
}

export function useProactiveSuggestions(workspaceId) {
  return useQuery({
    queryKey: schedulerKeys.suggestions(workspaceId),
    queryFn: () => schedulerApi.listSuggestions(workspaceId),
    enabled: !!workspaceId,
    staleTime: 30_000,
    refetchInterval: 60_000,
  })
}

// ── Mutations ──────────────────────────────────────────────────────────────────

export function useCreateJob(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body) => schedulerApi.createJob(workspaceId, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: schedulerKeys.jobs(workspaceId) }),
  })
}

export function useUpdateJob(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ jobId, ...body }) => schedulerApi.updateJob(workspaceId, jobId, body),
    onSuccess: (_, { jobId }) => {
      qc.invalidateQueries({ queryKey: schedulerKeys.job(workspaceId, jobId) })
      qc.invalidateQueries({ queryKey: schedulerKeys.jobs(workspaceId) })
    },
  })
}

export function useDeleteJob(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (jobId) => schedulerApi.deleteJob(workspaceId, jobId),
    onSuccess: () => qc.invalidateQueries({ queryKey: schedulerKeys.jobs(workspaceId) }),
  })
}

export function usePauseJob(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (jobId) => schedulerApi.pauseJob(workspaceId, jobId),
    onSuccess: () => qc.invalidateQueries({ queryKey: schedulerKeys.jobs(workspaceId) }),
  })
}

export function useResumeJob(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (jobId) => schedulerApi.resumeJob(workspaceId, jobId),
    onSuccess: () => qc.invalidateQueries({ queryKey: schedulerKeys.jobs(workspaceId) }),
  })
}

export function useTriggerJob(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (jobId) => schedulerApi.triggerJob(workspaceId, jobId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: schedulerKeys.jobs(workspaceId) })
      qc.invalidateQueries({ queryKey: schedulerKeys.allRuns(workspaceId) })
    },
  })
}

export function useCreateRule(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body) => schedulerApi.createRule(workspaceId, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: schedulerKeys.rules(workspaceId) }),
  })
}

export function useDeleteRule(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (ruleId) => schedulerApi.deleteRule(workspaceId, ruleId),
    onSuccess: () => qc.invalidateQueries({ queryKey: schedulerKeys.rules(workspaceId) }),
  })
}

export function useDismissSuggestion(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (suggestionId) => schedulerApi.dismissSuggestion(workspaceId, suggestionId),
    onSuccess: () => qc.invalidateQueries({ queryKey: schedulerKeys.suggestions(workspaceId) }),
  })
}

export function useAcceptSuggestion(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (suggestionId) => schedulerApi.acceptSuggestion(workspaceId, suggestionId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: schedulerKeys.suggestions(workspaceId) })
      qc.invalidateQueries({ queryKey: schedulerKeys.jobs(workspaceId) })
    },
  })
}
