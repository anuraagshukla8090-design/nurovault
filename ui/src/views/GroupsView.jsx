/**
 * GroupsView — Semantic group browser + duplicate clusters
 */

import { useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { useSemanticGroups, useDuplicateClusters } from '../hooks/useOrganization.js'
import { EmptyState, Spinner, InlineAlert } from '../components/ui.jsx'
import { PageContainer } from '../components/layout/AppShell.jsx'

const TABS = ['Semantic Groups', 'Duplicate Clusters']

export default function GroupsView() {
  const { workspaceId } = useParams()
  const navigate = useNavigate()
  const [tab, setTab] = useState(0)
  const [excludeSingletons, setExcludeSingletons] = useState(true)
  const [minSize, setMinSize] = useState(2)

  const groups = useSemanticGroups(workspaceId, { exclude_singletons: excludeSingletons, min_size: minSize, limit: 100 })
  const duplicates = useDuplicateClusters(workspaceId)

  return (
    <PageContainer>
      <div style={{ marginBottom: 'var(--space-6)' }}>
        <h1 style={{ marginBottom: 'var(--space-1)' }}>Semantic Groups</h1>
        <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
          Files clustered by semantic similarity. Run workspace analysis first.
        </p>
      </div>

      {/* Tabs */}
      <div style={{ display: 'flex', gap: 0, marginBottom: 'var(--space-5)', borderBottom: '1px solid var(--color-border-subtle)' }}>
        {TABS.map((t, i) => (
          <button
            key={t} onClick={() => setTab(i)}
            style={{
              padding: 'var(--space-2) var(--space-4)', fontSize: 'var(--text-sm)',
              fontWeight: 'var(--weight-medium)',
              color: tab === i ? 'var(--color-accent)' : 'var(--color-text-muted)',
              borderBottom: tab === i ? '2px solid var(--color-accent)' : '2px solid transparent',
              background: 'none', border: 'none', cursor: 'pointer', marginBottom: -1,
              transition: 'color var(--transition-fast)',
            }}
          >
            {t}
            {i === 1 && (duplicates.data?.cluster_count ?? 0) > 0 && (
              <span style={{ marginLeft: 6, padding: '1px 6px', background: 'var(--color-critical-dim)', color: 'var(--color-critical)', borderRadius: 'var(--radius-full)', fontSize: 'var(--text-xs)' }}>
                {duplicates.data.cluster_count}
              </span>
            )}
          </button>
        ))}
      </div>

      {tab === 0 && (
        <>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-5)', marginBottom: 'var(--space-4)' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', margin: 0, cursor: 'pointer' }}>
              <input type="checkbox" checked={excludeSingletons} onChange={e => setExcludeSingletons(e.target.checked)} />
              Hide singletons
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', margin: 0 }}>
              Min size: <input type="number" min="1" max="20" value={minSize} onChange={e => setMinSize(parseInt(e.target.value) || 1)} style={{ width: 56 }} />
            </label>
            {groups.data && <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)', marginLeft: 'auto' }}>{groups.data.total_count} groups</span>}
          </div>
          {groups.isLoading && <Spinner label="Loading groups…" />}
          {groups.error && <InlineAlert type="error" message={groups.error.message} />}
          {!groups.isLoading && (groups.data?.groups?.length ?? 0) === 0 && (
            <EmptyState
              icon="◎" title="No groups yet"
              description="Run workspace analysis from the Dashboard to discover semantic clusters."
              action={<button className="btn btn-secondary" style={{ marginTop: 'var(--space-3)' }} onClick={() => navigate(`/workspace/${workspaceId}`)}>→ Go to Dashboard</button>}
            />
          )}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            {groups.data?.groups?.map(group => <GroupCard key={group.group_id} group={group} />)}
          </div>
        </>
      )}

      {tab === 1 && (
        <>
          {duplicates.isLoading && <Spinner label="Loading clusters…" />}
          {duplicates.error && <InlineAlert type="error" message={duplicates.error.message} />}
          {!duplicates.isLoading && (duplicates.data?.clusters?.length ?? 0) === 0 && (
            <EmptyState icon="✅" title="No duplicates detected" description="No near-duplicate clusters found in the latest analysis." />
          )}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            {duplicates.data?.clusters?.map(c => <DuplicateClusterCard key={c.cluster_id} cluster={c} />)}
          </div>
        </>
      )}
    </PageContainer>
  )
}

function GroupCard({ group }) {
  const [expanded, setExpanded] = useState(false)
  const pct = Math.round(group.cohesion_score * 100)
  const color = pct >= 85 ? 'var(--color-success)' : pct >= 65 ? 'var(--color-low)' : 'var(--color-medium)'
  return (
    <div style={{ background: 'var(--color-bg-surface)', border: `1px solid ${group.is_duplicate_cluster ? 'var(--color-critical-dim)' : 'var(--color-border-subtle)'}`, borderRadius: 'var(--radius-lg)', overflow: 'hidden' }}>
      <button onClick={() => setExpanded(e => !e)} style={{ all: 'unset', cursor: 'pointer', display: 'flex', alignItems: 'center', width: '100%', padding: 'var(--space-4) var(--space-5)', gap: 'var(--space-4)' }}>
        <span style={{ padding: '2px 10px', borderRadius: 'var(--radius-full)', background: group.is_duplicate_cluster ? 'var(--color-critical-dim)' : 'var(--color-accent-glow)', color: group.is_duplicate_cluster ? 'var(--color-critical)' : 'var(--color-accent)', fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>
          {group.label || 'group'}
        </span>
        <div style={{ flex: 1, display: 'flex', gap: 'var(--space-5)', alignItems: 'center', justifyContent: 'flex-end' }}>
          <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>{group.size} files</span>
          <span style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color }}>{pct}% cohesion</span>
          <span style={{ color: 'var(--color-text-muted)' }}>{expanded ? '▲' : '▼'}</span>
        </div>
      </button>
      {expanded && (
        <div style={{ borderTop: '1px solid var(--color-border-subtle)', padding: 'var(--space-4) var(--space-5)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
          {group.member_file_names?.map((name, i) => (
            <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', padding: 'var(--space-1) var(--space-3)', background: 'var(--color-bg-elevated)', borderRadius: 'var(--radius-sm)', fontSize: 'var(--text-sm)' }}>
              <span>📄</span>
              <span className="truncate" style={{ color: 'var(--color-text-secondary)' }}>{name}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function DuplicateClusterCard({ cluster }) {
  const [expanded, setExpanded] = useState(false)
  return (
    <div style={{ background: 'var(--color-bg-surface)', border: '1px solid var(--color-critical-dim)', borderRadius: 'var(--radius-lg)', overflow: 'hidden' }}>
      <button onClick={() => setExpanded(e => !e)} style={{ all: 'unset', cursor: 'pointer', display: 'flex', alignItems: 'center', width: '100%', padding: 'var(--space-4) var(--space-5)', gap: 'var(--space-4)' }}>
        <span style={{ padding: '2px 8px', borderRadius: 'var(--radius-full)', background: 'var(--color-critical-dim)', color: 'var(--color-critical)', fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', textTransform: 'uppercase' }}>
          {cluster.duplicate_type?.replace('_', ' ')}
        </span>
        <span style={{ flex: 1, fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
          {/* member_count is a computed field from backend; fallback to array length */}
          {cluster.member_count ?? cluster.member_file_ids?.length ?? 0} files · {Math.round(cluster.max_similarity * 100)}% similarity
        </span>
        <span style={{ color: 'var(--color-text-muted)' }}>{expanded ? '▲' : '▼'}</span>
      </button>
      {expanded && (
        <div style={{ borderTop: '1px solid var(--color-border-subtle)', padding: 'var(--space-4) var(--space-5)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
          {cluster.member_file_names?.map((name, i) => (
            <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', padding: 'var(--space-1) var(--space-3)', background: 'var(--color-bg-elevated)', borderRadius: 'var(--radius-sm)', fontSize: 'var(--text-sm)' }}>
              <span>🔴</span>
              <span className="truncate">{name}</span>
              <span className="mono truncate" style={{ marginLeft: 'auto', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>{cluster.member_file_paths?.[i]}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
