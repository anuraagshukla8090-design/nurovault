/**
 * PlanCard — Full plan preview with goal, rationale, steps, and actions
 * =====================================================================
 * Shows the DRAFT plan for user review before any execution.
 * Actions: Approve, Cancel. Safety: Approve only visible after reading steps.
 */

import { AgentStatusBadge } from './AgentStatusBadge.jsx'

const GOAL_TYPE_LABELS = {
  organize_folder:    '📁 Organize Folder',
  archive_old:        '📦 Archive Old',
  group_by_topic:     '🗂 Group by Topic',
  remove_duplicates:  '🔍 Remove Duplicates',
  prepare_for_sharing:'🤝 Prepare for Sharing',
  rename_batch:       '✏ Rename Batch',
  general_cleanup:    '🧹 General Cleanup',
  unknown:            '❓ Unknown',
}

const TOOL_ICONS = {
  analyze_workspace:      '🔬',
  search_files:           '🔍',
  find_duplicates:        '🔄',
  get_recommendations:    '💡',
  create_rename_session:  '✏',
  group_files_by_type:    '🗂',
  group_files_by_date:    '📅',
  find_files_by_age:      '⏰',
  find_files_by_pattern:  '🔎',
  get_workspace_memory:   '🧠',
}

export function PlanCard({
  plan,
  onApprove,
  onCancel,
  isApproving,
  isCancelling,
  overrideLimit = false,
  onOverrideLimitChange,
}) {
  if (!plan) return null
  const goalLabel = GOAL_TYPE_LABELS[plan.parsed_goal?.goal_type] ?? plan.parsed_goal?.goal_type
  const canApprove = plan.status === 'draft'
  const canCancel = plan.status === 'draft' || plan.status === 'approved'
  const isLarge = plan.estimated_file_count > 200

  return (
    <div style={{
      background: 'var(--color-bg-surface)',
      border: '1px solid var(--color-border-subtle)',
      borderRadius: 'var(--radius-lg)',
      overflow: 'hidden',
      animation: 'fadeIn 200ms ease',
    }}>
      {/* Header */}
      <div style={{
        padding: 'var(--space-5)',
        borderBottom: '1px solid var(--color-border-subtle)',
        background: 'linear-gradient(135deg, var(--color-bg-elevated) 0%, var(--color-bg-surface) 100%)',
      }}>
        <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 'var(--space-3)', marginBottom: 'var(--space-3)' }}>
          <div style={{ flex: 1 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 'var(--space-2)' }}>
              <span style={{
                fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)',
                color: 'var(--color-accent)', background: 'var(--color-accent-glow)',
                padding: '2px 8px', borderRadius: 'var(--radius-full)',
              }}>{goalLabel}</span>
              <AgentStatusBadge status={plan.status} />
            </div>
            <div style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', lineHeight: 1.3 }}>
              &ldquo;{plan.goal}&rdquo;
            </div>
          </div>
          <div style={{ textAlign: 'right', flexShrink: 0 }}>
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Est. files</div>
            <div style={{ fontSize: 'var(--text-xl)', fontWeight: 'var(--weight-bold)', color: isLarge ? 'var(--color-warning, #f59e0b)' : 'var(--color-text-primary)' }}>
              {plan.estimated_file_count > 0 ? `~${plan.estimated_file_count}` : 'Analysis'}
            </div>
          </div>
        </div>

        {/* Rationale */}
        <div style={{
          padding: 'var(--space-3)',
          background: 'var(--color-bg-base)',
          borderRadius: 'var(--radius-md)',
          border: '1px solid var(--color-border-subtle)',
        }}>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', fontWeight: 'var(--weight-medium)', marginBottom: 4 }}>💭 Agent rationale</div>
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.6 }}>{plan.rationale}</div>
        </div>
      </div>

      {/* Steps list */}
      <div style={{ padding: 'var(--space-4) var(--space-5)' }}>
        <div style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase', letterSpacing: '0.08em', marginBottom: 'var(--space-3)' }}>
          {plan.step_count} Steps Planned
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
          {plan.steps?.map((step, i) => (
            <div key={step.step_id} style={{
              display: 'flex', alignItems: 'flex-start', gap: 'var(--space-3)',
              padding: 'var(--space-3)',
              background: 'var(--color-bg-base)',
              borderRadius: 'var(--radius-md)',
              border: '1px solid var(--color-border-subtle)',
            }}>
              <div style={{
                width: 28, height: 28, flexShrink: 0,
                borderRadius: 'var(--radius-md)',
                background: 'var(--color-bg-elevated)',
                border: '1px solid var(--color-border)',
                display: 'flex', alignItems: 'center', justifyContent: 'center',
                fontSize: '0.9rem',
              }}>
                {TOOL_ICONS[step.tool_name] ?? '🔧'}
              </div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 2 }}>
                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', fontFamily: 'var(--font-mono)' }}>
                    {i + 1}.
                  </span>
                  <span style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>
                    {step.description}
                  </span>
                </div>
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', fontFamily: 'var(--font-mono)' }}>
                  {step.tool_name}
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Large file count warning */}
      {isLarge && canApprove && (
        <div style={{
          margin: '0 var(--space-5)',
          padding: 'var(--space-3)',
          background: 'rgba(245,158,11,0.08)',
          border: '1px solid rgba(245,158,11,0.3)',
          borderRadius: 'var(--radius-md)',
          marginBottom: 'var(--space-4)',
        }}>
          <label style={{ display: 'flex', alignItems: 'flex-start', gap: 'var(--space-2)', cursor: 'pointer', color: '#f59e0b', fontSize: 'var(--text-sm)' }}>
            <input
              type="checkbox"
              checked={overrideLimit}
              onChange={e => onOverrideLimitChange?.(e.target.checked)}
              style={{ marginTop: 2, width: 'auto', flexShrink: 0 }}
            />
            <span>
              ⚠ This plan affects <strong>{plan.estimated_file_count}</strong> files (over the default limit of 200).
              Check this box to confirm you want to proceed with the full scope.
            </span>
          </label>
        </div>
      )}

      {/* Actions */}
      {(canApprove || canCancel) && (
        <div style={{
          padding: 'var(--space-4) var(--space-5)',
          borderTop: '1px solid var(--color-border-subtle)',
          display: 'flex', gap: 'var(--space-3)', justifyContent: 'flex-end',
        }}>
          {canCancel && (
            <button
              className="btn btn-secondary btn-sm"
              onClick={onCancel}
              disabled={isCancelling}
            >
              {isCancelling ? 'Cancelling…' : '✕ Cancel'}
            </button>
          )}
          {canApprove && (
            <button
              className="btn btn-primary btn-sm"
              onClick={onApprove}
              disabled={isApproving || (isLarge && !overrideLimit)}
            >
              {isApproving ? (
                <><span className="spinner" style={{ width: 12, height: 12, borderWidth: 1.5 }} /> Approving…</>
              ) : '✓ Approve Plan'}
            </button>
          )}
        </div>
      )}
    </div>
  )
}
