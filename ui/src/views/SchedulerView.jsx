/**
 * SchedulerView — Long-Running Agent Runtime dashboard
 * =====================================================
 * Two-tab layout:
 *   Tab 1: Schedules — job list + schedule builder + run history
 *   Tab 2: Monitoring — monitoring rules + proactive suggestions
 *
 * All mutations go through the preview → approve → execute flow:
 * - Creating a job with auto_execute=false (default) → DRAFT plan
 * - User approves in AgentView before anything runs
 */

import { useState } from 'react'
import { useParams } from 'react-router-dom'
import {
  useScheduledJobs,
  useAllRuns,
  useMonitoringRules,
  useProactiveSuggestions,
  useCreateJob,
  useDeleteJob,
  usePauseJob,
  useResumeJob,
  useTriggerJob,
  useDeleteRule,
  useDismissSuggestion,
  useAcceptSuggestion,
} from '../hooks/useScheduler.js'
import { ScheduledJobCard } from '../components/scheduler/ScheduledJobCard.jsx'
import { ScheduleBuilder } from '../components/scheduler/ScheduleBuilder.jsx'
import { JobHistoryList } from '../components/scheduler/JobHistoryList.jsx'
import { MonitoringRuleCard } from '../components/scheduler/MonitoringRuleCard.jsx'
import { ProactiveSuggestions } from '../components/scheduler/ProactiveSuggestions.jsx'

const TAB_SCHEDULES = 'schedules'
const TAB_MONITORING = 'monitoring'

function TabButton({ id, label, isActive, badge, onClick }) {
  return (
    <button
      id={id}
      onClick={onClick}
      style={{
        padding: 'var(--space-2) var(--space-4)',
        borderRadius: 'var(--radius-md)',
        border: 'none',
        background: isActive ? 'var(--color-accent-glow)' : 'transparent',
        color: isActive ? 'var(--color-accent)' : 'var(--color-text-muted)',
        fontWeight: isActive ? 'var(--weight-semibold)' : 'var(--weight-normal)',
        fontSize: 'var(--text-sm)',
        cursor: 'pointer',
        display: 'flex', alignItems: 'center', gap: 'var(--space-2)',
        transition: 'all var(--transition-fast)',
      }}
    >
      {label}
      {badge > 0 && (
        <span style={{
          background: 'var(--color-accent)',
          color: '#fff',
          fontSize: 'var(--text-xs)',
          borderRadius: 'var(--radius-full)',
          padding: '0 6px',
          fontWeight: 'var(--weight-bold)',
          minWidth: 18,
          textAlign: 'center',
        }}>{badge}</span>
      )}
    </button>
  )
}

export function SchedulerView() {
  const { workspaceId } = useParams()
  const [activeTab, setActiveTab] = useState(TAB_SCHEDULES)
  const [showBuilder, setShowBuilder] = useState(false)

  // Data
  const { data: jobsData, isLoading: jobsLoading } = useScheduledJobs(workspaceId)
  const { data: runsData, isLoading: runsLoading } = useAllRuns(workspaceId, { limit: 30 })
  const { data: rulesData, isLoading: rulesLoading } = useMonitoringRules(workspaceId)
  const { data: suggestionsData, isLoading: suggestionsLoading } = useProactiveSuggestions(workspaceId)

  const jobs = jobsData?.jobs ?? []
  const runs = runsData?.runs ?? []
  const rules = rulesData?.rules ?? []
  const suggestions = suggestionsData?.suggestions ?? []

  // Mutations
  const createJob = useCreateJob(workspaceId)
  const deleteJob = useDeleteJob(workspaceId)
  const pauseJob = usePauseJob(workspaceId)
  const resumeJob = useResumeJob(workspaceId)
  const triggerJob = useTriggerJob(workspaceId)
  const deleteRule = useDeleteRule(workspaceId)
  const dismissSuggestion = useDismissSuggestion(workspaceId)
  const acceptSuggestion = useAcceptSuggestion(workspaceId)

  const handleCreateJob = async (body) => {
    try {
      await createJob.mutateAsync(body)
      setShowBuilder(false)
    } catch (err) {
      console.error('Failed to create job:', err)
    }
  }

  const handleAcceptSuggestion = async (suggestion) => {
    try {
      await acceptSuggestion.mutateAsync(suggestion.suggestion_id)
    } catch (err) {
      console.error('Failed to accept suggestion:', err)
    }
  }

  return (
    <div id="scheduler-view" style={{
      display: 'flex', flexDirection: 'column', gap: 'var(--space-4)',
      maxWidth: 900, margin: '0 auto', width: '100%',
    }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--space-4)', flexWrap: 'wrap' }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 'var(--text-xl)', fontWeight: 'var(--weight-bold)', color: 'var(--color-text-primary)' }}>
            🕐 Scheduled Workflows
          </h1>
          <p style={{ margin: '4px 0 0', fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
            Recurring agent goals, workspace monitoring, and proactive suggestions.
          </p>
        </div>
        {activeTab === TAB_SCHEDULES && !showBuilder && (
          <button id="scheduler-create-btn" className="btn btn-primary btn-sm"
            onClick={() => setShowBuilder(true)}>
            + New Schedule
          </button>
        )}
      </div>

      {/* Tabs */}
      <div style={{ display: 'flex', gap: 'var(--space-1)', padding: 'var(--space-1)', background: 'var(--color-bg-base)', borderRadius: 'var(--radius-lg)', alignSelf: 'flex-start' }}>
        <TabButton
          id="scheduler-tab-schedules"
          label="Schedules"
          isActive={activeTab === TAB_SCHEDULES}
          badge={jobs.length}
          onClick={() => setActiveTab(TAB_SCHEDULES)}
        />
        <TabButton
          id="scheduler-tab-monitoring"
          label="Monitoring"
          isActive={activeTab === TAB_MONITORING}
          badge={suggestions.length}
          onClick={() => setActiveTab(TAB_MONITORING)}
        />
      </div>

      {/* ── Schedules Tab ─────────────────────────────────────────────── */}
      {activeTab === TAB_SCHEDULES && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>

          {/* Schedule builder */}
          {showBuilder && (
            <div style={{
              background: 'var(--color-bg-surface)', border: '1px solid var(--color-border-subtle)',
              borderRadius: 'var(--radius-xl)', padding: 'var(--space-5)',
            }}>
              <h2 style={{ margin: '0 0 var(--space-4)', fontSize: 'var(--text-base)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                Create Scheduled Workflow
              </h2>
              <ScheduleBuilder
                onSubmit={handleCreateJob}
                isSubmitting={createJob.isPending}
                onCancel={() => setShowBuilder(false)}
              />
            </div>
          )}

          {/* Job limit info */}
          {jobs.length > 0 && (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                {jobs.length}/10 active jobs
              </span>
              <div style={{
                width: 100, height: 4, borderRadius: 2,
                background: 'var(--color-border-subtle)', overflow: 'hidden',
              }}>
                <div style={{
                  width: `${(jobs.length / 10) * 100}%`, height: '100%',
                  background: jobs.length >= 8 ? 'var(--color-critical)' : 'var(--color-accent)',
                  borderRadius: 2, transition: 'width var(--transition-base)',
                }} />
              </div>
            </div>
          )}

          {/* Job list */}
          {jobsLoading ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
              {[1,2,3].map(i => (
                <div key={i} style={{ height: 120, borderRadius: 'var(--radius-lg)', background: 'var(--color-bg-elevated)', animation: 'pulse 1.5s ease infinite' }} />
              ))}
            </div>
          ) : jobs.length === 0 && !showBuilder ? (
            <div style={{
              padding: 'var(--space-8)', textAlign: 'center',
              background: 'var(--color-bg-surface)', borderRadius: 'var(--radius-xl)',
              border: '1px dashed var(--color-border-subtle)',
            }}>
              <div style={{ fontSize: '2rem', marginBottom: 'var(--space-3)', opacity: 0.4 }}>🕐</div>
              <div style={{ fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', marginBottom: 'var(--space-1)' }}>
                No scheduled workflows yet
              </div>
              <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)', marginBottom: 'var(--space-4)' }}>
                Create a recurring goal like "clean Downloads every Sunday" and let the agent handle it.
              </div>
              <button id="scheduler-empty-create-btn" className="btn btn-primary btn-sm"
                onClick={() => setShowBuilder(true)}>
                + Create First Schedule
              </button>
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
              {jobs.map(job => (
                <ScheduledJobCard
                  key={job.job_id}
                  job={job}
                  onTrigger={(id) => triggerJob.mutate(id)}
                  onPause={(id) => pauseJob.mutate(id)}
                  onResume={(id) => resumeJob.mutate(id)}
                  onDelete={(id) => {
                    if (window.confirm('Cancel this scheduled job?')) deleteJob.mutate(id)
                  }}
                />
              ))}
            </div>
          )}

          {/* Run history */}
          {runs.length > 0 && (
            <div style={{
              background: 'var(--color-bg-surface)', border: '1px solid var(--color-border-subtle)',
              borderRadius: 'var(--radius-xl)', overflow: 'hidden',
            }}>
              <div style={{ padding: 'var(--space-4) var(--space-4) var(--space-2)', borderBottom: '1px solid var(--color-border-subtle)' }}>
                <h2 style={{ margin: 0, fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                  Recent Runs
                </h2>
              </div>
              <JobHistoryList runs={runs} isLoading={runsLoading} />
            </div>
          )}
        </div>
      )}

      {/* ── Monitoring Tab ────────────────────────────────────────────── */}
      {activeTab === TAB_MONITORING && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>

          {/* Proactive suggestions */}
          <div>
            <h2 style={{ margin: '0 0 var(--space-3)', fontSize: 'var(--text-base)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              🤖 Agent Suggestions
            </h2>
            <p style={{ margin: '0 0 var(--space-3)', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              The agent notices patterns in your workspace and suggests automated workflows.
              Accept to create a scheduled job, or dismiss to hide.
            </p>
            <ProactiveSuggestions
              suggestions={suggestions}
              isLoading={suggestionsLoading}
              onAccept={handleAcceptSuggestion}
              onDismiss={(id) => dismissSuggestion.mutate(id)}
            />
          </div>

          {/* Monitoring rules */}
          <div>
            <h2 style={{ margin: '0 0 var(--space-3)', fontSize: 'var(--text-base)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              📊 Monitoring Rules
            </h2>
            <p style={{ margin: '0 0 var(--space-3)', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              Rules that watch your workspace and take action when conditions are met.
            </p>
            {rulesLoading ? (
              <div style={{ height: 80, borderRadius: 'var(--radius-lg)', background: 'var(--color-bg-elevated)', animation: 'pulse 1.5s ease infinite' }} />
            ) : rules.length === 0 ? (
              <div style={{
                padding: 'var(--space-5)', textAlign: 'center', fontSize: 'var(--text-sm)',
                color: 'var(--color-text-muted)', background: 'var(--color-bg-surface)',
                borderRadius: 'var(--radius-lg)', border: '1px dashed var(--color-border-subtle)',
              }}>
                <div style={{ fontSize: '1.5rem', marginBottom: 'var(--space-2)', opacity: 0.4 }}>📊</div>
                No monitoring rules configured. Rules are created automatically by the agent or via the API.
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
                {rules.map(rule => (
                  <MonitoringRuleCard
                    key={rule.rule_id}
                    rule={rule}
                    onDelete={(id) => {
                      if (window.confirm('Delete this monitoring rule?')) deleteRule.mutate(id)
                    }}
                  />
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
