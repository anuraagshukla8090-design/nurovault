/**
 * useOnboarding — onboarding state machine
 * ==========================================
 * Manages onboarding step navigation, skip, and completion.
 *
 * State sources:
 *   - localStorage ('neuronvault.onboarding.v1') for instant read on boot
 *   - Backend /api/v1/onboarding for persistence across reinstalls
 *
 * The localStorage value is the source of truth for route guards (to avoid
 * a network round-trip on every app boot). The backend is synced on step
 * navigation and on completion.
 */

import { useCallback, useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client.js'

const STORAGE_KEY = 'neuronvault.onboarding.v1'
const TOTAL_STEPS = 6

// ── API calls ─────────────────────────────────────────────────────────────────

const onboardingApi = {
  status:   ()     => api.get('/onboarding/status'),
  step:     (step) => api.post('/onboarding/step', { step }),
  complete: (body) => api.post('/onboarding/complete', body),
  reset:    ()     => api.post('/onboarding/reset', {}),
  demo:     ()     => api.get('/onboarding/demo-workspace'),
}

// ── Local storage helpers ─────────────────────────────────────────────────────

function readLocalState() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) return JSON.parse(raw)
  } catch {}
  return { completed: false, step: 1 }
}

function writeLocalState(patch) {
  try {
    const current = readLocalState()
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...current, ...patch }))
  } catch {}
}

// ── Main hook ─────────────────────────────────────────────────────────────────

/**
 * @returns {{
 *   step: number,
 *   totalSteps: number,
 *   isCompleted: boolean,
 *   isLoading: boolean,
 *   workspaceId: string|null,
 *   goNext: () => void,
 *   goBack: () => void,
 *   setStep: (n: number) => void,
 *   skip: () => void,
 *   complete: (workspaceId?: string) => Promise<void>,
 *   reset: () => Promise<void>,
 * }}
 */
export function useOnboarding() {
  const qc = useQueryClient()
  const [localState, setLocalState] = useState(readLocalState)

  // Sync from backend on mount
  const statusQuery = useQuery({
    queryKey: ['onboarding', 'status'],
    queryFn: onboardingApi.status,
    staleTime: Infinity,
    throwOnError: false,
  })

  // Once backend responds, reconcile with local state
  useEffect(() => {
    if (statusQuery.data) {
      const { completed, current_step, workspace_id } = statusQuery.data
      if (completed && !localState.completed) {
        const next = { completed: true, step: TOTAL_STEPS, workspaceId: workspace_id }
        setLocalState(next)
        writeLocalState(next)
      }
    }
  }, [statusQuery.data])

  // Step mutations
  const stepMutation = useMutation({
    mutationFn: (step) => onboardingApi.step(step),
  })

  const completeMutation = useMutation({
    mutationFn: (body) => onboardingApi.complete(body),
    onSuccess: (data) => {
      const next = { completed: true, step: TOTAL_STEPS, workspaceId: data.workspace_id }
      setLocalState(next)
      writeLocalState(next)
      qc.invalidateQueries({ queryKey: ['onboarding'] })
    },
  })

  const resetMutation = useMutation({
    mutationFn: onboardingApi.reset,
    onSuccess: () => {
      const next = { completed: false, step: 1, workspaceId: null }
      setLocalState(next)
      writeLocalState(next)
      qc.invalidateQueries({ queryKey: ['onboarding'] })
    },
  })

  // Step navigation
  const setStep = useCallback((n) => {
    const step = Math.max(1, Math.min(TOTAL_STEPS, n))
    setLocalState(s => ({ ...s, step }))
    writeLocalState({ step })
    stepMutation.mutate(step)
  }, [])

  const goNext = useCallback(() => {
    setStep(localState.step + 1)
  }, [localState.step, setStep])

  const goBack = useCallback(() => {
    setStep(Math.max(1, localState.step - 1))
  }, [localState.step, setStep])

  const skip = useCallback(() => {
    completeMutation.mutate({ skipped: true, workspace_id: null })
  }, [])

  const complete = useCallback(async (workspaceId = null) => {
    await completeMutation.mutateAsync({ workspace_id: workspaceId, skipped: false })
  }, [])

  const reset = useCallback(async () => {
    await resetMutation.mutateAsync()
  }, [])

  return {
    step: localState.step,
    totalSteps: TOTAL_STEPS,
    isCompleted: localState.completed,
    isLoading: statusQuery.isLoading,
    workspaceId: localState.workspaceId ?? statusQuery.data?.workspace_id ?? null,
    goNext,
    goBack,
    setStep,
    skip,
    complete,
    reset,
  }
}

/** One-shot: check if onboarding is completed from localStorage (no network). */
export function isOnboardingCompleted() {
  return readLocalState().completed === true
}

/** Hook for the demo workspace suggestion. */
export function useDemoWorkspace() {
  return useQuery({
    queryKey: ['onboarding', 'demo-workspace'],
    queryFn: onboardingApi.demo,
    staleTime: Infinity,
  })
}
