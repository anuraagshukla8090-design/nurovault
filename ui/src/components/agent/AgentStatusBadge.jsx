/**
 * AgentStatusBadge — Status pill for plan and step states
 */

const STATUS_CONFIG = {
  draft:      { label: 'Draft',      color: 'var(--color-text-muted)',   bg: 'var(--color-bg-elevated)',     icon: '○' },
  approved:   { label: 'Approved',   color: 'var(--color-accent)',        bg: 'var(--color-accent-glow)',     icon: '✓' },
  executing:  { label: 'Executing',  color: '#f59e0b',                    bg: 'rgba(245,158,11,0.12)',         icon: '▶' },
  completed:  { label: 'Completed',  color: 'var(--color-success)',       bg: 'rgba(16,185,129,0.12)',         icon: '✓' },
  cancelled:  { label: 'Cancelled',  color: 'var(--color-text-muted)',   bg: 'var(--color-bg-elevated)',     icon: '✕' },
  failed:     { label: 'Failed',     color: 'var(--color-critical)',      bg: 'var(--color-critical-dim)',    icon: '✕' },
  // step-level
  pending:    { label: 'Pending',    color: 'var(--color-text-muted)',   bg: 'var(--color-bg-elevated)',     icon: '○' },
  running:    { label: 'Running',    color: '#f59e0b',                    bg: 'rgba(245,158,11,0.12)',         icon: '▶' },
  skipped:    { label: 'Skipped',    color: 'var(--color-text-muted)',   bg: 'var(--color-bg-elevated)',     icon: '—' },
}

export function AgentStatusBadge({ status, size = 'sm' }) {
  const cfg = STATUS_CONFIG[status?.toLowerCase()] ?? STATUS_CONFIG.draft
  const isAnimating = status === 'executing' || status === 'running'
  const fontSize = size === 'xs' ? 'var(--text-xs)' : 'var(--text-xs)'
  const px = size === 'xs' ? '6px 10px' : '4px 10px'

  return (
    <span style={{
      display: 'inline-flex', alignItems: 'center', gap: 5,
      padding: px,
      borderRadius: 'var(--radius-full)',
      fontSize,
      fontWeight: 'var(--weight-semibold)',
      color: cfg.color,
      background: cfg.bg,
      border: `1px solid ${cfg.color}33`,
      letterSpacing: '0.03em',
      whiteSpace: 'nowrap',
    }}>
      <span style={{
        display: 'inline-block',
        animation: isAnimating ? 'pulse 1.2s ease infinite' : 'none',
      }}>{cfg.icon}</span>
      {cfg.label}
    </span>
  )
}
