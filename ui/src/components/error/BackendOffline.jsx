/**
 * BackendOffline — error recovery component
 * ==========================================
 * Shown when the health check reports the backend is unreachable.
 * Provides retry countdown, last-seen info, and restart option in Tauri.
 */

import { useState, useEffect } from 'react'
import { isTauri, restartApp } from '../../lib/tauri.js'

export function BackendOffline({ lastCheck, onRetry, retrying }) {
  const [countdown, setCountdown] = useState(15)

  useEffect(() => {
    if (retrying) return
    const timer = setInterval(() => {
      setCountdown(c => {
        if (c <= 1) { onRetry?.(); return 15 }
        return c - 1
      })
    }, 1000)
    return () => clearInterval(timer)
  }, [retrying])

  return (
    <div style={{
      position: 'fixed', inset: 0,
      background: 'var(--color-bg-base)',
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'center',
      justifyContent: 'center',
      zIndex: 9999,
      padding: 'var(--space-8)',
    }}>
      <div style={{
        maxWidth: 420,
        width: '100%',
        background: 'var(--color-bg-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-xl, 16px)',
        padding: '40px',
        textAlign: 'center',
        boxShadow: 'var(--shadow-lg)',
      }}>
        <div style={{ fontSize: 56, marginBottom: 'var(--space-4)' }}>⚠️</div>

        <h2 style={{ marginBottom: 'var(--space-2)' }}>Backend not responding</h2>

        <p style={{
          fontSize: 'var(--text-sm)',
          color: 'var(--color-text-muted)',
          marginBottom: 'var(--space-6)',
          lineHeight: 1.6,
        }}>
          NeuronVault's background service has stopped responding.
          {lastCheck && ` Last seen at ${lastCheck}.`}
        </p>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
          <button
            className="btn btn-primary"
            onClick={() => { setCountdown(15); onRetry?.() }}
            disabled={retrying}
          >
            {retrying ? 'Reconnecting…' : `Retry now (auto in ${countdown}s)`}
          </button>

          {isTauri() && (
            <button
              className="btn btn-secondary"
              onClick={restartApp}
            >
              ↺ Restart NeuronVault
            </button>
          )}
        </div>

        {isTauri() && (
          <div style={{
            marginTop: 'var(--space-5)',
            padding: 'var(--space-3)',
            background: 'var(--color-bg-elevated)',
            borderRadius: 'var(--radius-md)',
            fontSize: 'var(--text-xs)',
            color: 'var(--color-text-muted)',
            textAlign: 'left',
            lineHeight: 1.6,
          }}>
            <strong>Troubleshooting tips:</strong>
            <ul style={{ marginTop: 4, paddingLeft: 16 }}>
              <li>Check your antivirus hasn't blocked NeuronVault</li>
              <li>Try restarting the application</li>
              <li>Ensure no other app is using port 8000+</li>
            </ul>
          </div>
        )}
      </div>
    </div>
  )
}
