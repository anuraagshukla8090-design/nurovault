/**
 * MessageBubble — renders one chat turn (user or assistant).
 */

import { useState } from 'react'
import { FileResultList } from './FileResultList.jsx'
import { ActionPreviewCard } from './ActionPreviewCard.jsx'

export function MessageBubble({ turn }) {
  const [dismissed, setDismissed] = useState(false)
  const isUser = turn.role === 'user'

  if (isUser) {
    return (
      <div style={{
        display: 'flex', justifyContent: 'flex-end',
        marginBottom: 'var(--space-3)',
        animation: 'fadeSlideUp 0.2s ease',
      }}>
        <div style={{
          maxWidth: '75%',
          background: 'var(--color-accent)',
          color: 'white',
          padding: 'var(--space-3) var(--space-4)',
          borderRadius: 'var(--radius-lg) var(--radius-lg) var(--radius-sm) var(--radius-lg)',
          fontSize: 'var(--text-sm)',
          lineHeight: 1.5,
          boxShadow: '0 2px 8px rgba(0,0,0,0.15)',
        }}>
          {turn.message}
        </div>
      </div>
    )
  }

  const isError = turn.result_type === 'error'

  return (
    <div style={{
      display: 'flex', justifyContent: 'flex-start',
      marginBottom: 'var(--space-4)',
      animation: 'fadeSlideUp 0.25s ease',
    }}>
      <div style={{ maxWidth: '85%', minWidth: '200px' }}>
        {/* Avatar + name */}
        <div style={{
          display: 'flex', alignItems: 'center', gap: 'var(--space-2)',
          marginBottom: 'var(--space-2)',
        }}>
          <div style={{
            width: 24, height: 24, borderRadius: '50%',
            background: 'linear-gradient(135deg, var(--color-accent), #06b6d4)',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            fontSize: '0.7rem', color: 'white', fontWeight: 'bold', flexShrink: 0,
          }}>⬡</div>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', fontWeight: 'var(--weight-medium)' }}>
            NeuronVault
          </span>
          {turn.retrieval_diagnostics && (
            <span style={{
              fontSize: '10px', color: 'var(--color-text-muted)',
              background: 'var(--color-bg-surface)', border: '1px solid var(--color-border-subtle)',
              padding: '1px 6px', borderRadius: '999px',
            }}>
              {turn.retrieval_diagnostics.effective_mode} · {Math.round(turn.retrieval_diagnostics.retrieval_time_ms)}ms
            </span>
          )}
        </div>

        {/* Message bubble */}
        <div style={{
          background: isError ? 'rgba(239,68,68,0.08)' : 'var(--color-bg-surface)',
          border: `1px solid ${isError ? 'rgba(239,68,68,0.3)' : 'var(--color-border-subtle)'}`,
          borderRadius: 'var(--radius-sm) var(--radius-lg) var(--radius-lg) var(--radius-lg)',
          padding: 'var(--space-3) var(--space-4)',
          fontSize: 'var(--text-sm)', lineHeight: 1.6,
          color: isError ? '#ef4444' : 'var(--color-text-primary)',
        }}>
          {turn.message}
        </div>

        {/* File results */}
        {turn.files?.length > 0 && (
          <FileResultList files={turn.files} />
        )}

        {/* Action preview */}
        {turn.action_preview && !dismissed && (
          <ActionPreviewCard
            preview={turn.action_preview}
            onDismiss={() => setDismissed(true)}
          />
        )}
      </div>
    </div>
  )
}

export function ThinkingBubble() {
  return (
    <div style={{
      display: 'flex', justifyContent: 'flex-start',
      marginBottom: 'var(--space-4)',
      animation: 'fadeSlideUp 0.2s ease',
    }}>
      <div style={{
        background: 'var(--color-bg-surface)',
        border: '1px solid var(--color-border-subtle)',
        borderRadius: 'var(--radius-sm) var(--radius-lg) var(--radius-lg) var(--radius-lg)',
        padding: 'var(--space-3) var(--space-5)',
        display: 'flex', alignItems: 'center', gap: 'var(--space-2)',
      }}>
        {[0, 1, 2].map(i => (
          <div key={i} style={{
            width: 7, height: 7, borderRadius: '50%',
            background: 'var(--color-accent)',
            animation: `bounce 1.2s ease infinite`,
            animationDelay: `${i * 0.2}s`,
          }} />
        ))}
      </div>
    </div>
  )
}
