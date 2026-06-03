/**
 * useHealthCheck — polled /system/health hook
 * ============================================
 * Polls the backend health endpoint at a regular interval.
 * Used by AppShell (status dot) and SettingsView (Diagnostics tab).
 *
 * Interval:
 *   Tauri desktop: every 30 seconds
 *   Browser dev:   every 60 seconds
 *
 * Returns:
 *   { healthy, degraded, status, uptime, diagnostics, lastCheck, isLoading }
 */

import { useQuery } from '@tanstack/react-query'
import { systemApi } from '../api/endpoints.js'
import { isTauri } from '../lib/tauri.js'

const POLL_INTERVAL_TAURI   = 30_000   // 30 s
const POLL_INTERVAL_BROWSER = 60_000   // 60 s

export function useHealthCheck() {
  const interval = isTauri() ? POLL_INTERVAL_TAURI : POLL_INTERVAL_BROWSER

  const query = useQuery({
    queryKey: ['system', 'health'],
    queryFn: () => systemApi.health(),
    refetchInterval: interval,
    refetchIntervalInBackground: true,
    retry: 2,
    retryDelay: 2000,
    // Never throw on error — we surface the error state ourselves
    throwOnError: false,
  })

  const data = query.data ?? null
  const healthy  = !query.isError && data?.status === 'healthy'
  const degraded = !query.isError && data?.status === 'degraded'
  const offline  = query.isError || (!query.isLoading && !data)

  return {
    /** True when backend reports "healthy" status */
    healthy,
    /** True when backend reports "degraded" (DB issue etc.) */
    degraded,
    /** True when the backend cannot be reached at all */
    offline,
    /** Raw status string from backend ("healthy" | "degraded" | null) */
    status: data?.status ?? (offline ? 'offline' : 'unknown'),
    /** Uptime in seconds */
    uptime: data?.uptime_seconds ?? 0,
    /** Full diagnostics object from /system/health */
    diagnostics: data ?? null,
    /** ISO timestamp of last successful check */
    lastCheck: query.dataUpdatedAt ? new Date(query.dataUpdatedAt).toLocaleTimeString() : null,
    /** True while the first fetch is in-flight */
    isLoading: query.isLoading,
    /** Error object if fetch failed */
    error: query.error,
    /** Trigger a manual re-check */
    refetch: query.refetch,
  }
}
