/**
 * GoalInput — Natural language goal prompt bar
 * =============================================
 * The primary entry point for the agent. User types a goal,
 * clicks Plan, and a DRAFT plan is created (no execution).
 */

import { useState } from 'react'

const EXAMPLES = [
  'Clean my downloads folder',
  'Archive old screenshots',
  'Group invoices by year',
  'Remove duplicate photos',
  'Prepare this workspace for sharing',
  'Standardize file names',
]

export function GoalInput({ onSubmit, isLoading, disabled }) {
  const [goal, setGoal] = useState('')
  const [focused, setFocused] = useState(false)

  const handleSubmit = (e) => {
    e.preventDefault()
    const trimmed = goal.trim()
    if (!trimmed || isLoading) return
    onSubmit(trimmed)
  }

  const handleExample = (ex) => {
    setGoal(ex)
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
      <form onSubmit={handleSubmit} style={{ display: 'flex', gap: 'var(--space-3)' }}>
        <div style={{ flex: 1, position: 'relative' }}>
          <input
            id="agent-goal-input"
            type="text"
            value={goal}
            onChange={e => setGoal(e.target.value)}
            onFocus={() => setFocused(true)}
            onBlur={() => setFocused(false)}
            placeholder="Tell the agent what to do… e.g. &quot;clean my downloads folder&quot;"
            disabled={disabled || isLoading}
            style={{
              width: '100%',
              padding: 'var(--space-3) var(--space-4)',
              paddingLeft: 44,
              fontSize: 'var(--text-base)',
              background: 'var(--color-bg-surface)',
              border: `1.5px solid ${focused ? 'var(--color-accent)' : 'var(--color-border)'}`,
              borderRadius: 'var(--radius-lg)',
              color: 'var(--color-text-primary)',
              outline: 'none',
              transition: 'border-color var(--transition-fast), box-shadow var(--transition-fast)',
              boxShadow: focused ? '0 0 0 3px var(--color-accent-glow)' : 'none',
            }}
          />
          <span style={{
            position: 'absolute', left: 14, top: '50%', transform: 'translateY(-50%)',
            fontSize: '1.1rem', pointerEvents: 'none', opacity: 0.7,
          }}>⚡</span>
        </div>
        <button
          type="submit"
          className="btn btn-primary"
          disabled={!goal.trim() || isLoading || disabled}
          style={{ minWidth: 110, fontSize: 'var(--text-sm)' }}
        >
          {isLoading ? (
            <><span className="spinner" style={{ width: 14, height: 14, borderWidth: 1.5 }} /> Planning…</>
          ) : '⚡ Plan'}
        </button>
      </form>

      {/* Example chips */}
      {!goal && (
        <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
          {EXAMPLES.map(ex => (
            <button
              key={ex}
              type="button"
              onClick={() => handleExample(ex)}
              disabled={isLoading}
              style={{
                padding: '4px 12px',
                borderRadius: 'var(--radius-full)',
                fontSize: 'var(--text-xs)',
                color: 'var(--color-text-secondary)',
                background: 'var(--color-bg-elevated)',
                border: '1px solid var(--color-border-subtle)',
                cursor: 'pointer',
                transition: 'all var(--transition-fast)',
              }}
              onMouseEnter={e => e.currentTarget.style.borderColor = 'var(--color-accent)'}
              onMouseLeave={e => e.currentTarget.style.borderColor = 'var(--color-border-subtle)'}
            >
              {ex}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
