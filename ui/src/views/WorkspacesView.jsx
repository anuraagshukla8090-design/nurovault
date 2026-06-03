/**
 * WorkspacesView — List and create workspaces
 */

import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useWorkspaces, useCreateWorkspace } from '../hooks/useWorkspace.js'
import { EmptyState, Spinner, InlineAlert } from '../components/ui.jsx'
import { PageContainer } from '../components/layout/AppShell.jsx'
import { pickFolder, isTauri } from '../lib/tauri.js'

export default function WorkspacesView() {
  const { data, isLoading, error } = useWorkspaces()
  const createMutation = useCreateWorkspace()
  const navigate = useNavigate()

  const [showForm, setShowForm] = useState(false)
  const [form, setForm] = useState({ name: '', root_path: '', description: '' })
  const [formError, setFormError] = useState(null)
  const [pickingFolder, setPickingFolder] = useState(false)

  async function handleBrowse() {
    setPickingFolder(true)
    try {
      const path = await pickFolder()
      if (path) setForm(f => ({ ...f, root_path: path }))
    } finally {
      setPickingFolder(false)
    }
  }

  async function handleCreate(e) {
    e.preventDefault()
    setFormError(null)
    try {
      const newWorkspace = await createMutation.mutateAsync(form)
      setShowForm(false)
      setForm({ name: '', root_path: '', description: '' })
      
      // Instantly navigate to the newly created workspace
      if (newWorkspace && newWorkspace.id) {
        navigate(`/workspace/${newWorkspace.id}/dashboard`)
      }
    } catch (err) {
      setFormError(err.message ?? 'Failed to create workspace')
    }
  }

  const workspaces = data?.items ?? []

  return (
    <PageContainer>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: 'var(--space-8)' }}>
        <div>
          <h1 style={{ marginBottom: 'var(--space-1)' }}>Workspaces</h1>
          <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
            Select a workspace to explore its intelligence, or register a new one.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => setShowForm(s => !s)}>
          {showForm ? 'Cancel' : '+ New Workspace'}
        </button>
      </div>

      {/* Create Form */}
      {showForm && (
        <div className="card fade-in" style={{ marginBottom: 'var(--space-6)', maxWidth: 520 }}>
          <h3 style={{ marginBottom: 'var(--space-4)' }}>Register Workspace</h3>
          <form onSubmit={handleCreate} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
            <div>
              <label htmlFor="ws-name">Name</label>
              <input
                id="ws-name"
                required
                placeholder="My Project"
                value={form.name}
                onChange={e => setForm(f => ({ ...f, name: e.target.value }))}
              />
            </div>
            <div>
              <label htmlFor="ws-path">Root Path</label>
              <div style={{ display: 'flex', gap: 'var(--space-2)', alignItems: 'flex-start' }}>
                <input
                  id="ws-path"
                  required
                  placeholder="C:\Users\me\projects\myproject"
                  value={form.root_path}
                  onChange={e => setForm(f => ({ ...f, root_path: e.target.value }))}
                  style={{ flex: 1 }}
                />
                {isTauri() && (
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={handleBrowse}
                    disabled={pickingFolder}
                    title="Open native folder browser"
                    style={{ flexShrink: 0, whiteSpace: 'nowrap' }}
                  >
                    {pickingFolder ? '…' : '📁 Browse'}
                  </button>
                )}
              </div>
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 'var(--space-1)' }}>
                Absolute path to the directory you want to monitor.
              </p>
            </div>
            <div>
              <label htmlFor="ws-desc">Description (optional)</label>
              <input
                id="ws-desc"
                placeholder="What is this workspace?"
                value={form.description}
                onChange={e => setForm(f => ({ ...f, description: e.target.value }))}
              />
            </div>
            {formError && <InlineAlert type="error" message={formError} />}
            <div style={{ display: 'flex', gap: 'var(--space-3)' }}>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={createMutation.isPending}
              >
                {createMutation.isPending ? 'Creating…' : 'Create'}
              </button>
              <button type="button" className="btn btn-ghost" onClick={() => setShowForm(false)}>
                Cancel
              </button>
            </div>
          </form>
        </div>
      )}

      {/* List */}
      {isLoading && <Spinner label="Loading workspaces…" />}
      {error && <InlineAlert type="error" message={error.message} />}

      {!isLoading && workspaces.length === 0 && (
        <EmptyState
          icon="📁"
          title="No workspaces yet"
          description="Register a workspace directory to start building semantic intelligence over your files."
          action={
            <button className="btn btn-primary" onClick={() => setShowForm(true)}>
              Register First Workspace
            </button>
          }
        />
      )}

      <div style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))',
        gap: 'var(--space-4)',
      }}>
        {workspaces.map(ws => (
          <WorkspaceCard key={ws.id} workspace={ws} onSelect={() => navigate(`/workspace/${ws.id}/dashboard`)} />
        ))}
      </div>
    </PageContainer>
  )
}

function WorkspaceCard({ workspace, onSelect }) {
  const statusColor = workspace.status === 'active'
    ? 'var(--color-success)'
    : 'var(--color-text-muted)'

  return (
    <button
      onClick={onSelect}
      style={{
        all: 'unset', cursor: 'pointer',
        display: 'flex', flexDirection: 'column', gap: 'var(--space-3)',
        padding: 'var(--space-5)',
        background: 'var(--color-bg-surface)',
        border: '1px solid var(--color-border-subtle)',
        borderRadius: 'var(--radius-lg)',
        transition: 'all var(--transition-fast)',
        textAlign: 'left',
      }}
      onMouseEnter={e => {
        e.currentTarget.style.borderColor = 'var(--color-accent)'
        e.currentTarget.style.boxShadow = 'var(--shadow-glow)'
      }}
      onMouseLeave={e => {
        e.currentTarget.style.borderColor = 'var(--color-border-subtle)'
        e.currentTarget.style.boxShadow = 'none'
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
        <span style={{ fontSize: '1.5rem' }}>{workspace.icon || '📁'}</span>
        <div style={{
          display: 'flex', alignItems: 'center', gap: 'var(--space-1)',
          fontSize: 'var(--text-xs)', color: statusColor,
        }}>
          <div style={{ width: 5, height: 5, borderRadius: '50%', background: statusColor }} />
          {workspace.status ?? 'active'}
        </div>
      </div>
      <div>
        <div style={{ fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-base)', color: 'var(--color-text-primary)' }}>
          {workspace.name}
        </div>
        {workspace.description && (
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)', marginTop: 2 }}>
            {workspace.description}
          </div>
        )}
      </div>
      <div className="mono truncate" style={{ color: 'var(--color-text-muted)', fontSize: 'var(--text-xs)' }}>
        {workspace.root_path}
      </div>
    </button>
  )
}
