/**
 * useWebSocket — Reconnecting WebSocket hook
 * ==========================================
 * Connects to /ws/events and emits typed events into a callback.
 * Auto-reconnects with exponential backoff on disconnect.
 *
 * Usage:
 *   const { connected, lastEvent } = useWebSocket(onEvent)
 */

import { useEffect, useRef, useCallback, useState } from 'react'

const WS_URL = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/events`
const MAX_BACKOFF_MS = 30_000
const INITIAL_BACKOFF_MS = 1_000

export function useWebSocket(onEvent) {
  const [connected, setConnected] = useState(false)
  const [lastEvent, setLastEvent] = useState(null)
  const wsRef = useRef(null)
  const backoffRef = useRef(INITIAL_BACKOFF_MS)
  const unmountedRef = useRef(false)

  const onEventRef = useRef(onEvent)
  useEffect(() => { onEventRef.current = onEvent }, [onEvent])

  const connect = useCallback(() => {
    if (unmountedRef.current) return
    try {
      const ws = new WebSocket(WS_URL)
      wsRef.current = ws

      ws.onopen = () => {
        if (unmountedRef.current) return
        setConnected(true)
        backoffRef.current = INITIAL_BACKOFF_MS
      }

      ws.onmessage = (e) => {
        if (unmountedRef.current) return
        try {
          const event = JSON.parse(e.data)
          setLastEvent(event)
          onEventRef.current?.(event)
        } catch {}
      }

      ws.onerror = () => {}

      ws.onclose = () => {
        if (unmountedRef.current) return
        setConnected(false)
        // Exponential backoff reconnect
        const delay = Math.min(backoffRef.current, MAX_BACKOFF_MS)
        backoffRef.current = Math.min(delay * 2, MAX_BACKOFF_MS)
        setTimeout(connect, delay)
      }
    } catch {}
  }, [])

  useEffect(() => {
    unmountedRef.current = false
    connect()
    return () => {
      unmountedRef.current = true
      wsRef.current?.close()
    }
  }, [connect])

  return { connected, lastEvent }
}
