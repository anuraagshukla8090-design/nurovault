/**
 * ActionPreviewCard — confirmation-required action preview.
 * Shows a proposed action with a Confirm and Dismiss button.
 * On confirm, calls the existing workflow API via workflow_hint.
 */

import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { renameApi, organizationApi } from '../../api/endpoints.js'

const ACTION_ICONS = {
  rename_files: '✏️',
  organize_folder: '📁',
  find_duplicates: '🔍',
  group_files: '◎',
}

export function ActionPreviewCard({ preview, onDismiss }) {
  const { workspaceId } = useParams()
  const navigate = useNavigate()
  const [status, setStatus] = useState('idle') // 'idle' | 'loading' | 'done' | 'error'
  const [error, setError] = useState(null)

  if (!preview) return null

  const icon = ACTION_ICONS[preview.action_type] || '⚡'
  const hint = preview.workflow_hint

  const handleConfirm = async () => {
    setStatus('loading')
    setError(null)
    try {
      if (hint.api === 'rename' && hint.action === 'createSession') {
        await renameApi.createSession(workspaceId, {
          file_ids: hint.params.file_ids || preview.affected_file_ids,
          min_confidence: hint.params.min_confidence || 0.50,
        })
        setStatus('done')
        setTimeout(() => navigate(`/workspace/${workspaceId}/rename`), 800)
      } else if (hint.api === 'organization') {
        setStatus('done')
        setTimeout(() => navigate(`/workspace/${workspaceId}/groups`), 400)
      } else {
        setStatus('done')
      }
    } catch (err) {
      setStatus('error')
      setError(err?.message || 'Action failed')
    }
  }

  return (
    <div style={{
      background: 'linear-gradient(135deg, rgba(124,58,237,0.08), rgba(6,182,212,0.04))',
      border: '1px solid rgba(124,58,237,0.3)',
      borderRadius: 'var(--radius-lg)',
      padding: 'var(--space-4)',
      marginTop: 'var(--space-3)',
      display: 'flex', flexDirection: 'column', gap: 'var(--space-3)',
    }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 'var(--space-3)' }}>
        <span style={{ fontSize: '1.5rem', lineHeight: 1, flexShrink: 0 }}>{icon}</span>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{
            fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-bold)',
            color: 'var(--color-text-primary)', marginBottom: 'var(--space-1)',
          }}>
            {preview.title}
          </div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 1.5 }}>
            {preview.description}
          </div>
        </div>
      </div>

      {/* Affected files chip strip */}
      {preview.affected_file_names?.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--space-1)' }}>
          {preview.affected_file_names.slice(0, 6).map((name, i) => (
            <span key={i} style={{
              fontSize: 'var(--text-xs)', color: 'var(--color-accent)',
              background: 'var(--color-accent-glow)', padding: '2px 8px',
              borderRadius: '999px',
            }}>
              {name}
            </span>
          ))}
          {preview.affected_file_names.length > 6 && (
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', padding: '2px 8px' }}>
              +{preview.affected_file_names.length - 6} more
            </span>
          )}
        </div>
      )}

      {/* Safety badges */}
      <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
        {preview.reversible && (
          <span style={{
            fontSize: 'var(--text-xs)', color: 'var(--color-success)',
            border: '1px solid var(--color-success)', padding: '2px 8px', borderRadius: '999px',
          }}>↩ Reversible</span>
        )}
        {preview.requires_confirmation && (
          <span style={{
            fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)',
            border: '1px solid var(--color-border-subtle)', padding: '2px 8px', borderRadius: '999px',
          }}>🔐 Confirmation required</span>
        )}
      </div>

      {/* Error */}
      {error && (
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-error)', padding: 'var(--space-2)' }}>
          {error}
        </div>
      )}

      {/* Action buttons */}
      <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
        <button
          id={`chat-action-confirm-${preview.action_type}`}
          onClick={handleConfirm}
          disabled={status === 'loading' || status === 'done'}
          style={{
            padding: 'var(--space-2) var(--space-4)',
            background: status === 'done' ? 'var(--color-success)' : 'var(--color-accent)',
            color: 'white', border: 'none', borderRadius: 'var(--radius-md)',
            fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)',
            cursor: status === 'loading' ? 'wait' : status === 'done' ? 'default' : 'pointer',
            opacity: status === 'loading' ? 0.7 : 1,
            transition: 'all var(--transition-fast)',
          }}
        >
          {status === 'loading' ? 'Opening…' : status === 'done' ? '✓ Redirecting…' : '✓ Confirm & Open'}
        </button>
        {status !== 'done' && (
          <button
            id={`chat-action-dismiss-${preview.action_type}`}
            onClick={onDismiss}
            style={{
              padding: 'var(--space-2) var(--space-4)',
              background: 'transparent',
              color: 'var(--color-text-muted)',
              border: '1px solid var(--color-border-subtle)',
              borderRadius: 'var(--radius-md)',
              fontSize: 'var(--text-sm)', cursor: 'pointer',
              transition: 'all var(--transition-fast)',
            }}
          >
            Dismiss
          </button>
        )}
      </div>
    </div>
  )
}
