/**
 * AppShell — Main application layout
 * ====================================
 * Sidebar (fixed left) + main scrollable content area + bottom status bar.
 */

import { NavLink, useParams } from 'react-router-dom'
import { useWebSocket } from '../../hooks/useWebSocket.js'
import { useHealthCheck } from '../../hooks/useHealthCheck.js'
import { useState, useCallback } from 'react'
import { BackendOffline } from '../error/BackendOffline.jsx'

const NAV_ITEMS = [
  { to: '',          icon: '⬡',  label: 'Workspaces' },
  { to: 'dashboard', icon: '◈',  label: 'Dashboard' },
  { to: 'chat',      icon: '💬', label: 'Chat' },
  { to: 'agent',     icon: '⚡', label: 'Agent' },
  { to: 'scheduler', icon: '🕐', label: 'Scheduler' },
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

        {/* Settings — pinned at sidebar bottom */}
        <NavLink
          to="/settings"
          style={({ isActive }) => ({
            display: 'flex', alignItems: 'center', gap: 'var(--space-3)',
            padding: 'var(--space-2) var(--space-3)',
            borderRadius: 'var(--radius-md)',
            marginBottom: 'var(--space-1)',
            textDecoration: 'none',
            transition: 'background var(--transition-fast)',
            background: isActive ? 'var(--color-accent-glow)' : 'transparent',
            color: isActive ? 'var(--color-accent)' : 'var(--color-text-secondary)',
            fontSize: 'var(--text-sm)',
            fontWeight: 'var(--weight-medium)',
            margin: '0 var(--space-3)',
          })}
        >
          <span style={{ fontSize: '1rem', lineHeight: 1 }}>⚙️</span>
          Settings
        </NavLink>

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

      {/* ── Status bar with health dot ──────────────────────── */}
      <HealthStatusBar workspaceId={workspaceId} />
    </div>
  )
}

// ── Health-aware status bar ───────────────────────────────────────────────────

function HealthStatusBar({ workspaceId }) {
  const { healthy, degraded, offline, status, lastCheck, refetch } = useHealthCheck()

  const dotColor = offline  ? 'var(--color-critical)'
    : degraded ? 'var(--color-warning, #d97706)'
    :            'var(--color-success)'

  const label = offline  ? 'Backend offline'
    : degraded ? 'Degraded'
    :            'Backend healthy'

  return (
    <>
      {offline && (
        <BackendOffline
          lastCheck={lastCheck}
          onRetry={refetch}
          retrying={false}
        />
      )}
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
        {/* Health dot */}
        <span title={label} style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <span style={{
            display: 'inline-block', width: 6, height: 6, borderRadius: '50%',
            background: dotColor,
            animation: healthy ? 'pulse 3s ease infinite' : 'none',
          }} />
          {label}
        </span>
        <span>•</span>
        <span>NeuronVault v0.1.0</span>
        {workspaceId && (
          <>
            <span>•</span>
            <span>Workspace: {workspaceId.slice(0, 8)}…</span>
          </>
        )}
      </div>
    </>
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
