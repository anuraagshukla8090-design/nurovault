/**
 * RecommendationsView — Organization recommendations list
 */

import { useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { useRecommendations } from '../hooks/useOrganization.js'
import { EmptyState, Spinner, InlineAlert, PriorityBadge, ImpactBar } from '../components/ui.jsx'
import { PageContainer } from '../components/layout/AppShell.jsx'

const PRIORITIES = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW']
const REC_TYPE_LABELS = {
  review_duplicate:            '🔴 Duplicate Review',
  rename_for_consistency:      '✏️ Rename for Consistency',
  cleanup_naming_inconsistency:'🔤 Naming Cleanup',
  group_into_directory:        '📁 Group Into Directory',
  split_incoherent_directory:  '✂️ Split Directory',
  review_isolated_file:        '🔍 Isolated Files',
}

export default function RecommendationsView() {
  const { workspaceId } = useParams()
  const navigate = useNavigate()
  const [activePriorities, setActivePriorities] = useState(new Set())
  const [searchText, setSearchText] = useState('')

  const queryPriorities = activePriorities.size > 0 ? [...activePriorities] : undefined
  const { data, isLoading, error } = useRecommendations(workspaceId, { priority: queryPriorities })

  const allRecs = data?.recommendations ?? []
  const filtered = allRecs.filter(r =>
    !searchText || r.title.toLowerCase().includes(searchText.toLowerCase()) || r.reasoning.toLowerCase().includes(searchText.toLowerCase())
  )

  function togglePriority(p) {
    setActivePriorities(prev => {
      const next = new Set(prev)
      next.has(p) ? next.delete(p) : next.add(p)
      return next
    })
  }

  return (
    <PageContainer>
      <div style={{ marginBottom: 'var(--space-6)' }}>
        <h1 style={{ marginBottom: 'var(--space-1)' }}>Organization Recommendations</h1>
        <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
          Prioritized actions to improve workspace health, naming consistency, and file organization.
        </p>
      </div>

      {/* Filters */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', marginBottom: 'var(--space-5)', flexWrap: 'wrap' }}>
        <input
          placeholder="Search recommendations…"
          value={searchText}
          onChange={e => setSearchText(e.target.value)}
          style={{ width: 260 }}
        />
        <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
          {PRIORITIES.map(p => (
            <button
              key={p}
              onClick={() => togglePriority(p)}
              className={`btn btn-sm ${activePriorities.has(p) ? 'btn-primary' : 'btn-secondary'}`}
            >
              {p.charAt(0) + p.slice(1).toLowerCase()}
            </button>
          ))}
        </div>
        {data && (
          <span style={{ marginLeft: 'auto', fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
            {filtered.length} of {data.total_count} · {data.auto_applicable_count} auto-applicable
          </span>
        )}
      </div>

      {isLoading && <Spinner label="Loading recommendations…" />}
      {error && <InlineAlert type="error" message={error.message} />}
      {!isLoading && filtered.length === 0 && (
        <EmptyState icon="💡" title="No recommendations" description="Run workspace analysis from the Dashboard to generate recommendations." />
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
        {filtered.map(rec => <RecommendationCard key={rec.recommendation_id} rec={rec} />)}
      </div>
    </PageContainer>
  )
}

function RecommendationCard({ rec }) {
  const [expanded, setExpanded] = useState(false)
  const typeLabel = REC_TYPE_LABELS[rec.recommendation_type] ?? rec.recommendation_type

  return (
    <div style={{
      background: 'var(--color-bg-surface)',
      border: '1px solid var(--color-border-subtle)',
      borderRadius: 'var(--radius-lg)',
      overflow: 'hidden',
      transition: 'border-color var(--transition-fast)',
    }}>
      {/* Header row */}
      <div style={{ padding: 'var(--space-4) var(--space-5)', display: 'flex', alignItems: 'flex-start', gap: 'var(--space-3)' }}>
        <PriorityBadge priority={rec.priority} />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-base)', color: 'var(--color-text-primary)', marginBottom: 2 }}>
            {rec.title}
          </div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>{typeLabel}</div>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-4)', flexShrink: 0 }}>
          <div style={{ minWidth: 100 }}>
            <ImpactBar impact={rec.estimated_impact} />
          </div>
          {rec.can_auto_apply && (
            <button
              className="btn btn-sm btn-secondary"
              style={{ flexShrink: 0 }}
              onClick={(e) => {
                e.stopPropagation()
                navigate(`/workspace/${rec.workspace_id ?? workspaceId}/rename`, {
                  state: { preSelectedFileIds: rec.affected_file_ids ?? [] },
                })
              }}
              title="Open Rename Workflow with these files pre-selected"
            >
              ✏ Start Rename
            </button>
          )}
          <button className="btn btn-sm btn-ghost" onClick={() => setExpanded(e => !e)}>
            {expanded ? '▲' : '▼'}
          </button>
        </div>
      </div>

      {/* Expanded reasoning */}
      {expanded && (
        <div className="fade-in" style={{ borderTop: '1px solid var(--color-border-subtle)', padding: 'var(--space-4) var(--space-5)', display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          {/* Reasoning (explainability) */}
          <div>
            <div style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: 'var(--space-2)' }}>
              Reasoning
            </div>
            <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
              {rec.reasoning}
            </p>
          </div>

          {/* Affected files */}
          {rec.affected_file_names?.length > 0 && (
            <div>
              <div style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: 'var(--space-2)' }}>
                Affected Files ({rec.affected_file_names.length})
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
                {rec.affected_file_names.slice(0, 12).map((name, i) => (
                  <span key={i} className="mono" style={{
                    padding: '2px 8px', background: 'var(--color-bg-elevated)',
                    borderRadius: 'var(--radius-sm)', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)',
                  }}>
                    {name}
                  </span>
                ))}
                {rec.affected_file_names.length > 12 && (
                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', padding: '2px 4px' }}>
                    +{rec.affected_file_names.length - 12} more
                  </span>
                )}
              </div>
            </div>
          )}

          {/* Meta */}
          <div style={{ display: 'flex', gap: 'var(--space-5)', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
            <span>Action: {rec.action_type?.replace(/_/g, ' ')}</span>
            <span>Impact: {Math.round(rec.estimated_impact * 100)}%</span>
            <span>Signals: {rec.signal_sources?.join(', ')}</span>
            <span className="mono" style={{ marginLeft: 'auto' }}>{rec.recommendation_id?.slice(0, 8)}…</span>
          </div>
        </div>
      )}
    </div>
  )
}
