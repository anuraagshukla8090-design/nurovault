/**
 * MonitoringRuleCard — Displays a workspace monitoring rule
 */

const CONDITION_ICONS = {
  duplicate_count: '🔄', file_pattern: '🔍', folder_size_mb: '💾', age_threshold: '⏰',
}

const ACTION_STYLES = {
  notify:     { label: 'Notify only',       color: 'var(--color-accent)' },
  suggest:    { label: 'Create suggestion',  color: 'var(--color-success, #10b981)' },
  create_job: { label: 'Create job',         color: '#f59e0b' },
}

export function MonitoringRuleCard({ rule, onDelete }) {
  const icon = CONDITION_ICONS[rule.condition_type] ?? '📊'
  const action = ACTION_STYLES[rule.action] ?? { label: rule.action, color: 'var(--color-text-muted)' }
  const paramSummary = Object.entries(rule.condition_params || {})
    .map(([k, v]) => `${k}: ${v}`).join(', ')

  return (
    <div style={{
      background: 'var(--color-bg-surface)',
      border: '1px solid var(--color-border-subtle)',
      borderRadius: 'var(--radius-lg)',
      padding: 'var(--space-4)',
    }}>
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 'var(--space-3)' }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 'var(--space-1)', flexWrap: 'wrap' }}>
            <span>{icon}</span>
            <span style={{ fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
              {rule.name}
            </span>
            <span style={{
              padding: '1px 8px', borderRadius: 'var(--radius-full)',
              fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)',
              color: action.color, background: `${action.color}18`,
              border: `1px solid ${action.color}40`,
            }}>{action.label}</span>
          </div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
            {rule.condition_type}{paramSummary ? ` · ${paramSummary}` : ''}
          </div>
        </div>
        <button className="btn btn-ghost btn-sm" onClick={() => onDelete(rule.rule_id)}
          style={{ fontSize: 'var(--text-xs)', color: 'var(--color-critical)', flexShrink: 0 }}>✕</button>
      </div>

      {(rule.last_triggered_at || rule.trigger_count > 0) && (
        <div style={{
          marginTop: 'var(--space-3)', paddingTop: 'var(--space-2)',
          borderTop: '1px solid var(--color-border-subtle)',
          display: 'flex', gap: 'var(--space-4)',
          fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)',
        }}>
          <span>Triggered {rule.trigger_count}×</span>
          {rule.last_triggered_at && (
            <span>Last: {new Date(rule.last_triggered_at).toLocaleDateString()}</span>
          )}
        </div>
      )}
    </div>
  )
}
