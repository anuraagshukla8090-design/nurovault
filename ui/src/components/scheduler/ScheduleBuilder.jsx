/**
 * ScheduleBuilder — Form to create a scheduled agent job
 * ========================================================
 * Non-technical UX: friendly schedule presets convert to cron/interval.
 * Users never see raw cron expressions.
 */

import { useState } from 'react'

const SCHEDULE_PRESETS = [
  { label: 'Every day at midnight',  type: 'cron', cron: '0 0 * * *',    icon: '🌙' },
  { label: 'Every Sunday at 9am',    type: 'cron', cron: '0 9 * * 0',    icon: '📅' },
  { label: 'Weekdays at 6pm',        type: 'cron', cron: '0 18 * * 1-5', icon: '🏢' },
  { label: '1st of every month',     type: 'cron', cron: '0 0 1 * *',    icon: '📆' },
  { label: 'Every 6 hours',          type: 'interval', interval_seconds: 21600, icon: '⏱' },
  { label: 'When a PDF arrives',     type: 'event_driven', trigger_event: 'file.created', file_pattern: '*.pdf', icon: '📄' },
  { label: 'When any file is added', type: 'event_driven', trigger_event: 'file.created', file_pattern: null, icon: '📁' },
  { label: 'Run once now',           type: 'once', icon: '1️⃣' },
]

const GOAL_EXAMPLES = [
  'Clean my downloads folder',
  'Archive screenshots older than 90 days',
  'Organize invoices by year',
  'Remove duplicate photos',
  'Group PDFs by topic',
]

export function ScheduleBuilder({ onSubmit, isSubmitting, onCancel }) {
  const [name, setName] = useState('')
  const [goal, setGoal] = useState('')
  const [selectedPreset, setSelectedPreset] = useState(null)
  const [autoExecute, setAutoExecute] = useState(false)
  const [errors, setErrors] = useState({})

  const validate = () => {
    const e = {}
    if (!name.trim()) e.name = 'Name is required'
    if (!goal.trim() || goal.trim().length < 3) e.goal = 'Goal must be at least 3 characters'
    if (selectedPreset === null) e.schedule = 'Select a schedule'
    return e
  }

  const handleSubmit = (e) => {
    e.preventDefault()
    const errs = validate()
    if (Object.keys(errs).length > 0) { setErrors(errs); return }
    const preset = SCHEDULE_PRESETS[selectedPreset]
    onSubmit({
      name: name.trim(),
      goal: goal.trim(),
      schedule: {
        schedule_type: preset.type,
        cron: preset.cron ?? null,
        interval_seconds: preset.interval_seconds ?? null,
        trigger_event: preset.trigger_event ?? null,
        file_pattern: preset.file_pattern ?? null,
      },
      auto_execute: autoExecute,
    })
  }

  return (
    <form id="schedule-builder-form" onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
      {/* Name */}
      <div>
        <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-secondary)', marginBottom: 'var(--space-1)' }}>
          Job name
        </label>
        <input id="schedule-builder-name" type="text" value={name}
          onChange={e => { setName(e.target.value); setErrors(p => ({ ...p, name: undefined })) }}
          placeholder="e.g. Clean Downloads every Sunday"
          style={{ width: '100%', fontSize: 'var(--text-sm)' }}
        />
        {errors.name && <div style={{ color: 'var(--color-critical)', fontSize: 'var(--text-xs)', marginTop: 4 }}>{errors.name}</div>}
      </div>

      {/* Goal */}
      <div>
        <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-secondary)', marginBottom: 'var(--space-1)' }}>
          Goal <span style={{ color: 'var(--color-text-muted)', fontWeight: 'normal' }}>(what should the agent do?)</span>
        </label>
        <input id="schedule-builder-goal" type="text" value={goal}
          onChange={e => { setGoal(e.target.value); setErrors(p => ({ ...p, goal: undefined })) }}
          placeholder="e.g. archive old screenshots"
          style={{ width: '100%', fontSize: 'var(--text-sm)' }}
        />
        <div style={{ display: 'flex', gap: 'var(--space-1)', flexWrap: 'wrap', marginTop: 'var(--space-2)' }}>
          {GOAL_EXAMPLES.map(ex => (
            <button key={ex} type="button" onClick={() => setGoal(ex)} style={{
              padding: '2px 10px', borderRadius: 'var(--radius-full)', fontSize: 'var(--text-xs)',
              color: 'var(--color-text-muted)', background: 'var(--color-bg-elevated)',
              border: '1px solid var(--color-border-subtle)', cursor: 'pointer',
            }}>{ex}</button>
          ))}
        </div>
        {errors.goal && <div style={{ color: 'var(--color-critical)', fontSize: 'var(--text-xs)', marginTop: 4 }}>{errors.goal}</div>}
      </div>

      {/* Schedule picker */}
      <div>
        <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-secondary)', marginBottom: 'var(--space-2)' }}>
          When should this run?
        </label>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 'var(--space-2)' }}>
          {SCHEDULE_PRESETS.map((preset, i) => (
            <button key={i} type="button"
              onClick={() => { setSelectedPreset(i); setErrors(p => ({ ...p, schedule: undefined })) }}
              style={{
                padding: 'var(--space-3)', borderRadius: 'var(--radius-md)', textAlign: 'left', cursor: 'pointer',
                border: `1.5px solid ${selectedPreset === i ? 'var(--color-accent)' : 'var(--color-border-subtle)'}`,
                background: selectedPreset === i ? 'var(--color-accent-glow)' : 'var(--color-bg-base)',
                transition: 'all var(--transition-fast)',
              }}
            >
              <div style={{ fontSize: '1rem', marginBottom: 2 }}>{preset.icon}</div>
              <div style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)', color: selectedPreset === i ? 'var(--color-accent)' : 'var(--color-text-secondary)' }}>
                {preset.label}
              </div>
            </button>
          ))}
        </div>
        {errors.schedule && <div style={{ color: 'var(--color-critical)', fontSize: 'var(--text-xs)', marginTop: 4 }}>{errors.schedule}</div>}
      </div>

      {/* Auto-execute toggle */}
      <div style={{
        padding: 'var(--space-3)',
        background: autoExecute ? 'rgba(245,158,11,0.06)' : 'var(--color-bg-base)',
        border: `1px solid ${autoExecute ? 'rgba(245,158,11,0.25)' : 'var(--color-border-subtle)'}`,
        borderRadius: 'var(--radius-md)', transition: 'all var(--transition-fast)',
      }}>
        <label style={{ display: 'flex', gap: 'var(--space-3)', alignItems: 'flex-start', cursor: 'pointer' }}>
          <input id="schedule-builder-auto-execute" type="checkbox" checked={autoExecute}
            onChange={e => setAutoExecute(e.target.checked)}
            style={{ marginTop: 2, flexShrink: 0, width: 'auto' }}
          />
          <div>
            <div style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: autoExecute ? '#f59e0b' : 'var(--color-text-primary)' }}>
              Auto-execute plans <span style={{ fontSize: 'var(--text-xs)', fontWeight: 'normal', color: 'var(--color-text-muted)' }}>(optional)</span>
            </div>
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
              {autoExecute
                ? '⚠ Plans run automatically — still subject to the 200-file safety limit.'
                : 'Plans are created as Drafts — you approve before anything runs.'}
            </div>
          </div>
        </label>
      </div>

      {/* Form actions */}
      <div style={{ display: 'flex', gap: 'var(--space-3)', justifyContent: 'flex-end' }}>
        {onCancel && <button type="button" className="btn btn-secondary btn-sm" onClick={onCancel}>Cancel</button>}
        <button type="submit" className="btn btn-primary btn-sm" disabled={isSubmitting}>
          {isSubmitting ? '…Creating' : '🕐 Create Schedule'}
        </button>
      </div>
    </form>
  )
}
