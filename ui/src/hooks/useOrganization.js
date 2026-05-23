/**
 * Organization intelligence hooks — TanStack Query wrappers
 */

import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { organizationApi } from '../api/endpoints.js'

export function useOrganizationInsights(workspaceId) {
  return useQuery({
    queryKey: ['org-insights', workspaceId],
    queryFn: () => organizationApi.insights(workspaceId),
    enabled: !!workspaceId,
    staleTime: 5 * 60_000, // 5 min — insights cache aligned with backend TTL
  })
}

export function useOrganizationReport(workspaceId) {
  return useQuery({
    queryKey: ['org-report', workspaceId],
    queryFn: () => organizationApi.analyze(workspaceId),
    enabled: false, // Only trigger explicitly via refetch()
  })
}

export function useRunAnalysis(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ group_threshold = 0.65, force_refresh = false } = {}) =>
      organizationApi.analyze(workspaceId, { group_threshold, force_refresh }),
    onSuccess: (data) => {
      // Populate the cached report
      qc.setQueryData(['org-report', workspaceId], data)
      qc.invalidateQueries({ queryKey: ['org-insights', workspaceId] })
      qc.invalidateQueries({ queryKey: ['org-groups', workspaceId] })
      qc.invalidateQueries({ queryKey: ['org-duplicates', workspaceId] })
      qc.invalidateQueries({ queryKey: ['org-recommendations', workspaceId] })
    },
  })
}

export function useSemanticGroups(workspaceId, filters = {}) {
  return useQuery({
    queryKey: ['org-groups', workspaceId, filters],
    queryFn: () => organizationApi.groups(workspaceId, filters),
    enabled: !!workspaceId,
    staleTime: 5 * 60_000,
  })
}

export function useDuplicateClusters(workspaceId) {
  return useQuery({
    queryKey: ['org-duplicates', workspaceId],
    queryFn: () => organizationApi.duplicates(workspaceId),
    enabled: !!workspaceId,
    staleTime: 5 * 60_000,
  })
}

export function useRecommendations(workspaceId, filters = {}) {
  return useQuery({
    queryKey: ['org-recommendations', workspaceId, filters],
    queryFn: () => organizationApi.recommendations(workspaceId, filters),
    enabled: !!workspaceId,
    staleTime: 5 * 60_000,
  })
}
