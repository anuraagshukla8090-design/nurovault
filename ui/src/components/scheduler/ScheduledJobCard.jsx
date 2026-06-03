/**
 * ScheduledJobCard — Summary card for a single scheduled job
 * ===========================================================
 * Shows: name, schedule, next run, last result, run count.
 * Actions: Trigger now, Pause/Resume, Delete.
 */

const SCHEDULE_ICONS = {
  cron: '🕐', interval: '🔄', once: '1️⃣', event_driven: '⚡',
}

const RUN_STATUS_COLORS = {
  completed: 'var(--color-success, #10b981)',
  failed: 'var(--color-critical)',
  skipped: 'var(--color-text-muted)',
  pending_approval: 'var(--color-accent)',
  executing: '#f59e0b',
  cancelled: 'var(--color-text-muted)',
}

function formatNextRun(isoStr) {
  if (!isoStr) return 'Not scheduled'
  const diff = new Date(isoStr) - Date.now()
  if (diff < 0) return 'Overdue'
  if (diff < 60000) return 'In < 1 min'
  if (diff < 3600000) return `In ${Math.floor(diff / 60000)}m`
  if (diff < 86400000) return `In ${Math.floor(diff / 3600000)}h`
  return `In ${Math.floor(diff / 86400000)}d`
}

function scheduleLabel(schedule) {
  if (!schedule) return ''
  switch (schedule.schedule_type) {
    case 'cron':         return `Cron: ${schedule.cron}`
    case 'interval':     return `Every ${Math.floor((schedule.interval_seconds || 0) / 60)}m`
    case 'once':         return 'Once'
    case 'event_driven': return `On: ${schedule.trigger_event}${schedule.file_pattern ? ` (${schedule.file_pattern})` : ''}`
    default:             return schedule.schedule_type
  }
}

export function ScheduledJobCard({ job, onTrigger, onPause, onResume, onDelete }) {
  const isPaused = !job.enabled || job.status === 'paused'
  const icon = SCHEDULE_ICONS[job.schedule?.schedule_type] ?? '🕐'

  return (
    <div style={{
      background: 'var(--color-bg-surface)',
      border: '1px solid var(--color-border-subtle)',
      borderRadius: 'var(--radius-lg)',
      padding: 'var(--space-4)',
      display: 'flex', flexDirection: 'column', gap: 'var(--space-3)',
      opacity: isPaused ? 0.7 : 1,
      transition: 'opacity var(--transition-fast)',
    }}>
      {/* Header row */}
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 'var(--space-3)' }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 4, flexWrap: 'wrap' }}>
            <span style={{ fontSize: '1rem', flexShrink: 0 }}>{icon}</span>
            <span style={{
              fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-sm)',
              color: 'var(--color-text-primary)',
              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}>{job.name}</span>
            {isPaused && (
              <span style={{
                fontSize: 'var(--text-xs)', padding: '1px 6px', borderRadius: 'var(--radius-full)',
                background: 'var(--color-bg-elevated)', color: 'var(--color-text-muted)',
                border: '1px solid var(--color-border-subtle)', flexShrink: 0,
              }}>Paused</span>
            )}
            {job.auto_execute && (
              <span style={{
                fontSize: 'var(--text-xs)', padding: '1px 6px', borderRadius: 'var(--radius-full)',
                background: 'rgba(245,158,11,0.12)', color: '#f59e0b',
                border: '1px solid rgba(245,158,11,0.3)', flexShrink: 0,
              }}>Auto-execute</span>
            )}
          </div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
            {scheduleLabel(job.schedule)}
          </div>
        </div>
        {/* Actions */}
        <div style={{ display: 'flex', gap: 'var(--space-1)', flexShrink: 0 }}>
          <button className="btn btn-ghost btn-sm" onClick={() => onTrigger(job.job_id)}
            title="Trigger now" style={{ fontSize: 'var(--text-xs)' }}>▶</button>
          {isPaused
            ? <button className="btn btn-ghost btn-sm" onClick={() => onResume(job.job_id)}
                title="Resume" style={{ fontSize: 'var(--text-xs)' }}>▷</button>
            : <button className="btn btn-ghost btn-sm" onClick={() => onPause(job.job_id)}
                title="Pause" style={{ fontSize: 'var(--text-xs)' }}>⏸</button>
          }
          <button className="btn btn-ghost btn-sm" onClick={() => onDelete(job.job_id)}
            title="Delete" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-critical)' }}>✕</button>
        </div>
      </div>

      {/* Goal */}
      <div style={{
        padding: 'var(--space-2) var(--space-3)', background: 'var(--color-bg-base)',
        borderRadius: 'var(--radius-md)', fontSize: 'var(--text-xs)',
        color: 'var(--color-text-secondary)', fontStyle: 'italic',
      }}>&ldquo;{job.goal}&rdquo;</div>

      {/* Stats */}
      <div style={{ display: 'flex', gap: 'var(--space-4)', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', flexWrap: 'wrap' }}>
        <div>
          <div style={{ color: 'var(--color-text-secondary)' }}>Next run</div>
          <div style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>
            {formatNextRun(job.next_run_at)}
          </div>
        </div>
        <div>
          <div style={{ color: 'var(--color-text-secondary)' }}>Runs</div>
          <div style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>{job.run_count}</div>
        </div>
        {job.last_run_status && (
          <div>
            <div style={{ color: 'var(--color-text-secondary)' }}>Last</div>
            <div style={{ fontWeight: 'var(--weight-medium)', color: RUN_STATUS_COLORS[job.last_run_status] ?? 'var(--color-text-muted)' }}>
              {job.last_run_status}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
