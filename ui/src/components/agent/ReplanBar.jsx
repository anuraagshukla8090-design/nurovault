/**
 * ReplanBar — Retry / replan prompt after failure or cancellation
 * ==============================================================
 * Shown after a plan fails or is cancelled.
 * Pre-fills with the original goal for easy adjustment.
 */

import { useState } from 'react'

export function ReplanBar({ originalGoal = '', onReplan, isReplanning }) {
  const [goal, setGoal] = useState(originalGoal)

  const handleSubmit = (e) => {
    e.preventDefault()
    const trimmed = goal.trim()
    if (!trimmed || isReplanning) return
    onReplan(trimmed)
  }

  return (
    <div style={{
      padding: 'var(--space-4)',
      background: 'rgba(245,158,11,0.06)',
      border: '1px solid rgba(245,158,11,0.2)',
      borderRadius: 'var(--radius-lg)',
      animation: 'fadeIn 200ms ease',
    }}>
      <div style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: '#f59e0b', marginBottom: 'var(--space-3)' }}>
        ↻ Replan with adjustments
      </div>
      <form onSubmit={handleSubmit} style={{ display: 'flex', gap: 'var(--space-2)' }}>
        <input
          type="text"
          value={goal}
          onChange={e => setGoal(e.target.value)}
          placeholder="Adjust your goal…"
          disabled={isReplanning}
          style={{ flex: 1, fontSize: 'var(--text-sm)' }}
        />
        <button
          type="submit"
          className="btn btn-primary btn-sm"
          disabled={!goal.trim() || isReplanning}
        >
          {isReplanning ? (
            <><span className="spinner" style={{ width: 12, height: 12, borderWidth: 1.5 }} /> Replanning…</>
          ) : '↻ Replan'}
        </button>
      </form>
    </div>
  )
}
