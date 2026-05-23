/**
 * Score Dial — Circular SVG progress for workspace health score
 * =============================================================
 * Shows overall score as an arc gauge with the health tier label.
 */

import { HealthTierChip } from './ui.jsx'

const HEALTH_COLORS = {
  excellent: 'var(--color-health-excellent)',
  good:      'var(--color-health-good)',
  fair:      'var(--color-health-fair)',
  poor:      'var(--color-health-poor)',
}

export function ScoreDial({ score = 0, tier = 'fair', size = 140 }) {
  const radius = (size / 2) - 12
  const circumference = 2 * Math.PI * radius
  const pct = Math.min(1, Math.max(0, score))
  const offset = circumference * (1 - pct)
  const color = HEALTH_COLORS[tier?.toLowerCase()] ?? 'var(--color-accent)'
  const cx = size / 2
  const cy = size / 2

  return (
    <div style={{ position: 'relative', width: size, height: size, flexShrink: 0 }}>
      <svg width={size} height={size} style={{ transform: 'rotate(-90deg)' }}>
        {/* Background track */}
        <circle
          cx={cx} cy={cy} r={radius}
          fill="none"
          stroke="var(--color-bg-overlay)"
          strokeWidth="8"
        />
        {/* Progress arc */}
        <circle
          cx={cx} cy={cy} r={radius}
          fill="none"
          stroke={color}
          strokeWidth="8"
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={offset}
          style={{ transition: 'stroke-dashoffset 0.8s ease, stroke 0.4s ease' }}
        />
      </svg>
      {/* Center text */}
      <div style={{
        position: 'absolute', inset: 0,
        display: 'flex', flexDirection: 'column',
        alignItems: 'center', justifyContent: 'center',
        gap: 2,
      }}>
        <span style={{
          fontSize: size > 100 ? 'var(--text-2xl)' : 'var(--text-lg)',
          fontWeight: 'var(--weight-bold)',
          color,
          lineHeight: 1,
        }}>
          {Math.round(pct * 100)}
        </span>
        <HealthTierChip tier={tier} />
      </div>
    </div>
  )
}
