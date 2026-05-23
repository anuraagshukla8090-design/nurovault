/**
 * Rename workflow hooks — TanStack Query wrappers
 */

import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { renameApi, fileNodesApi } from '../api/endpoints.js'

export function useWorkspaceFiles(workspaceId) {
  return useQuery({
    queryKey: ['workspace-files', workspaceId],
    queryFn: () => fileNodesApi.list(workspaceId),
    enabled: !!workspaceId,
    staleTime: 60_000,
  })
}

export function useGroupedSuggestions(workspaceId, { min_confidence = 0.5, max_files = 50 } = {}) {
  return useQuery({
    queryKey: ['rename-suggestions', workspaceId, min_confidence, max_files],
    queryFn: () => renameApi.groupedSuggestions(workspaceId, { min_confidence, max_files }),
    enabled: !!workspaceId,
    staleTime: 2 * 60_000,
  })
}

export function useRenameSession(workspaceId, sessionId) {
  return useQuery({
    queryKey: ['rename-session', sessionId],
    queryFn: () => renameApi.getSession(workspaceId, sessionId),
    enabled: !!workspaceId && !!sessionId,
    staleTime: 0, // Session state is always fresh
    refetchInterval: false,
  })
}

export function useCreateRenameSession(workspaceId) {
  return useMutation({
    mutationFn: ({ file_ids, min_confidence }) =>
      renameApi.createSession(workspaceId, { file_ids, min_confidence }),
  })
}

export function usePreviewRenameSession(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (sessionId) => renameApi.preview(workspaceId, sessionId),
    onSuccess: (data, sessionId) => {
      qc.setQueryData(['rename-session', sessionId], data.session)
    },
  })
}

export function useCommitRenameSession(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ sessionId, operationIds }) =>
      renameApi.commit(workspaceId, sessionId, operationIds),
    onSuccess: (_data, { sessionId }) => {
      qc.invalidateQueries({ queryKey: ['rename-session', sessionId] })
      qc.invalidateQueries({ queryKey: ['rename-history', workspaceId] })
      qc.invalidateQueries({ queryKey: ['workspace-files', workspaceId] })
    },
  })
}

export function useAbandonRenameSession(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (sessionId) => renameApi.abandon(workspaceId, sessionId),
    onSuccess: (_data, sessionId) => {
      qc.removeQueries({ queryKey: ['rename-session', sessionId] })
    },
  })
}

export function useRenameHistory(workspaceId, filters = {}, { enabled = true } = {}) {
  return useQuery({
    queryKey: ['rename-history', workspaceId, filters],
    queryFn: () => renameApi.history(workspaceId, filters),
    enabled: !!workspaceId && enabled,
    staleTime: 30_000,
  })
}

export function useUndoRename(workspaceId) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (recordId) => renameApi.undo(workspaceId, recordId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['rename-history', workspaceId] })
      qc.invalidateQueries({ queryKey: ['workspace-files', workspaceId] })
    },
  })
}
