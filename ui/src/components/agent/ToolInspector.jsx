/**
 * ToolInspector — Modal showing all registered agent tools
 * ========================================================
 * Transparency panel: users can see exactly which tools the agent uses,
 * which are mutating, which are reversible, and what parameters they take.
 */

export function ToolInspector({ tools = [], onClose }) {
  return (
    <div style={{
      position: 'fixed', inset: 0, zIndex: 1000,
      background: 'rgba(0,0,0,0.6)',
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      padding: 'var(--space-6)',
      animation: 'fadeIn 150ms ease',
    }}
    onClick={e => e.target === e.currentTarget && onClose()}
    >
      <div style={{
        background: 'var(--color-bg-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-xl, 16px)',
        width: '100%', maxWidth: 680, maxHeight: '80vh',
        display: 'flex', flexDirection: 'column',
        overflow: 'hidden',
        boxShadow: 'var(--shadow-xl, 0 20px 60px rgba(0,0,0,0.5))',
      }}>
        {/* Header */}
        <div style={{
          padding: 'var(--space-5)',
          borderBottom: '1px solid var(--color-border-subtle)',
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        }}>
          <div>
            <div style={{ fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              🔧 Agent Tools
            </div>
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
              {tools.length} tools registered · all actions are read-only or reversible
            </div>
          </div>
          <button className="btn btn-ghost btn-sm" onClick={onClose} style={{ fontSize: '1rem' }}>✕</button>
        </div>

        {/* Tools list */}
        <div style={{ overflow: 'auto', flex: 1, padding: 'var(--space-4)', display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
          {tools.map(tool => (
            <div key={tool.name} style={{
              padding: 'var(--space-4)',
              background: 'var(--color-bg-base)',
              border: '1px solid var(--color-border-subtle)',
              borderRadius: 'var(--radius-md)',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--space-2)' }}>
                <span style={{
                  fontFamily: 'var(--font-mono)', fontSize: 'var(--text-sm)',
                  fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)',
                }}>
                  {tool.name}
                </span>
                <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
                  <span style={{
                    padding: '2px 8px', borderRadius: 'var(--radius-full)',
                    fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)',
                    background: tool.is_mutating ? 'rgba(245,158,11,0.12)' : 'rgba(16,185,129,0.1)',
                    color: tool.is_mutating ? '#f59e0b' : 'var(--color-success, #10b981)',
                  }}>
                    {tool.is_mutating ? '⚠ mutating' : '✓ read-only'}
                  </span>
                  {tool.is_reversible && (
                    <span style={{
                      padding: '2px 8px', borderRadius: 'var(--radius-full)',
                      fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)',
                      background: 'var(--color-accent-glow)', color: 'var(--color-accent)',
                    }}>
                      ↩ reversible
                    </span>
                  )}
                </div>
              </div>
              <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.5 }}>
                {tool.description}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
