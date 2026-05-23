/**
 * LiveEventFeed — WebSocket event overlay component
 * ==================================================
 * Shows the last N events received from the backend event bus.
 * Displays file names, human-readable labels, and color-coded by category.
 * Events shown in reverse-chronological order.
 */

import { useState, useCallback } from 'react'
import { useWebSocket } from '../hooks/useWebSocket.js'

// Map event_type → { icon, label, color }
const EVENT_STYLES = {
  'file.indexed':                              { icon: '📄', color: 'var(--color-accent)',      label: 'indexed' },
  'file.embedded':                             { icon: '🧠', color: 'var(--color-accent)',      label: 'embedded' },
  'file.discovered':                           { icon: '🔎', color: 'var(--color-low)',         label: 'discovered' },
  'file.created':                              { icon: '➕', color: 'var(--color-low)',         label: 'file added' },
  'file.modified':                             { icon: '✏️', color: 'var(--color-low)',         label: 'file changed' },
  'file.deleted':                              { icon: '🗑️', color: 'var(--color-text-muted)',  label: 'file deleted' },
  'rename.session.created':                    { icon: '✏️', color: 'var(--color-medium)',      label: 'session created' },
  'rename.session.committed':                  { icon: '✅', color: 'var(--color-success)',     label: 'rename committed' },
  'rename.session.abandoned':                  { icon: '❌', color: 'var(--color-text-muted)',  label: 'abandoned' },
  'workspace.organization.analysis_started':   { icon: '🔍', color: 'var(--color-medium)',      label: 'analysis started' },
  'workspace.organization.analysis_complete':  { icon: '📊', color: 'var(--color-success)',     label: 'analysis done' },
  'workspace.organization.analysis_failed':    { icon: '⚠️', color: 'var(--color-critical)',    label: 'analysis failed' },
  'workspace.organization.duplicate_detected': { icon: '🔴', color: 'var(--color-critical)',    label: 'duplicates found' },
  'workspace.organization.recommendation_generated': { icon: '💡', color: 'var(--color-low)', label: 'recommendation' },
  // Background cognition events
  'workspace.cognition.scheduled':             { icon: '⏱', color: '#64748b',                  label: 'cognition pending' },
  'workspace.cognition.started':               { icon: '🔄', color: 'var(--color-medium)',      label: 'background analysis' },
  'workspace.cognition.completed':             { icon: '✨', color: 'var(--color-success)',     label: 'workspace updated' },
  'workspace.cognition.skipped':               { icon: '⏭',  color: 'var(--color-text-muted)', label: 'cognition skipped' },
  'workspace.cognition.failed':                { icon: '❌', color: 'var(--color-critical)',    label: 'cognition failed' },
}

function buildEventEntry(event) {
  if (!event) return null
  const type = event.event_type ?? event.type ?? 'event'
  const style = EVENT_STYLES[type] ?? { icon: '•', color: 'var(--color-text-muted)', label: type.replace(/\./g, ' ') }

  // Extract a contextual name from the event payload
  const data = event.data ?? event
  const contextName =
    data?.file_name ??
    data?.path?.split(/[\\\/]/).pop() ??
    data?.workspace_name ??
    null

  // For cognition completed, show health score inline
  const extraInfo = type === 'workspace.cognition.completed' && data?.health_score != null
    ? ` · health ${Math.round(data.health_score * 100)}%`
    : null

  const ts = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })

  return {
    id: Date.now() + Math.random(),
    icon: style.icon,
    color: style.color,
    label: style.label,
    contextName,
    extraInfo,
    ts,
  }
}

export function LiveEventFeed({ maxEvents = 8 }) {
  const [events, setEvents] = useState([])

  const onEvent = useCallback((event) => {
    const entry = buildEventEntry(event)
    if (!entry) return
    setEvents(prev => [entry, ...prev].slice(0, maxEvents))
  }, [maxEvents])

  const { connected } = useWebSocket(onEvent)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)' }}>
      <div style={{
        display: 'flex', alignItems: 'center', gap: 'var(--space-2)',
        marginBottom: 'var(--space-2)',
      }}>
        <div style={{
          width: 7, height: 7, borderRadius: '50%',
          background: connected ? 'var(--color-success)' : 'var(--color-text-muted)',
          animation: connected ? 'pulse 2s ease infinite' : 'none',
          flexShrink: 0,
        }} />
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
          {connected ? 'Live' : 'Reconnecting…'}
        </span>
      </div>

      {events.length === 0 ? (
        <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', fontStyle: 'italic' }}>
          Waiting for events…
        </p>
      ) : (
        events.map(e => (
          <div key={e.id} className="fade-in" style={{
            display: 'flex', alignItems: 'center', gap: 'var(--space-2)',
            padding: 'var(--space-1) var(--space-2)',
            borderRadius: 'var(--radius-sm)',
            background: 'var(--color-bg-elevated)',
          }}>
            <span style={{ fontSize: '0.875rem', flexShrink: 0 }}>{e.icon}</span>
            <span style={{
              flex: 1, fontSize: 'var(--text-xs)', color: e.color,
              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}>
              {e.label}
              {e.contextName && (
                <span style={{ color: 'var(--color-text-secondary)' }}> · {e.contextName}</span>
              )}
              {e.extraInfo && (
                <span style={{ color: 'var(--color-text-muted)' }}>{e.extraInfo}</span>
              )}
            </span>
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', flexShrink: 0 }}>
              {e.ts}
            </span>
          </div>
        ))
      )}
    </div>
  )
}
