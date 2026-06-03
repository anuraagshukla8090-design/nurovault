/**
 * PlanHistoryList — Paginated list of past plans
 * ===============================================
 * Session browser: shows all plans for the workspace.
 * Click a plan row to select it for detail view.
 */

import { AgentStatusBadge } from './AgentStatusBadge.jsx'

function planAge(isoStr) {
  if (!isoStr) return ''
  const diff = Date.now() - new Date(isoStr).getTime()
  if (diff < 60000)   return 'just now'
  if (diff < 3600000) return `${Math.floor(diff / 60000)}m ago`
  if (diff < 86400000) return `${Math.floor(diff / 3600000)}h ago`
  return `${Math.floor(diff / 86400000)}d ago`
}

export function PlanHistoryList({ plans = [], selectedPlanId, onSelect, isLoading }) {
  if (isLoading) {
    return (
      <div style={{ padding: 'var(--space-4)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
        {[1, 2, 3].map(i => (
          <div key={i} style={{
            height: 56, borderRadius: 'var(--radius-md)',
            background: 'var(--color-bg-elevated)',
            animation: 'pulse 1.5s ease infinite',
          }} />
        ))}
      </div>
    )
  }

  if (plans.length === 0) {
    return (
      <div style={{
        padding: 'var(--space-6)', textAlign: 'center',
        color: 'var(--color-text-muted)', fontSize: 'var(--text-sm)',
      }}>
        <div style={{ fontSize: '1.5rem', marginBottom: 'var(--space-2)', opacity: 0.5 }}>📋</div>
        No plans yet.
        <div style={{ fontSize: 'var(--text-xs)', marginTop: 'var(--space-1)' }}>Type a goal above to create your first plan.</div>
      </div>
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 0, overflow: 'auto' }}>
      {plans.map(plan => {
        const isSelected = plan.plan_id === selectedPlanId
        return (
          <button
            key={plan.plan_id}
            id={`plan-item-${plan.plan_id}`}
            onClick={() => onSelect(plan.plan_id)}
            style={{
              width: '100%', textAlign: 'left',
              padding: 'var(--space-3) var(--space-4)',
              borderBottom: '1px solid var(--color-border-subtle)',
              background: isSelected ? 'var(--color-accent-glow)' : 'transparent',
              borderLeft: isSelected ? `3px solid var(--color-accent)` : '3px solid transparent',
              cursor: 'pointer',
              transition: 'all var(--transition-fast)',
            }}
            onMouseEnter={e => { if (!isSelected) e.currentTarget.style.background = 'var(--color-bg-elevated)' }}
            onMouseLeave={e => { if (!isSelected) e.currentTarget.style.background = 'transparent' }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
              <AgentStatusBadge status={plan.status} size="xs" />
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                {planAge(plan.created_at)}
              </span>
            </div>
            <div style={{
              fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)',
              color: isSelected ? 'var(--color-accent)' : 'var(--color-text-primary)',
              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}>
              {plan.goal}
            </div>
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
              {plan.step_count} steps
            </div>
          </button>
        )
      })}
    </div>
  )
}
