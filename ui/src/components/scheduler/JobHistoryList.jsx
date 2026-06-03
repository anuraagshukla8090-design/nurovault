/**
 * JobHistoryList — Compact job run history feed
 */

const STATUS_COLORS = {
  completed:        'var(--color-success, #10b981)',
  failed:           'var(--color-critical)',
  skipped:          'var(--color-text-muted)',
  pending_approval: 'var(--color-accent)',
  executing:        '#f59e0b',
  cancelled:        'var(--color-text-muted)',
  approved:         'var(--color-accent)',
}

const TRIGGER_ICONS = {
  schedule: '🕐', event: '⚡', manual: '👆', proactive: '🤖',
}

function relativeTime(isoStr) {
  if (!isoStr) return ''
  const diff = Date.now() - new Date(isoStr).getTime()
  if (diff < 60000)   return 'just now'
  if (diff < 3600000) return `${Math.floor(diff / 60000)}m ago`
  if (diff < 86400000) return `${Math.floor(diff / 3600000)}h ago`
  return `${Math.floor(diff / 86400000)}d ago`
}

export function JobHistoryList({ runs = [], isLoading }) {
  if (isLoading) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', padding: 'var(--space-4)' }}>
        {[1,2,3].map(i => (
          <div key={i} style={{ height: 48, borderRadius: 'var(--radius-md)', background: 'var(--color-bg-elevated)', animation: 'pulse 1.5s ease infinite' }} />
        ))}
      </div>
    )
  }

  if (runs.length === 0) {
    return (
      <div style={{ padding: 'var(--space-6)', textAlign: 'center', color: 'var(--color-text-muted)', fontSize: 'var(--text-sm)' }}>
        <div style={{ fontSize: '1.5rem', marginBottom: 'var(--space-2)', opacity: 0.5 }}>📋</div>
        No runs yet. Trigger a job or wait for the schedule to fire.
      </div>
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column' }}>
      {runs.map(run => (
        <div key={run.run_id} style={{
          display: 'flex', alignItems: 'center', gap: 'var(--space-3)',
          padding: 'var(--space-3) var(--space-4)',
          borderBottom: '1px solid var(--color-border-subtle)',
        }}>
          <span style={{ fontSize: '0.9rem', flexShrink: 0 }}>{TRIGGER_ICONS[run.trigger_type] ?? '•'}</span>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
              <span style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: STATUS_COLORS[run.status] ?? 'var(--color-text-muted)' }}>
                {run.status}
              </span>
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>{run.trigger_type}</span>
              {run.affected_file_count > 0 && (
                <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                  · {run.affected_file_count} files
                </span>
              )}
            </div>
            {run.error && (
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-critical)', fontFamily: 'var(--font-mono)', marginTop: 2 }}>
                {run.error.slice(0, 80)}
              </div>
            )}
          </div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', flexShrink: 0 }}>
            {relativeTime(run.started_at)}
          </div>
        </div>
      ))}
    </div>
  )
}
