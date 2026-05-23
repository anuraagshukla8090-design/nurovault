/**
 * Shared UI components — atomic building blocks
 * All purely presentational, no data fetching.
 */

import React from 'react'

// ── Priority Badge ─────────────────────────────────────────────────────────

const PRIORITY_COLORS = {
  critical: { bg: 'var(--color-critical-dim)', text: 'var(--color-critical)', label: 'Critical' },
  high:     { bg: 'var(--color-high-dim)',      text: 'var(--color-high)',      label: 'High' },
  medium:   { bg: 'var(--color-medium-dim)',    text: 'var(--color-medium)',    label: 'Medium' },
  low:      { bg: 'var(--color-low-dim)',        text: 'var(--color-low)',        label: 'Low' },
}

export function PriorityBadge({ priority }) {
  const p = priority?.toLowerCase()
  const c = PRIORITY_COLORS[p] ?? PRIORITY_COLORS.low
  return (
    <span style={{
      display: 'inline-flex', alignItems: 'center',
      padding: '2px 8px', borderRadius: 'var(--radius-full)',
      fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)',
      background: c.bg, color: c.text,
      textTransform: 'uppercase', letterSpacing: '0.04em',
    }}>
      {c.label}
    </span>
  )
}

// ── Confidence Tier ────────────────────────────────────────────────────────

const TIER_COLORS = {
  strong: { bg: 'var(--color-success-dim)', text: 'var(--color-success)' },
  good:   { bg: 'var(--color-low-dim)',      text: 'var(--color-low)' },
  fair:   { bg: 'var(--color-medium-dim)',   text: 'var(--color-medium)' },
  weak:   { bg: 'var(--color-bg-overlay)',   text: 'var(--color-text-muted)' },
}

export function ConfidenceTier({ tier, score }) {
  const t = tier?.toLowerCase()
  const c = TIER_COLORS[t] ?? TIER_COLORS.weak
  return (
    <span style={{
      display: 'inline-flex', alignItems: 'center', gap: '4px',
      padding: '2px 8px', borderRadius: 'var(--radius-full)',
      fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)',
      background: c.bg, color: c.text,
    }}>
      {tier}
      {score != null && (
        <span style={{ opacity: 0.75 }}>{(score * 100).toFixed(0)}%</span>
      )}
    </span>
  )
}

// ── Health Tier Chip ───────────────────────────────────────────────────────

const HEALTH_COLORS = {
  excellent: 'var(--color-health-excellent)',
  good:      'var(--color-health-good)',
  fair:      'var(--color-health-fair)',
  poor:      'var(--color-health-poor)',
}

export function HealthTierChip({ tier }) {
  const color = HEALTH_COLORS[tier?.toLowerCase()] ?? 'var(--color-text-muted)'
  return (
    <span style={{
      color, fontWeight: 'var(--weight-semibold)',
      fontSize: 'var(--text-sm)', textTransform: 'capitalize',
    }}>
      {tier}
    </span>
  )
}

// ── Empty State ────────────────────────────────────────────────────────────

export function EmptyState({ icon = '🔍', title, description, action }) {
  return (
    <div style={{
      display: 'flex', flexDirection: 'column', alignItems: 'center',
      justifyContent: 'center', padding: 'var(--space-16)',
      textAlign: 'center', gap: 'var(--space-4)',
    }}>
      <span style={{ fontSize: '2.5rem', lineHeight: 1 }}>{icon}</span>
      <div>
        <h3 style={{ marginBottom: 'var(--space-2)' }}>{title}</h3>
        {description && (
          <p style={{ maxWidth: '360px', color: 'var(--color-text-muted)', fontSize: 'var(--text-sm)' }}>
            {description}
          </p>
        )}
      </div>
      {action}
    </div>
  )
}

// ── Loading Spinner ────────────────────────────────────────────────────────

export function Spinner({ size = 20, label = 'Loading…' }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', color: 'var(--color-text-muted)' }}>
      <div className="spinner" style={{ width: size, height: size }} aria-hidden />
      {label && <span style={{ fontSize: 'var(--text-sm)' }}>{label}</span>}
    </div>
  )
}

// ── Sub-score Bar ──────────────────────────────────────────────────────────

export function SubScoreBar({ label, score, color }) {
  const pct = Math.round((score ?? 0) * 100)
  const barColor = color ?? 'var(--color-accent)'
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>{label}</span>
        <span style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: barColor }}>
          {pct}%
        </span>
      </div>
      <div style={{
        height: '4px', borderRadius: 'var(--radius-full)',
        background: 'var(--color-bg-overlay)', overflow: 'hidden',
      }}>
        <div style={{
          width: `${pct}%`, height: '100%',
          background: barColor, borderRadius: 'var(--radius-full)',
          transition: 'width 0.6s ease',
        }} />
      </div>
    </div>
  )
}

// ── Impact Bar ─────────────────────────────────────────────────────────────

export function ImpactBar({ impact }) {
  const pct = Math.round((impact ?? 0) * 100)
  return (
    <div title={`Estimated impact: ${pct}%`} style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
      <div style={{
        flex: 1, height: '3px', borderRadius: 'var(--radius-full)',
        background: 'var(--color-bg-overlay)', overflow: 'hidden',
      }}>
        <div style={{
          width: `${pct}%`, height: '100%',
          background: 'var(--color-accent)',
          borderRadius: 'var(--radius-full)',
        }} />
      </div>
      <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', minWidth: 28 }}>
        {pct}%
      </span>
    </div>
  )
}

// ── Error Boundary ─────────────────────────────────────────────────────────

export class ErrorBoundary extends React.Component {
  state = { error: null }

  static getDerivedStateFromError(error) {
    return { error }
  }

  render() {
    if (this.state.error) {
      return (
        <div style={{
          padding: 'var(--space-6)', background: 'var(--color-critical-dim)',
          borderRadius: 'var(--radius-lg)', border: '1px solid var(--color-critical)',
          color: 'var(--color-critical)',
        }}>
          <strong>Something went wrong</strong>
          <p style={{ marginTop: 'var(--space-2)', fontSize: 'var(--text-sm)', color: 'inherit', opacity: 0.8 }}>
            {this.state.error.message}
          </p>
          <button
            className="btn btn-sm"
            style={{ marginTop: 'var(--space-3)', background: 'var(--color-critical)', color: 'white' }}
            onClick={() => this.setState({ error: null })}
          >
            Retry
          </button>
        </div>
      )
    }
    return this.props.children
  }
}

// ── Stat Card ──────────────────────────────────────────────────────────────

export function StatCard({ label, value, sub, accent }) {
  return (
    <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)' }}>
      <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', textTransform: 'uppercase', letterSpacing: '0.06em' }}>
        {label}
      </span>
      <span style={{
        fontSize: 'var(--text-2xl)', fontWeight: 'var(--weight-bold)',
        color: accent ?? 'var(--color-text-primary)',
        lineHeight: 1.1,
      }}>
        {value ?? '—'}
      </span>
      {sub && (
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>{sub}</span>
      )}
    </div>
  )
}

// ── Section Header ─────────────────────────────────────────────────────────

export function SectionHeader({ title, actions }) {
  return (
    <div style={{
      display: 'flex', alignItems: 'center', justifyContent: 'space-between',
      marginBottom: 'var(--space-4)',
    }}>
      <h2 style={{ fontSize: 'var(--text-lg)' }}>{title}</h2>
      {actions && <div style={{ display: 'flex', gap: 'var(--space-2)' }}>{actions}</div>}
    </div>
  )
}

// ── Toast / Inline Alert ───────────────────────────────────────────────────

const ALERT_STYLES = {
  success: { bg: 'var(--color-success-dim)', border: 'var(--color-success)', color: 'var(--color-success)' },
  error:   { bg: 'var(--color-critical-dim)', border: 'var(--color-critical)', color: 'var(--color-critical)' },
  info:    { bg: 'var(--color-low-dim)',      border: 'var(--color-low)',      color: 'var(--color-low)' },
  warning: { bg: 'var(--color-medium-dim)',   border: 'var(--color-medium)',   color: 'var(--color-medium)' },
}

export function InlineAlert({ type = 'info', message }) {
  const s = ALERT_STYLES[type] ?? ALERT_STYLES.info
  return (
    <div style={{
      padding: 'var(--space-3) var(--space-4)',
      background: s.bg, border: `1px solid ${s.border}`,
      borderRadius: 'var(--radius-md)', color: s.color,
      fontSize: 'var(--text-sm)',
    }}>
      {message}
    </div>
  )
}
