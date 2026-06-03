/**
 * AgentActivityFeed — Chronological agent event log
 * ==================================================
 * Shows all recent agent lifecycle events in a scrollable feed.
 * Acts as an audit trail / observability panel.
 */

const TOPIC_CONFIG = {
  'workspace.agent.plan_created':   { icon: '📋', label: 'Plan created',   color: 'var(--color-text-secondary)' },
  'workspace.agent.plan_approved':  { icon: '✓',  label: 'Plan approved',  color: 'var(--color-accent)' },
  'workspace.agent.step_started':   { icon: '▶',  label: 'Step started',   color: '#f59e0b' },
  'workspace.agent.step_completed': { icon: '✓',  label: 'Step done',      color: 'var(--color-success, #10b981)' },
  'workspace.agent.step_failed':    { icon: '✕',  label: 'Step failed',    color: 'var(--color-critical)' },
  'workspace.agent.plan_completed': { icon: '🎉', label: 'Plan complete',  color: 'var(--color-success, #10b981)' },
  'workspace.agent.plan_cancelled': { icon: '—',  label: 'Cancelled',      color: 'var(--color-text-muted)' },
  'workspace.agent.plan_failed':    { icon: '✕',  label: 'Plan failed',    color: 'var(--color-critical)' },
}

function relativeTime(ts) {
  const diff = Date.now() - ts
  if (diff < 3000)  return 'just now'
  if (diff < 60000) return `${Math.floor(diff / 1000)}s ago`
  if (diff < 3600000) return `${Math.floor(diff / 60000)}m ago`
  return `${Math.floor(diff / 3600000)}h ago`
}

export function AgentActivityFeed({ events = [] }) {
  if (events.length === 0) {
    return (
      <div style={{
        display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
        gap: 'var(--space-3)', padding: 'var(--space-8)',
        color: 'var(--color-text-muted)', textAlign: 'center',
      }}>
        <div style={{ fontSize: '2rem', opacity: 0.4 }}>📡</div>
        <div style={{ fontSize: 'var(--text-sm)' }}>Waiting for agent events…</div>
        <div style={{ fontSize: 'var(--text-xs)' }}>Activity will appear here in real-time</div>
      </div>
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 0, overflow: 'auto' }}>
      {events.map((ev, i) => {
        const cfg = TOPIC_CONFIG[ev.topic] ?? { icon: '•', label: ev.topic, color: 'var(--color-text-muted)' }
        const payload = ev.payload ?? {}
        return (
          <div key={i} style={{
            display: 'flex', gap: 'var(--space-3)', alignItems: 'flex-start',
            padding: 'var(--space-3) var(--space-4)',
            borderBottom: '1px solid var(--color-border-subtle)',
            transition: 'background var(--transition-fast)',
            animation: i === 0 ? 'fadeIn 150ms ease' : 'none',
          }}
          onMouseEnter={e => e.currentTarget.style.background = 'var(--color-bg-elevated)'}
          onMouseLeave={e => e.currentTarget.style.background = 'transparent'}
          >
            <span style={{ color: cfg.color, fontSize: '0.85rem', paddingTop: 1, flexShrink: 0 }}>{cfg.icon}</span>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-secondary)', marginBottom: 2 }}>
                {cfg.label}
              </div>
              {payload.goal && (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  &ldquo;{payload.goal.slice(0, 60)}{payload.goal.length > 60 ? '…' : ''}&rdquo;
                </div>
              )}
              {payload.tool_name && (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', fontFamily: 'var(--font-mono)' }}>
                  {payload.tool_name}
                </div>
              )}
              {payload.error && (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-critical)', fontFamily: 'var(--font-mono)' }}>
                  {payload.error.slice(0, 100)}
                </div>
              )}
            </div>
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', flexShrink: 0 }}>
              {relativeTime(ev.ts)}
            </div>
          </div>
        )
      })}
    </div>
  )
}
