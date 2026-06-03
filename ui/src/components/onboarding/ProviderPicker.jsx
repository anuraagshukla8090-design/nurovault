/**
 * ProviderPicker — LLM provider selection cards
 * ===============================================
 * Used in Step 4 (Intelligence Setup) of the onboarding wizard and
 * in Settings > Intelligence.
 */

const PROVIDERS = [
  {
    id: 'ollama',
    label: 'Ollama (Local)',
    icon: '🦙',
    description: 'Runs entirely on your machine. Private, offline-capable, free.',
    badge: 'Recommended',
    badgeStyle: { background: 'var(--color-success-dim, #1a3a2a)', color: 'var(--color-success)' },
  },
  {
    id: 'none',
    label: 'No AI Enhancement',
    icon: '⚡',
    description: 'NeuronVault works great without AI — semantic search and organisation are built in.',
    badge: null,
  },
  {
    id: 'openai',
    label: 'OpenAI API',
    icon: '🤖',
    description: 'Use GPT-4o-mini for richer summaries and suggestions. Requires an API key.',
    badge: null,
  },
]

export function ProviderPicker({ selected, onChange }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
      {PROVIDERS.map(p => {
        const isSelected = selected === p.id
        return (
          <button
            key={p.id}
            onClick={() => onChange(p.id)}
            style={{
              all: 'unset',
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'flex-start',
              gap: 'var(--space-4)',
              padding: 'var(--space-4)',
              borderRadius: 'var(--radius-lg)',
              border: `2px solid ${isSelected ? 'var(--color-accent)' : 'var(--color-border)'}`,
              background: isSelected ? 'var(--color-accent-glow, rgba(99,102,241,0.08))' : 'var(--color-bg-elevated)',
              transition: 'all 0.15s ease',
              textAlign: 'left',
              position: 'relative',
            }}
          >
            <span style={{ fontSize: 28, flexShrink: 0 }}>{p.icon}</span>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{
                display: 'flex',
                alignItems: 'center',
                gap: 'var(--space-2)',
                marginBottom: 2,
              }}>
                <span style={{
                  fontWeight: 'var(--weight-semibold)',
                  fontSize: 'var(--text-base)',
                  color: 'var(--color-text-primary)',
                }}>
                  {p.label}
                </span>
                {p.badge && (
                  <span style={{
                    fontSize: 'var(--text-xs)',
                    padding: '2px 8px',
                    borderRadius: 'var(--radius-full)',
                    fontWeight: 'var(--weight-medium)',
                    ...p.badgeStyle,
                  }}>
                    {p.badge}
                  </span>
                )}
              </div>
              <p style={{
                fontSize: 'var(--text-sm)',
                color: 'var(--color-text-muted)',
                margin: 0,
                lineHeight: 1.5,
              }}>
                {p.description}
              </p>
            </div>
            {/* Selection indicator */}
            <div style={{
              width: 20,
              height: 20,
              borderRadius: '50%',
              border: `2px solid ${isSelected ? 'var(--color-accent)' : 'var(--color-border)'}`,
              background: isSelected ? 'var(--color-accent)' : 'transparent',
              flexShrink: 0,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              transition: 'all 0.15s ease',
            }}>
              {isSelected && (
                <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
                  <path d="M1.5 5L4 7.5L8.5 2.5" stroke="white" strokeWidth="1.5" strokeLinecap="round"/>
                </svg>
              )}
            </div>
          </button>
        )
      })}
    </div>
  )
}
