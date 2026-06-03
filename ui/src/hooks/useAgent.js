/**
 * useAgent — React Query hooks for the agent layer
 * ==================================================
 * Wraps all agent REST endpoints with caching, mutations, and polling.
 *
 * Usage:
 *   const { plans, isLoading } = useAgentPlans(workspaceId)
 *   const { createPlan } = useCreatePlan(workspaceId)
 */

import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { agentApi } from '../api/endpoints.js'

// ── Query keys ──────────────────────────────────────────────────────────────

export const agentKeys = {
  all:     (wsId) => ['agent', wsId],
  plans:   (wsId, status) => ['agent', wsId, 'plans', status],
  plan:    (wsId, planId) => ['agent', wsId, 'plans', planId],
  tools:   (wsId) => ['agent', wsId, 'tools'],
  session: (wsId) => ['agent', wsId, 'session'],
}

// ── Queries ─────────────────────────────────────────────────────────────────

export function useAgentPlans(workspaceId, { status, limit = 30, offset = 0 } = {}) {
  return useQuery({
    queryKey: agentKeys.plans(workspaceId, status),
    queryFn: () => agentApi.listPlans(workspaceId, { status, limit, offset }),
    enabled: !!workspaceId,
    staleTime: 10_000,
    refetchInterval: false,
  })
}

export function useAgentPlan(workspaceId, planId) {
  return useQuery({
    queryKey: agentKeys.plan(workspaceId, planId),
    queryFn: () => agentApi.getPlan(workspaceId, planId),
    enabled: !!workspaceId && !!planId,
    staleTime: 5_000,
    // Poll every 2s while executing so step states update
    refetchInterval: (data) =>
      data?.status === 'executing' ? 2000 : false,
  })
}

export function useAgentTools(workspaceId) {
  return useQuery({
    queryKey: agentKeys.tools(workspaceId),
    queryFn: () => agentApi.listTools(workspaceId),
    enabled: !!workspaceId,
    staleTime: 300_000, // tools don't change — cache for 5 min
  })
}

export function useAgentUndoList(workspaceId, planId, { enabled = true } = {}) {
  return useQuery({
    queryKey: [...agentKeys.plan(workspaceId, planId), 'undo'],
    queryFn: () => agentApi.getUndoList(workspaceId, planId),
    enabled: !!workspaceId && !!planId && enabled,
    staleTime: 30_000,
  })
}

// ── Mutations ────────────────────────────────────────────────────────────────

export function useCreatePlan(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ goal, agentSessionId }) =>
      agentApi.plan(workspaceId, { goal, agent_session_id: agentSessionId }),
    onSuccess: () =>
      qc.invalidateQueries({ queryKey: agentKeys.plans(workspaceId) }),
  })
}

export function useApprovePlan(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ planId, overrideLimit = false }) =>
      agentApi.approve(workspaceId, planId, { override_limit: overrideLimit }),
    onSuccess: (_, { planId }) => {
      qc.invalidateQueries({ queryKey: agentKeys.plan(workspaceId, planId) })
      qc.invalidateQueries({ queryKey: agentKeys.plans(workspaceId) })
    },
  })
}

export function useExecutePlan(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ planId }) => agentApi.execute(workspaceId, planId),
    onSuccess: (_, { planId }) => {
      qc.invalidateQueries({ queryKey: agentKeys.plan(workspaceId, planId) })
      qc.invalidateQueries({ queryKey: agentKeys.plans(workspaceId) })
    },
  })
}

export function useCancelPlan(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ planId, reason = 'user_cancelled' }) =>
      agentApi.cancel(workspaceId, planId, { reason }),
    onSuccess: (_, { planId }) => {
      qc.invalidateQueries({ queryKey: agentKeys.plan(workspaceId, planId) })
      qc.invalidateQueries({ queryKey: agentKeys.plans(workspaceId) })
    },
  })
}

export function useReplanGoal(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ planId, updatedGoal, constraints = {} }) =>
      agentApi.replan(workspaceId, planId, { updated_goal: updatedGoal, constraints }),
    onSuccess: () =>
      qc.invalidateQueries({ queryKey: agentKeys.plans(workspaceId) }),
  })
}

export function useUndoStep(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ planId, stepId }) =>
      agentApi.undoStep(workspaceId, planId, stepId),
    onSuccess: (_, { planId }) => {
      qc.invalidateQueries({ queryKey: agentKeys.plan(workspaceId, planId) })
    },
  })
}
