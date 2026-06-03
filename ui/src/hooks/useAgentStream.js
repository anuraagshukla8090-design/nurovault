/**
 * useAgentStream — Live WebSocket event filter for agent execution
 * ================================================================
 * Subscribes to workspace.agent.* events from the global WebSocket
 * and maintains local per-step state for the current plan.
 *
 * Returns live step states that update the StepTimeline in real-time
 * without polling — event-driven UX.
 *
 * Usage:
 *   const { stepStates, planLiveStatus, lastEvent } = useAgentStream(planId)
 */

import { useState, useEffect, useCallback, useRef } from 'react'
import { useWebSocket } from './useWebSocket.js'

const AGENT_TOPICS = [
  'workspace.agent.plan_created',
  'workspace.agent.plan_approved',
  'workspace.agent.step_started',
  'workspace.agent.step_completed',
  'workspace.agent.step_failed',
  'workspace.agent.plan_completed',
  'workspace.agent.plan_cancelled',
  'workspace.agent.plan_failed',
]

/**
 * @param {string|null} planId  — Only track events for this plan_id (pass null to track all)
 * @param {Function}    onEvent — Optional callback for every agent event
 */
export function useAgentStream(planId = null, onEvent = null) {
  // stepId → { status, undo_id, affected_file_count, started_at, completed_at, error }
  const [stepStates, setStepStates] = useState({})
  const [planLiveStatus, setPlanLiveStatus] = useState(null)
  const [lastEvent, setLastEvent] = useState(null)
  const [activityLog, setActivityLog] = useState([])

  const onEventRef = useRef(onEvent)
  useEffect(() => { onEventRef.current = onEvent }, [onEvent])

  const planIdRef = useRef(planId)
  useEffect(() => {
    planIdRef.current = planId
    // Reset step states when plan changes
    setStepStates({})
    setPlanLiveStatus(null)
  }, [planId])

  const handleWsEvent = useCallback((event) => {
    const topic = event?.event_type ?? event?.topic ?? event?.type ?? ''
    if (!AGENT_TOPICS.includes(topic)) return

    const payload = event?.payload ?? event
    // Only process events for the tracked plan (if one is specified)
    if (planIdRef.current && payload?.plan_id && payload.plan_id !== planIdRef.current) return

    setLastEvent({ topic, payload, ts: Date.now() })
    setActivityLog(prev => [{ topic, payload, ts: Date.now() }, ...prev].slice(0, 100))
    onEventRef.current?.({ topic, payload })

    switch (topic) {
      case 'workspace.agent.step_started':
        setStepStates(prev => ({
          ...prev,
          [payload.step_id]: {
            ...prev[payload.step_id],
            status: 'running',
            tool_name: payload.tool_name,
            started_at: Date.now(),
          },
        }))
        setPlanLiveStatus('executing')
        break

      case 'workspace.agent.step_completed':
        setStepStates(prev => ({
          ...prev,
          [payload.step_id]: {
            ...prev[payload.step_id],
            status: 'completed',
            undo_id: payload.undo_id,
            affected_file_count: payload.affected_file_count ?? 0,
            completed_at: Date.now(),
          },
        }))
        break

      case 'workspace.agent.step_failed':
        setStepStates(prev => ({
          ...prev,
          [payload.step_id]: {
            ...prev[payload.step_id],
            status: 'failed',
            error: payload.error,
            completed_at: Date.now(),
          },
        }))
        break

      case 'workspace.agent.plan_completed':
        setPlanLiveStatus('completed')
        break

      case 'workspace.agent.plan_cancelled':
        setPlanLiveStatus('cancelled')
        break

      case 'workspace.agent.plan_failed':
        setPlanLiveStatus('failed')
        break

      case 'workspace.agent.plan_approved':
        setPlanLiveStatus('approved')
        break

      default:
        break
    }
  }, [])

  const { connected } = useWebSocket(handleWsEvent)

  const resetStream = useCallback(() => {
    setStepStates({})
    setPlanLiveStatus(null)
    setLastEvent(null)
  }, [])

  return { stepStates, planLiveStatus, lastEvent, activityLog, connected, resetStream }
}
