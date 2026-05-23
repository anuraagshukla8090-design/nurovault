/**
 * RenameView — Interactive rename workflow
 * =========================================
 * Step 1: Browse grouped suggestions (pre-selectable from Recommendations)
 * Step 2: Select files → create session
 * Step 3: Preview operations (conflicts shown inline)
 * Step 4: Commit / Abandon
 * Tab 2:  Rename history + undo (with confirmation dialog)
 */

import { useState, useEffect } from 'react'
import { useParams, useLocation } from 'react-router-dom'
import {
  useGroupedSuggestions, useCreateRenameSession, useRenameSession,
  usePreviewRenameSession, useCommitRenameSession, useAbandonRenameSession,
  useRenameHistory, useUndoRename,
} from '../hooks/useRename.js'
import {
  EmptyState, Spinner, InlineAlert, ConfidenceTier, SectionHeader,
} from '../components/ui.jsx'
import { PageContainer } from '../components/layout/AppShell.jsx'

const TABS = ['Suggestions & Session', 'History']
const STEP_LABELS = ['Suggestions', 'Session', 'Preview', 'Done']

export default function RenameView() {
  const { workspaceId } = useParams()
  const location = useLocation()

  const [tab, setTab] = useState(0)
  const [step, setStep] = useState(0)
  const [sessionId, setSessionId] = useState(null)
  const [selectedFileIds, setSelectedFileIds] = useState(new Set())
  const [minConf, setMinConf] = useState(0.5)
  const [commitResult, setCommitResult] = useState(null)
  const [undoConfirm, setUndoConfirm] = useState(null) // recordId pending undo

  // Pre-populate from Recommendations "Start Rename Session" action
  useEffect(() => {
    const preSelected = location.state?.preSelectedFileIds
    if (preSelected?.length) {
      setSelectedFileIds(new Set(preSelected))
    }
  }, [location.state])

  const suggestions = useGroupedSuggestions(workspaceId, { min_confidence: minConf, max_files: 50 })
  const session = useRenameSession(workspaceId, sessionId)
  const createSession = useCreateRenameSession(workspaceId)
  const previewSession = usePreviewRenameSession(workspaceId)
  const commitSession = useCommitRenameSession(workspaceId)
  const abandonSession = useAbandonRenameSession(workspaceId)
  // Only fetch history when history tab is active (lazy)
  const history = useRenameHistory(workspaceId, { limit: 20 }, { enabled: tab === 1 })
  const undoRename = useUndoRename(workspaceId)

  async function handleCreateSession() {
    const fileIds = [...selectedFileIds]
    if (fileIds.length === 0) return
    const dto = await createSession.mutateAsync({ file_ids: fileIds, min_confidence: minConf })
    setSessionId(dto.session_id)
    setStep(1)
  }

  async function handlePreview() {
    await previewSession.mutateAsync(sessionId)
    setStep(2)
  }

  async function handleCommit() {
    const result = await commitSession.mutateAsync({ sessionId })
    setCommitResult(result)
    setStep(3)
  }

  async function handleAbandon() {
    await abandonSession.mutateAsync(sessionId)
    resetFlow()
  }

  function resetFlow() {
    setStep(0); setSessionId(null); setSelectedFileIds(new Set()); setCommitResult(null)
  }

  async function confirmUndo(recordId) {
    setUndoConfirm(null)
    await undoRename.mutateAsync(recordId)
  }

  const sessionData = session.data
  const ops = sessionData?.operations ?? []

  return (
    <PageContainer>
      <div style={{ marginBottom: 'var(--space-6)' }}>
        <h1 style={{ marginBottom: 'var(--space-1)' }}>Rename Workflow</h1>
        <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
          AI-suggested renames with preview, conflict detection, and undo.
        </p>
      </div>

      {/* Undo confirmation dialog */}
      {undoConfirm && (
        <div style={{
          position: 'fixed', inset: 0, zIndex: 50,
          background: 'rgba(0,0,0,0.6)',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}>
          <div className="card fade-in" style={{ maxWidth: 400, width: '90%' }}>
            <h3 style={{ marginBottom: 'var(--space-3)' }}>Undo Rename?</h3>
            <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', marginBottom: 'var(--space-5)' }}>
              This will reverse the rename on disk. The original filename will be restored.
            </p>
            <div style={{ display: 'flex', gap: 'var(--space-3)' }}>
              <button className="btn btn-danger" onClick={() => confirmUndo(undoConfirm)} disabled={undoRename.isPending}>
                {undoRename.isPending ? 'Undoing…' : '↺ Confirm Undo'}
              </button>
              <button className="btn btn-ghost" onClick={() => setUndoConfirm(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}

      {/* Tabs */}
      <div style={{ display: 'flex', borderBottom: '1px solid var(--color-border-subtle)', marginBottom: 'var(--space-5)' }}>
        {TABS.map((t, i) => (
          <button key={t} onClick={() => setTab(i)} style={{ padding: 'var(--space-2) var(--space-4)', fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: tab === i ? 'var(--color-accent)' : 'var(--color-text-muted)', borderBottom: tab === i ? '2px solid var(--color-accent)' : '2px solid transparent', background: 'none', border: 'none', cursor: 'pointer', marginBottom: -1 }}>
            {t}
          </button>
        ))}
      </div>

      {/* ── Suggestions & Session ───────────────────────────────── */}
      {tab === 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
          {/* Step indicator */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
            {STEP_LABELS.map((label, i) => (
              <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
                <div style={{
                  width: 22, height: 22, borderRadius: '50%', display: 'flex', alignItems: 'center', justifyContent: 'center',
                  fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-bold)',
                  background: i <= step ? 'var(--color-accent)' : 'var(--color-bg-elevated)',
                  color: i <= step ? 'white' : 'var(--color-text-muted)',
                  flexShrink: 0,
                }}>
                  {i < step ? '✓' : i + 1}
                </div>
                <span style={{ fontSize: 'var(--text-xs)', color: i === step ? 'var(--color-text-primary)' : 'var(--color-text-muted)' }}>{label}</span>
                {i < STEP_LABELS.length - 1 && <div style={{ width: 24, height: 1, background: 'var(--color-border)' }} />}
              </div>
            ))}
          </div>

          {/* Pre-selection banner */}
          {selectedFileIds.size > 0 && step === 0 && (
            <div style={{
              padding: 'var(--space-2) var(--space-4)',
              background: 'var(--color-accent-glow)',
              border: '1px solid var(--color-accent)',
              borderRadius: 'var(--radius-md)',
              fontSize: 'var(--text-sm)', color: 'var(--color-accent)',
              display: 'flex', alignItems: 'center', gap: 'var(--space-3)',
            }}>
              <span>✨ {selectedFileIds.size} files pre-selected from recommendations.</span>
              <button className="btn btn-sm btn-ghost" onClick={() => setSelectedFileIds(new Set())} style={{ marginLeft: 'auto' }}>
                Clear
              </button>
            </div>
          )}

          {/* STEP 0: Suggestions */}
          {step === 0 && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-4)' }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', margin: 0 }}>
                  Min confidence: <strong style={{ color: 'var(--color-text-primary)' }}>{Math.round(minConf * 100)}%</strong>
                  <input type="range" min="0.30" max="0.95" step="0.05" value={minConf} onChange={e => setMinConf(parseFloat(e.target.value))} style={{ width: 100 }} />
                </label>
                <span style={{ marginLeft: 'auto', fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
                  {selectedFileIds.size} selected
                </span>
                <button
                  className="btn btn-primary"
                  disabled={selectedFileIds.size === 0 || createSession.isPending}
                  onClick={handleCreateSession}
                >
                  {createSession.isPending ? 'Creating…' : '→ Create Session'}
                </button>
              </div>

              {createSession.isError && <InlineAlert type="error" message={createSession.error?.message} />}
              {suggestions.isLoading && <Spinner label="Loading suggestions…" />}
              {suggestions.error && <InlineAlert type="error" message={suggestions.error.message} />}
              {!suggestions.isLoading && (suggestions.data?.total_files ?? 0) === 0 && (
                <EmptyState icon="✏" title="No suggestions available" description="Adjust the confidence threshold or ensure workspace files are indexed." />
              )}

              {['strong', 'good', 'fair'].map(tier => {
                const tierData = suggestions.data?.[tier] ?? { suggestions: [] }
                if (!tierData.suggestions?.length) return null
                return (
                  <div key={tier}>
                    <div style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: 'var(--space-2)' }}>
                      {tier} · {tierData.suggestions.length} files
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                      {tierData.suggestions.map(s => (
                        <SuggestionRow key={s.file_id} suggestion={s} tier={tier} selected={selectedFileIds.has(s.file_id)}
                          onToggle={() => setSelectedFileIds(prev => { const next = new Set(prev); next.has(s.file_id) ? next.delete(s.file_id) : next.add(s.file_id); return next })}
                        />
                      ))}
                    </div>
                  </div>
                )
              })}
            </div>
          )}

          {/* STEP 1: Session created */}
          {step === 1 && sessionData && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
              <SessionStatusBanner session={sessionData} />
              <div style={{ display: 'flex', gap: 'var(--space-3)' }}>
                <button className="btn btn-primary" onClick={handlePreview} disabled={previewSession.isPending}>
                  {previewSession.isPending ? 'Previewing…' : '▶ Preview Changes'}
                </button>
                <button className="btn btn-ghost" onClick={handleAbandon}>Abandon Session</button>
              </div>
              {previewSession.isError && <InlineAlert type="error" message={previewSession.error?.message} />}
              <OperationList ops={ops} />
            </div>
          )}

          {/* STEP 2: Preview */}
          {step === 2 && sessionData && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
              <SessionStatusBanner session={sessionData} />
              {previewSession.data && (
                <div style={{ display: 'flex', gap: 'var(--space-4)', fontSize: 'var(--text-sm)' }}>
                  <span style={{ color: 'var(--color-success)' }}>✓ {previewSession.data.ready_count} ready</span>
                  {previewSession.data.conflict_count > 0 && <span style={{ color: 'var(--color-critical)' }}>⚠ {previewSession.data.conflict_count} conflicts</span>}
                </div>
              )}
              <div style={{ display: 'flex', gap: 'var(--space-3)' }}>
                <button className="btn btn-primary" onClick={handleCommit} disabled={commitSession.isPending}>
                  {commitSession.isPending ? 'Committing…' : '✓ Commit Renames'}
                </button>
                <button className="btn btn-danger" onClick={handleAbandon}>Abandon Session</button>
              </div>
              {commitSession.isError && <InlineAlert type="error" message={commitSession.error?.message} />}
              <OperationList ops={ops} showConflicts />
            </div>
          )}

          {/* STEP 3: Done */}
          {step === 3 && commitResult && (
            <div className="fade-in" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
              <InlineAlert type="success" message={`✓ ${commitResult.committed_count ?? 0} file(s) renamed successfully.`} />
              <button className="btn btn-secondary" onClick={resetFlow}>← Start New Session</button>
            </div>
          )}
        </div>
      )}

      {/* ── History tab ─────────────────────────────────────────── */}
      {tab === 1 && (
        <div>
          {history.isLoading && <Spinner label="Loading history…" />}
          {history.error && <InlineAlert type="error" message={history.error.message} />}
          {!history.isLoading && (history.data?.length ?? 0) === 0 && (
            <EmptyState icon="📋" title="No rename history" description="Committed renames will appear here." />
          )}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
            {history.data?.map(record => (
              <HistoryRow key={record.record_id} record={record}
                onUndo={() => setUndoConfirm(record.record_id)}
                undoing={undoRename.isPending && undoConfirm === record.record_id}
              />
            ))}
          </div>
        </div>
      )}
    </PageContainer>
  )
}

function SuggestionRow({ suggestion, tier, selected, onToggle }) {
  return (
    <div
      onClick={onToggle}
      style={{
        display: 'flex', alignItems: 'center', gap: 'var(--space-3)',
        padding: 'var(--space-3) var(--space-4)',
        background: selected ? 'var(--color-accent-glow)' : 'var(--color-bg-surface)',
        border: `1px solid ${selected ? 'var(--color-accent)' : 'var(--color-border-subtle)'}`,
        borderRadius: 'var(--radius-md)', cursor: 'pointer',
        transition: 'all var(--transition-fast)',
      }}
    >
      <input type="checkbox" checked={selected} readOnly style={{ flexShrink: 0 }} />
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
          <span className="mono truncate" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>{suggestion.original_name}</span>
          <span style={{ color: 'var(--color-accent)', flexShrink: 0 }}>→</span>
          <span className="mono truncate" style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>{suggestion.top_suggestion?.suggested_name ?? '?'}</span>
        </div>
        {suggestion.top_suggestion?.reasoning && (
          <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', margin: 0 }}>
            {suggestion.top_suggestion.reasoning.slice(0, 100)}
          </p>
        )}
      </div>
      <ConfidenceTier tier={tier} score={suggestion.top_suggestion?.confidence} />
    </div>
  )
}

function SessionStatusBanner({ session }) {
  const stateColor = { DRAFT: 'var(--color-medium)', PREVIEW_READY: 'var(--color-low)', COMMITTED: 'var(--color-success)', ABANDONED: 'var(--color-text-muted)' }
  return (
    <div style={{ padding: 'var(--space-3) var(--space-4)', background: 'var(--color-bg-elevated)', borderRadius: 'var(--radius-md)', display: 'flex', gap: 'var(--space-4)', alignItems: 'center', fontSize: 'var(--text-sm)' }}>
      <span style={{ color: stateColor[session.state] ?? 'var(--color-text-muted)', fontWeight: 'var(--weight-semibold)' }}>{session.state}</span>
      <span style={{ color: 'var(--color-text-muted)' }}>{session.operation_count} operations · {session.ready_count} ready · {session.conflict_count} conflicts</span>
      <span className="mono" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginLeft: 'auto' }}>{session.session_id?.slice(0, 8)}…</span>
    </div>
  )
}

function OperationList({ ops, showConflicts }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
      {ops.map(op => (
        <div key={op.operation_id} style={{
          padding: 'var(--space-3) var(--space-4)',
          background: op.has_blocking_conflict ? 'var(--color-critical-dim)' : 'var(--color-bg-surface)',
          border: `1px solid ${op.has_blocking_conflict ? 'var(--color-critical)' : 'var(--color-border-subtle)'}`,
          borderRadius: 'var(--radius-md)',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', marginBottom: showConflicts && op.conflict_infos?.length ? 'var(--space-2)' : 0 }}>
            <span className="mono truncate" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>{op.original_name}</span>
            <span style={{ color: 'var(--color-accent)', flexShrink: 0 }}>→</span>
            <span className="mono truncate" style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>{op.proposed_name}</span>
            <ConfidenceTier tier={op.confidence_tier} score={op.confidence} />
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginLeft: 'auto', flexShrink: 0 }}>{op.status}</span>
          </div>
          {op.reasoning && <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', margin: 0 }}>{op.reasoning}</p>}
          {showConflicts && op.conflict_infos?.map((c, i) => (
            <p key={i} style={{ fontSize: 'var(--text-xs)', color: 'var(--color-critical)', margin: 'var(--space-1) 0 0' }}>⚠ {c.conflict_type}: {c.description}</p>
          ))}
        </div>
      ))}
    </div>
  )
}

function HistoryRow({ record, onUndo, undoing }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', padding: 'var(--space-3) var(--space-4)', background: 'var(--color-bg-surface)', border: '1px solid var(--color-border-subtle)', borderRadius: 'var(--radius-md)', fontSize: 'var(--text-sm)' }}>
      <span className="mono truncate" style={{ color: 'var(--color-text-muted)' }}>{record.original_name}</span>
      <span style={{ color: 'var(--color-success)', flexShrink: 0 }}>→</span>
      <span className="mono truncate" style={{ fontWeight: 'var(--weight-medium)' }}>{record.new_name}</span>
      <span style={{ marginLeft: 'auto', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', flexShrink: 0 }}>{new Date(record.committed_at).toLocaleString()}</span>
      <button className="btn btn-sm btn-ghost" onClick={onUndo} disabled={undoing} style={{ flexShrink: 0 }}>
        ↺ Undo
      </button>
    </div>
  )
}
