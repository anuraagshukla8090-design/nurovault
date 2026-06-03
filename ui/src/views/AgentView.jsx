/**
 * AgentView — Full-page semi-autonomous workspace agent UI
 * =========================================================
 * Three-column layout:
 *   Left:   PlanHistoryList (session browser — past + current plans)
 *   Center: Plan detail — PlanCard → StepTimeline → UndoPanel / ReplanBar
 *   Right:  AgentActivityFeed (real-time WS event log)
 *
 * Flow:
 *   1. User types goal in GoalInput → POST /agent/plan → DRAFT
 *   2. PlanCard shows steps + rationale → user clicks Approve
 *   3. POST /approve → APPROVED
 *   4. User clicks Execute → ExecutionProgress + live StepTimeline via WS
 *   5. POST /execute completes → UndoPanel appears (if any undoable steps)
 *   6. On failure/cancel → ReplanBar appears
 *
 * Safety:
 *   - Approve and Execute are always two separate explicit actions
 *   - Cancel is always visible during execution
 *   - Every completed step shows its undo button
 */

import { useState, useCallback, useEffect } from 'react'
import { useParams } from 'react-router-dom'
import { PageContainer } from '../components/layout/AppShell.jsx'
import { GoalInput } from '../components/agent/GoalInput.jsx'
import { PlanCard } from '../components/agent/PlanCard.jsx'
import { StepTimeline } from '../components/agent/StepTimeline.jsx'
import { ExecutionProgress } from '../components/agent/ExecutionProgress.jsx'
import { AgentActivityFeed } from '../components/agent/AgentActivityFeed.jsx'
import { PlanHistoryList } from '../components/agent/PlanHistoryList.jsx'
import { ToolInspector } from '../components/agent/ToolInspector.jsx'
import { UndoPanel } from '../components/agent/UndoPanel.jsx'
import { ReplanBar } from '../components/agent/ReplanBar.jsx'
import { AgentStatusBadge } from '../components/agent/AgentStatusBadge.jsx'

import {
  useAgentPlans,
  useAgentPlan,
  useAgentTools,
  useAgentUndoList,
  useCreatePlan,
  useApprovePlan,
  useExecutePlan,
  useCancelPlan,
  useReplanGoal,
  useUndoStep,
} from '../hooks/useAgent.js'
import { useAgentStream } from '../hooks/useAgentStream.js'

// ── Execution state machine ────────────────────────────────────────────────

function useExecutionState(workspaceId, planId) {
  const executeMutation = useExecutePlan(workspaceId)
  const cancelMutation = useCancelPlan(workspaceId)
  const [isExecuting, setIsExecuting] = useState(false)

  const execute = useCallback(async () => {
    if (!planId) return
    setIsExecuting(true)
    try {
      await executeMutation.mutateAsync({ planId })
    } finally {
      setIsExecuting(false)
    }
  }, [planId, executeMutation])

  const cancel = useCallback(async () => {
    if (!planId) return
    await cancelMutation.mutateAsync({ planId, reason: 'user_cancelled' })
  }, [planId, cancelMutation])

  return {
    execute,
    cancel,
    isExecuting,
    isCancelling: cancelMutation.isPending,
  }
}

// ── Main view ──────────────────────────────────────────────────────────────

export default function AgentView() {
  const { workspaceId } = useParams()

  // ── State ──────────────────────────────────────────────────────────────
  const [selectedPlanId, setSelectedPlanId] = useState(null)
  const [showToolInspector, setShowToolInspector] = useState(false)
  const [overrideLimit, setOverrideLimit] = useState(false)
  const [undoingStepId, setUndoingStepId] = useState(null)
  const [showExecuteConfirm, setShowExecuteConfirm] = useState(false)

  // ── Data queries ────────────────────────────────────────────────────────
  const plansQuery = useAgentPlans(workspaceId, { limit: 30 })
  const planQuery = useAgentPlan(workspaceId, selectedPlanId)
  const toolsQuery = useAgentTools(workspaceId)
  const undoListQuery = useAgentUndoList(workspaceId, selectedPlanId, {
    enabled: planQuery.data?.status === 'completed',
  })

  // ── Mutations ───────────────────────────────────────────────────────────
  const createPlanMutation = useCreatePlan(workspaceId)
  const approveMutation = useApprovePlan(workspaceId)
  const replanMutation = useReplanGoal(workspaceId)
  const undoStepMutation = useUndoStep(workspaceId)
  const { execute, cancel, isExecuting, isCancelling } = useExecutionState(workspaceId, selectedPlanId)

  // ── Live WS streaming ───────────────────────────────────────────────────
  const { stepStates, planLiveStatus, activityLog } = useAgentStream(selectedPlanId)

  // Auto-refresh plan after execution ends via WS
  useEffect(() => {
    if (['completed', 'failed', 'cancelled'].includes(planLiveStatus)) {
      plansQuery.refetch()
      if (selectedPlanId) planQuery.refetch()
    }
  }, [planLiveStatus]) // eslint-disable-line

  // Auto-select newest plan when created
  const handleCreatePlan = useCallback(async (goal) => {
    const plan = await createPlanMutation.mutateAsync({ goal })
    setSelectedPlanId(plan.plan_id)
    setOverrideLimit(false)
    setShowExecuteConfirm(false)
  }, [createPlanMutation])

  const handleApprove = useCallback(async () => {
    if (!selectedPlanId) return
    await approveMutation.mutateAsync({ planId: selectedPlanId, overrideLimit })
    planQuery.refetch()
    setShowExecuteConfirm(true)
  }, [selectedPlanId, overrideLimit, approveMutation, planQuery])

  const handleExecute = useCallback(async () => {
    setShowExecuteConfirm(false)
    await execute()
    planQuery.refetch()
    undoListQuery.refetch?.()
  }, [execute, planQuery, undoListQuery])

  const handleCancel = useCallback(async () => {
    await cancel()
    planQuery.refetch()
    plansQuery.refetch()
    setShowExecuteConfirm(false)
  }, [cancel, planQuery, plansQuery])

  const handleReplan = useCallback(async (updatedGoal) => {
    if (!selectedPlanId) return
    const newPlan = await replanMutation.mutateAsync({
      planId: selectedPlanId,
      updatedGoal,
    })
    setSelectedPlanId(newPlan.plan_id)
    setOverrideLimit(false)
    setShowExecuteConfirm(false)
    plansQuery.refetch()
  }, [selectedPlanId, replanMutation, plansQuery])

  const handleUndoStep = useCallback(async (stepId) => {
    if (!selectedPlanId) return
    setUndoingStepId(stepId)
    try {
      await undoStepMutation.mutateAsync({ planId: selectedPlanId, stepId })
      planQuery.refetch()
    } finally {
      setUndoingStepId(null)
    }
  }, [selectedPlanId, undoStepMutation, planQuery])

  // ── Derived state ───────────────────────────────────────────────────────
  const plan = planQuery.data
  const plans = plansQuery.data?.plans ?? []
  const liveStatus = planLiveStatus ?? plan?.status
  const isCurrentlyExecuting = isExecuting || liveStatus === 'executing'
  const showReplan = ['failed', 'cancelled'].includes(liveStatus) && plan
  const showUndo = liveStatus === 'completed' && (undoListQuery.data?.undoable_steps?.length ?? 0) > 0

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', overflow: 'hidden' }}>
      {/* ── Header ──────────────────────────────────────────────────────── */}
      <div style={{
        padding: 'var(--space-5) var(--space-6)',
        borderBottom: '1px solid var(--color-border-subtle)',
        background: 'var(--color-bg-surface)',
        flexShrink: 0,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--space-4)' }}>
          <div>
            <h1 style={{ fontSize: 'var(--text-xl)', marginBottom: 4 }}>⚡ Agent</h1>
            <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)', margin: 0 }}>
              Semi-autonomous workspace assistant — plans are always preview-first.
            </p>
          </div>
          <button
            id="agent-tool-inspector-btn"
            className="btn btn-secondary btn-sm"
            onClick={() => setShowToolInspector(true)}
          >
            🔧 View Tools
          </button>
        </div>
        <GoalInput
          onSubmit={handleCreatePlan}
          isLoading={createPlanMutation.isPending}
          disabled={isCurrentlyExecuting}
        />
      </div>

      {/* ── Three-column body ────────────────────────────────────────────── */}
      <div style={{
        display: 'grid',
        gridTemplateColumns: '220px 1fr 260px',
        flex: 1,
        overflow: 'hidden',
      }}>
        {/* ── Left: Plan history ─────────────────────────────────────────── */}
        <div style={{
          borderRight: '1px solid var(--color-border-subtle)',
          overflow: 'auto',
          display: 'flex', flexDirection: 'column',
        }}>
          <div style={{
            padding: 'var(--space-3) var(--space-4)',
            fontSize: 'var(--text-xs)',
            fontWeight: 'var(--weight-semibold)',
            color: 'var(--color-text-muted)',
            textTransform: 'uppercase',
            letterSpacing: '0.08em',
            borderBottom: '1px solid var(--color-border-subtle)',
            flexShrink: 0,
          }}>
            History
          </div>
          <PlanHistoryList
            plans={plans}
            selectedPlanId={selectedPlanId}
            onSelect={setSelectedPlanId}
            isLoading={plansQuery.isLoading}
          />
        </div>

        {/* ── Center: Plan detail ────────────────────────────────────────── */}
        <div style={{ overflow: 'auto', padding: 'var(--space-5)', display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>

          {/* Nothing selected */}
          {!selectedPlanId && (
            <div style={{
              display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
              flex: 1, gap: 'var(--space-4)', color: 'var(--color-text-muted)', textAlign: 'center',
              paddingBottom: 'var(--space-8)',
            }}>
              <div style={{ fontSize: '3rem', opacity: 0.3 }}>⚡</div>
              <div>
                <div style={{ fontSize: 'var(--text-base)', fontWeight: 'var(--weight-medium)', marginBottom: 'var(--space-1)' }}>
                  No plan selected
                </div>
                <div style={{ fontSize: 'var(--text-sm)' }}>
                  Type a goal above to create a plan, or select one from the history.
                </div>
              </div>
            </div>
          )}

          {/* Loading */}
          {selectedPlanId && planQuery.isLoading && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', color: 'var(--color-text-muted)', padding: 'var(--space-4)' }}>
              <span className="spinner" />
              Loading plan…
            </div>
          )}

          {/* Plan content */}
          {plan && (
            <>
              {/* Live execution progress */}
              {isCurrentlyExecuting && (
                <ExecutionProgress
                  steps={plan.steps}
                  stepStates={stepStates}
                  isCancelling={isCancelling}
                  onCancel={handleCancel}
                />
              )}

              {/* Execute confirmation banner (shown after approve) */}
              {showExecuteConfirm && plan.status === 'approved' && !isCurrentlyExecuting && (
                <div style={{
                  padding: 'var(--space-4)',
                  background: 'linear-gradient(135deg, rgba(99,102,241,0.08) 0%, rgba(99,102,241,0.04) 100%)',
                  border: '1px solid rgba(99,102,241,0.25)',
                  borderRadius: 'var(--radius-lg)',
                  display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--space-4)',
                }}>
                  <div>
                    <div style={{ fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', marginBottom: 4 }}>
                      ✓ Plan approved — ready to execute
                    </div>
                    <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                      This will run {plan.step_count} analysis steps.
                      All actions are read-only or reversible.
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 'var(--space-2)', flexShrink: 0 }}>
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={() => setShowExecuteConfirm(false)}
                    >
                      Later
                    </button>
                    <button
                      id="agent-execute-btn"
                      className="btn btn-primary btn-sm"
                      onClick={handleExecute}
                      style={{ background: 'var(--color-accent)' }}
                    >
                      ▶ Execute
                    </button>
                  </div>
                </div>
              )}

              {/* PlanCard — preview (DRAFT) or static view (other statuses) */}
              <PlanCard
                plan={plan}
                onApprove={handleApprove}
                onCancel={handleCancel}
                isApproving={approveMutation.isPending}
                isCancelling={isCancelling}
                overrideLimit={overrideLimit}
                onOverrideLimitChange={setOverrideLimit}
              />

              {/* Step timeline — shown once executing or done */}
              {['executing', 'completed', 'failed', 'cancelled', 'approved'].includes(plan.status) && plan.steps?.length > 0 && (
                <div style={{
                  background: 'var(--color-bg-surface)',
                  border: '1px solid var(--color-border-subtle)',
                  borderRadius: 'var(--radius-lg)',
                  padding: 'var(--space-4) var(--space-5)',
                }}>
                  <div style={{
                    fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)',
                    color: 'var(--color-text-muted)', textTransform: 'uppercase',
                    letterSpacing: '0.08em', marginBottom: 'var(--space-4)',
                    display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                  }}>
                    <span>Execution Timeline</span>
                    <AgentStatusBadge status={liveStatus ?? plan.status} />
                  </div>
                  <StepTimeline
                    steps={plan.steps}
                    stepStates={stepStates}
                    onUndo={handleUndoStep}
                    undoingStepId={undoingStepId}
                  />
                </div>
              )}

              {/* Undo panel — shown after completion */}
              {showUndo && (
                <UndoPanel
                  undoableSteps={undoListQuery.data?.undoable_steps ?? []}
                  onUndoStep={handleUndoStep}
                  onUndoAll={async () => {
                    const steps = undoListQuery.data?.undoable_steps ?? []
                    for (const s of steps) await handleUndoStep(s.step_id)
                  }}
                  isUndoingAll={false}
                  undoingStepId={undoingStepId}
                />
              )}

              {/* Replan bar — shown after failure or cancellation */}
              {showReplan && (
                <ReplanBar
                  originalGoal={plan.goal}
                  onReplan={handleReplan}
                  isReplanning={replanMutation.isPending}
                />
              )}
            </>
          )}
        </div>

        {/* ── Right: Activity feed ───────────────────────────────────────── */}
        <div style={{
          borderLeft: '1px solid var(--color-border-subtle)',
          display: 'flex', flexDirection: 'column',
          overflow: 'hidden',
        }}>
          <div style={{
            padding: 'var(--space-3) var(--space-4)',
            fontSize: 'var(--text-xs)',
            fontWeight: 'var(--weight-semibold)',
            color: 'var(--color-text-muted)',
            textTransform: 'uppercase',
            letterSpacing: '0.08em',
            borderBottom: '1px solid var(--color-border-subtle)',
            flexShrink: 0,
            display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          }}>
            <span>Activity</span>
            {activityLog.length > 0 && (
              <span style={{
                background: 'var(--color-accent)', color: 'white',
                borderRadius: 'var(--radius-full)', padding: '1px 6px', fontSize: 10,
              }}>
                {activityLog.length}
              </span>
            )}
          </div>
          <div style={{ flex: 1, overflow: 'auto' }}>
            <AgentActivityFeed events={activityLog} />
          </div>
        </div>
      </div>

      {/* ── Tool inspector modal ─────────────────────────────────────────── */}
      {showToolInspector && (
        <ToolInspector
          tools={toolsQuery.data?.tools ?? []}
          onClose={() => setShowToolInspector(false)}
        />
      )}
    </div>
  )
}
