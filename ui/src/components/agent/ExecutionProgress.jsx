/**
 * ExecutionProgress — Progress bar + live counter during execution
 */

import { useEffect, useState } from 'react'

export function ExecutionProgress({ steps = [], stepStates = {}, isCancelling, onCancel }) {
  const [elapsed, setElapsed] = useState(0)
  const [startTs] = useState(() => Date.now())

  const completed = steps.filter(s => {
    const live = stepStates[s.step_id]
    return (live?.status ?? s.status) === 'completed'
  }).length

  const failed = steps.filter(s => {
    const live = stepStates[s.step_id]
    return (live?.status ?? s.status) === 'failed'
  }).length

  const running = steps.filter(s => {
    const live = stepStates[s.step_id]
    return (live?.status ?? s.status) === 'running'
  })

  const total = steps.length
  const pct = total > 0 ? Math.round(((completed + failed) / total) * 100) : 0

  useEffect(() => {
    const timer = setInterval(() => setElapsed(Date.now() - startTs), 500)
    return () => clearInterval(timer)
  }, [startTs])

  const elapsedStr = elapsed < 60000
    ? `${(elapsed / 1000).toFixed(0)}s`
    : `${Math.floor(elapsed / 60000)}m ${((elapsed % 60000) / 1000).toFixed(0)}s`

  return (
    <div style={{
      padding: 'var(--space-4)',
      background: 'var(--color-bg-surface)',
      border: '1px solid var(--color-border-subtle)',
      borderRadius: 'var(--radius-lg)',
      animation: 'fadeIn 200ms ease',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--space-3)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
          <span style={{ fontSize: '0.9rem', animation: 'pulse 1.2s ease infinite' }}>⚡</span>
          <span style={{ fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
            Executing…
          </span>
          {running.length > 0 && (
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              {running[0]?.description}
            </span>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', fontFamily: 'var(--font-mono)' }}>
            {completed}/{total} steps · {elapsedStr}
          </span>
          <button
            className="btn btn-danger btn-sm"
            onClick={onCancel}
            disabled={isCancelling}
          >
            {isCancelling ? 'Cancelling…' : '⏹ Cancel'}
          </button>
        </div>
      </div>

      {/* Progress bar */}
      <div style={{
        height: 6,
        background: 'var(--color-bg-elevated)',
        borderRadius: 'var(--radius-full)',
        overflow: 'hidden',
      }}>
        <div style={{
          height: '100%',
          width: `${pct}%`,
          background: failed > 0
            ? 'var(--color-critical)'
            : 'linear-gradient(90deg, var(--color-accent), var(--color-success, #10b981))',
          borderRadius: 'var(--radius-full)',
          transition: 'width 0.5s ease',
        }} />
      </div>

      {failed > 0 && (
        <div style={{ marginTop: 'var(--space-2)', fontSize: 'var(--text-xs)', color: 'var(--color-critical)' }}>
          {failed} step{failed > 1 ? 's' : ''} failed
        </div>
      )}
    </div>
  )
}
