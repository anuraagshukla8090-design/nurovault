/**
 * UndoPanel — Per-step and bulk undo controls after plan completion
 */

export function UndoPanel({ undoableSteps = [], onUndoStep, onUndoAll, isUndoingAll, undoingStepId }) {
  if (undoableSteps.length === 0) return null

  return (
    <div style={{
      background: 'var(--color-bg-surface)',
      border: '1px solid var(--color-border-subtle)',
      borderRadius: 'var(--radius-lg)',
      overflow: 'hidden',
    }}>
      <div style={{
        padding: 'var(--space-3) var(--space-4)',
        borderBottom: '1px solid var(--color-border-subtle)',
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        background: 'var(--color-bg-elevated)',
      }}>
        <div style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
          ↩ Undo Actions
        </div>
        {undoableSteps.length > 1 && (
          <button
            className="btn btn-secondary btn-sm"
            onClick={onUndoAll}
            disabled={isUndoingAll}
          >
            {isUndoingAll ? 'Undoing…' : `↩ Undo All (${undoableSteps.length})`}
          </button>
        )}
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 0 }}>
        {undoableSteps.map(step => (
          <div key={step.step_id} style={{
            display: 'flex', alignItems: 'center', justifyContent: 'space-between',
            padding: 'var(--space-3) var(--space-4)',
            borderBottom: '1px solid var(--color-border-subtle)',
          }}>
            <div>
              <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontWeight: 'var(--weight-medium)' }}>
                {step.tool_name}
              </div>
              {step.affected_file_count > 0 && (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                  {step.affected_file_count} file{step.affected_file_count !== 1 ? 's' : ''} affected
                </div>
              )}
            </div>
            <button
              className="btn btn-ghost btn-sm"
              onClick={() => onUndoStep(step.step_id)}
              disabled={isUndoingAll || undoingStepId === step.step_id}
              style={{ fontSize: 'var(--text-xs)' }}
            >
              {undoingStepId === step.step_id ? '↩…' : '↩ Undo'}
            </button>
          </div>
        ))}
      </div>
    </div>
  )
}
