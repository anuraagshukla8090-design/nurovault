/**
 * Workspace hooks — TanStack Query wrappers
 */

import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { workspacesApi } from '../api/endpoints.js'

export function useWorkspaces(limit = 50) {
  return useQuery({
    queryKey: ['workspaces', limit],
    queryFn: () => workspacesApi.list(limit),
    staleTime: 30_000,
  })
}

export function useWorkspace(workspaceId) {
  return useQuery({
    queryKey: ['workspace', workspaceId],
    queryFn: () => workspacesApi.get(workspaceId),
    enabled: !!workspaceId,
    staleTime: 30_000,
  })
}

export function useCreateWorkspace() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data) => workspacesApi.create(data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['workspaces'] }),
  })
}

export function useScanWorkspace(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => workspacesApi.scan(workspaceId),
    onSuccess: () => {
      // Invalidate file list so count updates in UI
      qc.invalidateQueries({ queryKey: ['workspace-files', workspaceId] })
    },
  })
}
