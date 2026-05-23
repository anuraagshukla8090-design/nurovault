/**
 * DashboardView — Workspace health dashboard
 * ==========================================
 * Shows health score dial, sub-scores, top recommendations, live events,
 * workspace summary (LLM-enhanced), and Scan + Run Analysis actions.
 *
 * Workflow:
 *   1. "Scan Workspace" — discovers & registers files, triggers background indexing
 *   2. "Run Analysis"   — semantic grouping, health scoring, recommendations
 *   3. Results displayed with explainability + LLM summary if enabled
 *
 * Auto-refreshes analysis results when a workspace.organization.done WebSocket
 * event arrives, so the dashboard stays live without manual refresh.
 */

import { useState, useCallback, useEffect } from 'react'
import { useParams, Link } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { useRunAnalysis, useOrganizationInsights } from '../hooks/useOrganization.js'
import { useScanWorkspace } from '../hooks/useWorkspace.js'
import { useWebSocket } from '../hooks/useWebSocket.js'
import {
  SubScoreBar, StatCard, SectionHeader,
  PriorityBadge, ImpactBar, EmptyState, Spinner, InlineAlert,
} from '../components/ui.jsx'
import { ScoreDial } from '../components/ScoreDial.jsx'
import { LiveEventFeed } from '../components/LiveEventFeed.jsx'
import { PageContainer } from '../components/layout/AppShell.jsx'

export default function DashboardView() {
  const { workspaceId } = useParams()
  const qc = useQueryClient()

  const [groupThreshold, setGroupThreshold] = useState(0.65)
  const [forceRefresh, setForceRefresh] = useState(false)
  const [scanResult, setScanResult] = useState(null)
  const [bgAnalysisRunning, setBgAnalysisRunning] = useState(false)

  const analysisMutation = useRunAnalysis(workspaceId)
  const scanMutation = useScanWorkspace(workspaceId)
  const { data: insightsData } = useOrganizationInsights(workspaceId)

  // Auto-refresh analysis when WS emits org analysis_complete or cognition completed
  const onWsEvent = useCallback((event) => {
    const type = event.event_type ?? event.type ?? ''
    if (
      type === 'workspace.organization.analysis_complete' ||
      type === 'workspace.cognition.completed'
    ) {
      qc.invalidateQueries({ queryKey: ['org-report', workspaceId] })
      qc.invalidateQueries({ queryKey: ['org-insights', workspaceId] })
      setBgAnalysisRunning(false)
    }
    if (type === 'workspace.cognition.started') {
      setBgAnalysisRunning(true)
    }
    if (type === 'workspace.cognition.skipped' || type === 'workspace.cognition.failed') {
      setBgAnalysisRunning(false)
    }
  }, [workspaceId, qc])
  useWebSocket(onWsEvent)

  const report = analysisMutation.data
  const hs = report?.health_score

  async function runScan() {
    setScanResult(null)
    const result = await scanMutation.mutateAsync()
    setScanResult(result)
  }

  async function runAnalysis() {
    await analysisMutation.mutateAsync({ group_threshold: groupThreshold, force_refresh: forceRefresh })
    setForceRefresh(false)
  }

  return (
    <PageContainer>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: 'var(--space-6)' }}>
        <div>
          <h1 style={{ marginBottom: 'var(--space-1)' }}>Workspace Dashboard</h1>
          <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
            Semantic health analysis, organization insights, and live intelligence activity.
          </p>
        </div>

        {/* Action controls */}
        <div style={{ display: 'flex', alignItems: 'flex-start', gap: 'var(--space-3)', flexShrink: 0 }}>
          {/* Scan button */}
          <button
            className="btn btn-secondary"
            onClick={runScan}
            disabled={scanMutation.isPending}
            title="Recursively scan workspace directory and register all files for indexing"
          >
            {scanMutation.isPending ? (
              <><span className="spinner" style={{ width: 14, height: 14, borderWidth: 2 }} /> Scanning…</>
            ) : '⟳ Scan Workspace'}
          </button>

          {/* Analysis controls */}
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 4 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
              <label style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', margin: 0 }}>
                Threshold: <strong style={{ color: 'var(--color-text-primary)' }}>{groupThreshold}</strong>
              </label>
              <input
                type="range" min="0.50" max="0.90" step="0.05"
                value={groupThreshold}
                onChange={e => setGroupThreshold(parseFloat(e.target.value))}
                style={{ width: 90 }}
              />
            </div>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', margin: 0, cursor: 'pointer' }}>
              <input type="checkbox" checked={forceRefresh} onChange={e => setForceRefresh(e.target.checked)} />
              Force refresh cache
            </label>
          </div>
          <button
            className="btn btn-primary"
            onClick={runAnalysis}
            disabled={analysisMutation.isPending}
            style={{ alignSelf: 'flex-start' }}
          >
            {analysisMutation.isPending ? (
              <><span className="spinner" style={{ width: 14, height: 14, borderWidth: 2 }} /> Analysing…</>
            ) : '▶ Run Analysis'}
          </button>
        </div>
      </div>

      {/* Scan result notice */}
      {scanResult && (
        <div className="fade-in" style={{
          padding: 'var(--space-3) var(--space-4)',
          background: 'var(--color-bg-elevated)',
          borderRadius: 'var(--radius-md)',
          border: '1px solid var(--color-border-subtle)',
          fontSize: 'var(--text-sm)',
          color: 'var(--color-text-secondary)',
          marginBottom: 'var(--space-4)',
          display: 'flex', alignItems: 'center', gap: 'var(--space-4)',
        }}>
          <span style={{ color: 'var(--color-success)' }}>✓ Scan complete</span>
          <span><strong style={{ color: 'var(--color-text-primary)' }}>{scanResult.registered}</strong> new files registered</span>
          <span><strong>{scanResult.already_indexed}</strong> already indexed</span>
          <span><strong>{scanResult.skipped}</strong> skipped</span>
          <span style={{ marginLeft: 'auto', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
            {scanResult.total_discovered} total discovered
          </span>
        </div>
      )}

      {/* Scan error */}
      {scanMutation.isError && (
        <InlineAlert type="error" message={scanMutation.error?.message} style={{ marginBottom: 'var(--space-4)' }} />
      )}

      {/* Background cognition indicator */}
      {bgAnalysisRunning && (
        <div className="fade-in" style={{
          padding: 'var(--space-2) var(--space-4)',
          background: 'rgba(99,102,241,0.08)',
          border: '1px solid rgba(99,102,241,0.2)',
          borderRadius: 'var(--radius-md)',
          fontSize: 'var(--text-xs)',
          color: '#818cf8',
          marginBottom: 'var(--space-3)',
          display: 'flex', alignItems: 'center', gap: 'var(--space-2)',
        }}>
          <span className="spinner" style={{ width: 10, height: 10, borderWidth: 1.5 }} />
          Background analysis running — workspace intelligence updating…
        </div>
      )}

      {/* Analysis error */}
      {analysisMutation.isError && (
        <InlineAlert type="error" message={analysisMutation.error?.message} style={{ marginBottom: 'var(--space-4)' }} />
      )}

      {/* No data yet */}
      {!report && !analysisMutation.isPending && (
        <div style={{ marginBottom: 'var(--space-8)' }}>
          <EmptyState
            icon="◈"
            title="No analysis yet"
            description="Click 'Scan Workspace' to discover files, then 'Run Analysis' to generate health scores and recommendations."
          />
        </div>
      )}

      {/* Loading skeleton */}
      {analysisMutation.isPending && (
        <div style={{ display: 'flex', justifyContent: 'center', padding: 'var(--space-16)' }}>
          <Spinner label="Analysing workspace…" />
        </div>
      )}

      {/* Analysis results */}
      {report && hs && (
        <div className="fade-in" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
          {/* LLM workspace summary */}
          {report.workspace_summary && (
            <div style={{
              padding: 'var(--space-4) var(--space-5)',
              background: 'linear-gradient(135deg, var(--color-accent-glow), var(--color-bg-elevated))',
              border: '1px solid var(--color-accent)',
              borderRadius: 'var(--radius-lg)',
              display: 'flex', flexDirection: 'column', gap: 'var(--space-2)',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
                <span style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-accent)', textTransform: 'uppercase', letterSpacing: '0.06em' }}>
                  ✨ AI Workspace Summary
                </span>
              </div>
              <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)', margin: 0 }}>
                {report.workspace_summary}
              </p>
            </div>
          )}

          {/* Row 1: Score + Stats */}
          <div style={{ display: 'grid', gridTemplateColumns: 'auto 1fr 1fr 1fr 1fr', gap: 'var(--space-4)', alignItems: 'stretch' }}>
            {/* Dial */}
            <div className="card" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 'var(--space-4)', padding: 'var(--space-6)' }}>
              <ScoreDial score={hs.overall_score} tier={hs.health_tier} size={140} />
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', width: '100%', maxWidth: 180 }}>
                <SubScoreBar label="Naming" score={hs.naming_consistency_score} color="var(--color-accent)" />
                <SubScoreBar label="Coherence" score={hs.directory_coherence_score} color="var(--color-low)" />
                <SubScoreBar label="Dedup" score={1 - hs.duplicate_density_score} color="var(--color-success)" />
                <SubScoreBar label="Coverage" score={hs.semantic_coverage_score} color="var(--color-medium)" />
              </div>
              {report.llm_enhanced && (
                <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-accent)', opacity: 0.7 }}>✨ LLM enhanced</span>
              )}
            </div>

            {/* Stat cards */}
            <StatCard label="Files Analysed" value={report.total_files_analysed} sub={`${report.embedded_file_count} embedded`} />
            <StatCard label="Semantic Groups" value={report.group_count} sub={`${report.singleton_count} singletons`} accent="var(--color-accent)" />
            <StatCard label="Duplicate Clusters" value={report.duplicate_cluster_count} accent={report.duplicate_cluster_count > 0 ? 'var(--color-critical)' : undefined} />
            <StatCard label="Recommendations" value={report.recommendations?.length ?? 0} sub={`${report.high_priority_recommendation_count} high priority`} accent="var(--color-high)" />
          </div>

          {/* Row 2: Top Recommendations + Live Events */}
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 320px', gap: 'var(--space-4)' }}>
            {/* Recommendations */}
            <div className="card">
              <SectionHeader
                title="Top Recommendations"
                actions={
                  <Link to={`/workspace/${workspaceId}/recommendations`} style={{ fontSize: 'var(--text-xs)', color: 'var(--color-accent)' }}>
                    View all →
                  </Link>
                }
              />
              {report.recommendations?.length === 0 ? (
                <EmptyState icon="✅" title="No recommendations" description="Workspace looks well organized." />
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
                  {report.recommendations.slice(0, 4).map(rec => (
                    <RecommendationRow key={rec.recommendation_id} rec={rec} workspaceId={workspaceId} />
                  ))}
                </div>
              )}
            </div>

            {/* Live Events */}
            <div className="card" style={{ display: 'flex', flexDirection: 'column' }}>
              <SectionHeader title="Live Events" />
              <LiveEventFeed maxEvents={10} />
            </div>
          </div>

          {/* Cache notice */}
          {report.is_cached && (
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', textAlign: 'right' }}>
              Showing cached results from {new Date(report.analysed_at).toLocaleString()}. Check "Force refresh" to re-run.
            </p>
          )}
        </div>
      )}
    </PageContainer>
  )
}

function RecommendationRow({ rec, workspaceId }) {
  return (
    <div style={{
      display: 'flex', flexDirection: 'column', gap: 'var(--space-2)',
      padding: 'var(--space-3)',
      background: 'var(--color-bg-elevated)',
      borderRadius: 'var(--radius-md)',
      border: '1px solid var(--color-border-subtle)',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
        <PriorityBadge priority={rec.priority} />
        <span style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', flex: 1, color: 'var(--color-text-primary)' }}>
          {rec.title}
        </span>
      </div>
      <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', lineHeight: 'var(--leading-relaxed)' }}>
        {rec.reasoning.length > 120 ? rec.reasoning.slice(0, 120) + '…' : rec.reasoning}
      </p>
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
          {rec.affected_file_names?.length ?? 0} files
        </span>
        <ImpactBar impact={rec.estimated_impact} />
      </div>
    </div>
  )
}
