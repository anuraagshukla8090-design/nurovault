/**
 * StepTimeline — Live step-by-step execution timeline
 * ====================================================
 * Renders plan steps as a vertical timeline.
 * Receives live step state updates from useAgentStream (WS events).
 * Each completed step shows its undo_id and an Undo button.
 */

import { AgentStatusBadge } from './AgentStatusBadge.jsx'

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

function msElapsed(startedAt, completedAt) {
  if (!startedAt || !completedAt) return null
  const ms = completedAt - startedAt
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`
}

export function StepTimeline({ steps = [], stepStates = {}, onUndo, undoingStepId }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 0 }}>
      {steps.map((step, i) => {
        const live = stepStates[step.step_id] ?? {}
        const status = live.status ?? step.status ?? 'pending'
        const isRunning = status === 'running'
        const isCompleted = status === 'completed'
        const isFailed = status === 'failed'
        const isDone = isCompleted || isFailed
        const elapsed = isDone ? msElapsed(live.started_at, live.completed_at) : null
        const undoId = live.undo_id ?? step.undo_id
        const isLast = i === steps.length - 1

        return (
          <div key={step.step_id} style={{ display: 'flex', gap: 'var(--space-3)', position: 'relative' }}>
            {/* Vertical line */}
            {!isLast && (
              <div style={{
                position: 'absolute', left: 13, top: 36, bottom: 0, width: 2,
                background: isCompleted ? 'var(--color-accent)' : 'var(--color-border-subtle)',
                transition: 'background 0.5s ease',
              }} />
            )}

            {/* Status dot */}
            <div style={{ flexShrink: 0, paddingTop: 'var(--space-3)', zIndex: 1 }}>
              <div style={{
                width: 28, height: 28,
                borderRadius: '50%',
                display: 'flex', alignItems: 'center', justifyContent: 'center',
                fontSize: '0.85rem',
                background: isCompleted ? 'var(--color-accent)' : isFailed ? 'var(--color-critical-dim)' : isRunning ? 'rgba(245,158,11,0.15)' : 'var(--color-bg-elevated)',
                border: `2px solid ${isCompleted ? 'var(--color-accent)' : isFailed ? 'var(--color-critical)' : isRunning ? '#f59e0b' : 'var(--color-border)'}`,
                transition: 'all 0.4s ease',
                animation: isRunning ? 'pulse 1s ease infinite' : 'none',
              }}>
                {isCompleted ? '✓' : isFailed ? '✕' : TOOL_ICONS[step.tool_name] ?? '○'}
              </div>
            </div>

            {/* Content */}
            <div style={{
              flex: 1, paddingBottom: 'var(--space-4)',
              paddingTop: 'var(--space-3)',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap', marginBottom: 4 }}>
                <span style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)', fontSize: 'var(--text-sm)' }}>
                  {step.description}
                </span>
                {isDone && <AgentStatusBadge status={status} size="xs" />}
                {isRunning && <AgentStatusBadge status="running" size="xs" />}
                {elapsed && (
                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', fontFamily: 'var(--font-mono)' }}>
                    {elapsed}
                  </span>
                )}
              </div>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', fontFamily: 'var(--font-mono)', marginBottom: 4 }}>
                {step.tool_name}
              </div>

              {/* Live file count */}
              {isCompleted && (live.affected_file_count ?? 0) > 0 && (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                  Affected {live.affected_file_count} file{live.affected_file_count !== 1 ? 's' : ''}
                </div>
              )}

              {/* Error */}
              {isFailed && (live.error ?? step.error) && (
                <div style={{
                  marginTop: 4, padding: '4px 8px',
                  background: 'var(--color-critical-dim)',
                  borderRadius: 'var(--radius-sm)',
                  fontSize: 'var(--text-xs)', color: 'var(--color-critical)',
                  fontFamily: 'var(--font-mono)',
                }}>
                  {live.error ?? step.error}
                </div>
              )}

              {/* Undo button */}
              {isCompleted && undoId && onUndo && (
                <button
                  className="btn btn-ghost btn-sm"
                  onClick={() => onUndo(step.step_id)}
                  disabled={undoingStepId === step.step_id}
                  style={{ marginTop: 'var(--space-2)', fontSize: 'var(--text-xs)' }}
                >
                  {undoingStepId === step.step_id ? 'Undoing…' : '↩ Undo this step'}
                </button>
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}
