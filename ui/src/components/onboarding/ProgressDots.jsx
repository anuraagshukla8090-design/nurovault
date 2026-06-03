/**
 * ProgressDots — onboarding step progress indicator
 */
export function ProgressDots({ current, total, onDotClick }) {
  return (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center', justifyContent: 'center' }}>
      {Array.from({ length: total }, (_, i) => {
        const step = i + 1
        const active = step === current
        const done   = step < current
        return (
          <button
            key={step}
            onClick={() => onDotClick?.(step)}
            aria-label={`Go to step ${step}`}
            style={{
              width: active ? 24 : 8,
              height: 8,
              borderRadius: 4,
              background: active ? 'var(--color-accent)'
                        : done   ? 'var(--color-accent-dim, #4c4c7c)'
                        :          'var(--color-border)',
              border: 'none',
              cursor: onDotClick ? 'pointer' : 'default',
              transition: 'all 0.25s ease',
              padding: 0,
            }}
          />
        )
      })}
    </div>
  )
}
