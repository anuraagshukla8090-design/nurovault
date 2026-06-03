/**
 * OnboardingStep — step layout shell
 * =====================================
 * Wraps each onboarding step with consistent header, body, footer nav,
 * and a skip link.
 */

import { ProgressDots } from './ProgressDots.jsx'

export function OnboardingStep({
  step,
  totalSteps,
  title,
  subtitle,
  icon,
  children,
  onBack,
  onNext,
  onSkip,
  nextLabel = 'Continue',
  nextDisabled = false,
  isLast = false,
}) {
  return (
    <div className="fade-in" style={{
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'center',
      justifyContent: 'center',
      minHeight: '100vh',
      padding: 'var(--space-8)',
      background: 'var(--color-bg-base)',
    }}>
      {/* Card */}
      <div style={{
        width: '100%',
        maxWidth: 540,
        background: 'var(--color-bg-surface)',
        border: '1px solid var(--color-border-subtle)',
        borderRadius: 'var(--radius-xl, 16px)',
        padding: '48px 48px 40px',
        boxShadow: 'var(--shadow-lg)',
        position: 'relative',
      }}>
        {/* Skip link (top right) */}
        {onSkip && (
          <button
            onClick={onSkip}
            style={{
              position: 'absolute',
              top: 20,
              right: 24,
              fontSize: 'var(--text-sm)',
              color: 'var(--color-text-muted)',
              background: 'none',
              border: 'none',
              cursor: 'pointer',
              padding: '4px 8px',
              borderRadius: 'var(--radius-sm)',
            }}
            title="Skip onboarding"
          >
            Skip setup →
          </button>
        )}

        {/* Icon + title */}
        {icon && (
          <div style={{ fontSize: 48, marginBottom: 'var(--space-4)', textAlign: 'center' }}>
            {icon}
          </div>
        )}

        <h1 style={{
          fontSize: 'var(--text-2xl)',
          fontWeight: 'var(--weight-bold, 700)',
          textAlign: 'center',
          marginBottom: subtitle ? 'var(--space-2)' : 'var(--space-6)',
          color: 'var(--color-text-primary)',
        }}>
          {title}
        </h1>

        {subtitle && (
          <p style={{
            textAlign: 'center',
            color: 'var(--color-text-secondary)',
            fontSize: 'var(--text-base)',
            marginBottom: 'var(--space-6)',
            lineHeight: 'var(--leading-relaxed, 1.7)',
          }}>
            {subtitle}
          </p>
        )}

        {/* Step content */}
        <div>{children}</div>

        {/* Navigation */}
        <div style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          marginTop: 'var(--space-8)',
          gap: 'var(--space-3)',
        }}>
          {step > 1 ? (
            <button className="btn btn-ghost btn-sm" onClick={onBack} style={{ minWidth: 80 }}>
              ← Back
            </button>
          ) : (
            <div />
          )}

          <ProgressDots current={step} total={totalSteps} />

          <button
            className={`btn ${isLast ? 'btn-primary' : 'btn-primary'}`}
            onClick={onNext}
            disabled={nextDisabled}
            style={{ minWidth: 120 }}
          >
            {nextLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
