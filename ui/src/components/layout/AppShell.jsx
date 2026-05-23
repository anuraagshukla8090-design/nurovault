/**
 * AppShell — Main application layout
 * ====================================
 * Sidebar (fixed left) + main scrollable content area + bottom status bar.
 */

import { NavLink, useParams } from 'react-router-dom'
import { useWebSocket } from '../../hooks/useWebSocket.js'
import { useState, useCallback } from 'react'

const NAV_ITEMS = [
  { to: '',          icon: '⬡',  label: 'Workspaces' },
  { to: 'dashboard', icon: '◈',  label: 'Dashboard' },
  { to: 'groups',    icon: '◎',  label: 'Groups' },
  { to: 'rename',    icon: '✏',  label: 'Rename' },
  { to: 'recommendations', icon: '💡', label: 'Recommendations' },
]

export function AppShell({ children }) {
  const { workspaceId } = useParams()
  const [wsStatus, setWsStatus] = useState('disconnected')
  const [lastEventType, setLastEventType] = useState(null)

  const onEvent = useCallback((e) => {
    setLastEventType(e?.event_type ?? e?.type ?? 'event')
    setWsStatus('connected')
  }, [])

  const { connected } = useWebSocket(onEvent)

  return (
    <div style={{
      display: 'grid',
      gridTemplateColumns: `${220}px 1fr`,
      gridTemplateRows: '1fr var(--statusbar-height)',
      height: '100vh',
      overflow: 'hidden',
    }}>
      {/* ── Sidebar ──────────────────────────────────────── */}
      <aside style={{
        gridRow: '1 / 2',
        display: 'flex', flexDirection: 'column',
        background: 'var(--color-bg-surface)',
        borderRight: '1px solid var(--color-border-subtle)',
        padding: 'var(--space-4) 0',
        overflow: 'hidden',
      }}>
        {/* Logo */}
        <div style={{ padding: '0 var(--space-5) var(--space-5)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
            <span style={{
              fontSize: '1.4rem', lineHeight: 1,
              filter: 'drop-shadow(0 0 8px var(--color-accent))',
            }}>⬡</span>
            <div>
              <div style={{ fontWeight: 'var(--weight-bold)', fontSize: 'var(--text-base)', color: 'var(--color-text-primary)', lineHeight: 1.1 }}>
                NeuronVault
              </div>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                Workspace Intelligence
              </div>
            </div>
          </div>
        </div>

        <hr style={{ border: 'none', borderTop: '1px solid var(--color-border-subtle)', margin: '0 0 var(--space-2)' }} />

        {/* Navigation */}
        <nav style={{ flex: 1, padding: '0 var(--space-3)' }}>
          {NAV_ITEMS.map(item => {
            const to = item.to === ''
              ? '/'
              : workspaceId
                ? `/workspace/${workspaceId}/${item.to}`
                : '/'

            const isDisabled = item.to !== '' && !workspaceId

            return (
              <NavLink
                key={item.to}
                to={to}
                end={item.to === ''}
                onClick={e => isDisabled && e.preventDefault()}
                style={({ isActive }) => ({
                  display: 'flex', alignItems: 'center', gap: 'var(--space-3)',
                  padding: 'var(--space-2) var(--space-3)',
                  borderRadius: 'var(--radius-md)',
                  marginBottom: 'var(--space-1)',
                  textDecoration: 'none',
                  transition: 'background var(--transition-fast)',
                  background: isActive ? 'var(--color-accent-glow)' : 'transparent',
                  color: isActive ? 'var(--color-accent)' : isDisabled ? 'var(--color-text-muted)' : 'var(--color-text-secondary)',
                  cursor: isDisabled ? 'not-allowed' : 'pointer',
                  opacity: isDisabled ? 0.4 : 1,
                  fontSize: 'var(--text-sm)',
                  fontWeight: 'var(--weight-medium)',
                })}
              >
                <span style={{ fontSize: '1rem', lineHeight: 1 }}>{item.icon}</span>
                {item.label}
              </NavLink>
            )
          })}
        </nav>

        {/* WS connection status at bottom of sidebar */}
        <div style={{
          padding: 'var(--space-3) var(--space-5)',
          borderTop: '1px solid var(--color-border-subtle)',
          display: 'flex', alignItems: 'center', gap: 'var(--space-2)',
        }}>
          <div style={{
            width: 6, height: 6, borderRadius: '50%', flexShrink: 0,
            background: connected ? 'var(--color-success)' : 'var(--color-text-muted)',
            animation: connected ? 'pulse 2s ease infinite' : 'none',
          }} />
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {connected
              ? lastEventType ? `${lastEventType}` : 'Connected'
              : 'Reconnecting…'}
          </span>
        </div>
      </aside>

      {/* ── Main content ──────────────────────────────────── */}
      <main style={{
        gridRow: '1 / 2',
        overflow: 'auto',
        background: 'var(--color-bg-base)',
        display: 'flex', flexDirection: 'column',
      }}>
        {children}
      </main>

      {/* ── Status bar ────────────────────────────────────── */}
      <div style={{
        gridColumn: '1 / -1',
        gridRow: '2 / 3',
        background: 'var(--color-bg-surface)',
        borderTop: '1px solid var(--color-border-subtle)',
        display: 'flex', alignItems: 'center',
        padding: '0 var(--space-4)',
        gap: 'var(--space-4)',
        fontSize: 'var(--text-xs)',
        color: 'var(--color-text-muted)',
      }}>
        <span>NeuronVault v0.1.0</span>
        <span>•</span>
        <span>API: localhost:8000</span>
        {workspaceId && (
          <>
            <span>•</span>
            <span>Workspace: {workspaceId.slice(0, 8)}…</span>
          </>
        )}
      </div>
    </div>
  )
}

// ── Page container helper ──────────────────────────────────────────────────

export function PageContainer({ children, style }) {
  return (
    <div style={{
      padding: 'var(--space-8)',
      maxWidth: 1100,
      width: '100%',
      ...style,
    }}>
      {children}
    </div>
  )
}
