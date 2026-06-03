/**
 * ProactiveSuggestions — Feed of pattern-based workspace suggestions
 * ==================================================================
 * Accept → creates ScheduledJob. Dismiss → hides without action.
 */

export function ProactiveSuggestions({ suggestions = [], onAccept, onDismiss, isLoading }) {
  if (isLoading) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)', padding: 'var(--space-4)' }}>
        {[1,2].map(i => (
          <div key={i} style={{ height: 80, borderRadius: 'var(--radius-lg)', background: 'var(--color-bg-elevated)', animation: 'pulse 1.5s ease infinite' }} />
        ))}
      </div>
    )
  }

  if (suggestions.length === 0) {
    return (
      <div style={{ padding: 'var(--space-6)', textAlign: 'center', color: 'var(--color-text-muted)', fontSize: 'var(--text-sm)' }}>
        <div style={{ fontSize: '1.5rem', marginBottom: 'var(--space-2)', opacity: 0.5 }}>🤖</div>
        No suggestions right now. The agent surfaces ideas as it learns your workspace patterns.
      </div>
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
      {suggestions.map(s => (
        <div key={s.suggestion_id} style={{
          background: 'var(--color-bg-surface)',
          border: '1px solid var(--color-border-subtle)',
          borderRadius: 'var(--radius-lg)',
          padding: 'var(--space-4)',
          animation: 'fadeIn 200ms ease',
        }}>
          <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 'var(--space-3)', marginBottom: 'var(--space-2)' }}>
            <div>
              <div style={{ fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', marginBottom: 4 }}>
                🤖 {s.title}
              </div>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>{s.description}</div>
            </div>
            <div style={{
              flexShrink: 0, padding: '2px 8px', borderRadius: 'var(--radius-full)',
              fontSize: 'var(--text-xs)', background: 'var(--color-bg-elevated)',
              color: 'var(--color-text-muted)',
            }}>{Math.round(s.confidence * 100)}% confidence</div>
          </div>

          {s.evidence_detail && (
            <div style={{
              padding: 'var(--space-2) var(--space-3)', background: 'var(--color-bg-base)',
              borderRadius: 'var(--radius-sm)', fontSize: 'var(--text-xs)',
              color: 'var(--color-text-muted)', fontFamily: 'var(--font-mono)',
              marginBottom: 'var(--space-3)',
            }}>
              {s.evidence_detail}
              {s.evidence_size_mb > 0 && ` · ${s.evidence_size_mb.toFixed(1)} MB`}
            </div>
          )}

          <div style={{ marginBottom: 'var(--space-3)', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
            Goal: <em style={{ color: 'var(--color-text-secondary)' }}>&ldquo;{s.goal}&rdquo;</em>
          </div>

          <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
            <button className="btn btn-primary btn-sm" onClick={() => onAccept(s)}
              style={{ fontSize: 'var(--text-xs)' }}>
              ✓ Create Schedule
            </button>
            <button className="btn btn-ghost btn-sm" onClick={() => onDismiss(s.suggestion_id)}
              style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              Dismiss
            </button>
          </div>
        </div>
      ))}
    </div>
  )
}
