/**
 * SettingsView — General / Intelligence / Diagnostics
 * =====================================================
 * Three-tab settings panel for desktop app configuration.
 * Routes to /settings (no AppShell wrapper — full-page panel).
 */

import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useSettings, usePatchSettings, useTestLlmConnection } from '../hooks/useSettings.js'
import { useHealthCheck } from '../hooks/useHealthCheck.js'
import { useOnboarding } from '../hooks/useOnboarding.js'
import { ProviderPicker } from '../components/onboarding/ProviderPicker.jsx'
import { Spinner } from '../components/ui.jsx'
import { openInExplorer, isTauri, restartApp } from '../lib/tauri.js'

const TABS = ['General', 'Intelligence', 'Diagnostics']

export default function SettingsView() {
  const navigate = useNavigate()
  const [tab, setTab] = useState('General')

  return (
    <div style={{
      minHeight: '100vh',
      background: 'var(--color-bg-base)',
      display: 'flex',
      flexDirection: 'column',
    }}>
      {/* Header */}
      <div style={{
        display: 'flex',
        alignItems: 'center',
        gap: 'var(--space-4)',
        padding: 'var(--space-5) var(--space-8)',
        borderBottom: '1px solid var(--color-border-subtle)',
        background: 'var(--color-bg-surface)',
      }}>
        <button
          className="btn btn-ghost btn-sm"
          onClick={() => navigate(-1)}
          style={{ flexShrink: 0 }}
        >
          ← Back
        </button>
        <h1 style={{ fontSize: 'var(--text-xl)', margin: 0 }}>Settings</h1>
      </div>

      {/* Body */}
      <div style={{
        display: 'flex',
        flex: 1,
        maxWidth: 860,
        width: '100%',
        margin: '0 auto',
        padding: 'var(--space-8)',
        gap: 'var(--space-8)',
      }}>
        {/* Left tab nav */}
        <nav style={{ width: 160, flexShrink: 0 }}>
          {TABS.map(t => (
            <button
              key={t}
              onClick={() => setTab(t)}
              style={{
                all: 'unset',
                display: 'block',
                width: '100%',
                padding: 'var(--space-2) var(--space-3)',
                borderRadius: 'var(--radius-md)',
                fontSize: 'var(--text-sm)',
                fontWeight: tab === t ? 'var(--weight-semibold)' : 'var(--weight-normal)',
                color: tab === t ? 'var(--color-text-primary)' : 'var(--color-text-muted)',
                background: tab === t ? 'var(--color-bg-elevated)' : 'transparent',
                cursor: 'pointer',
                marginBottom: 2,
                transition: 'all 0.15s',
              }}
            >
              {t === 'General' && '⚙️ '}
              {t === 'Intelligence' && '✨ '}
              {t === 'Diagnostics' && '🔬 '}
              {t}
            </button>
          ))}
        </nav>

        {/* Right panel */}
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="fade-in" key={tab}>
            {tab === 'General'      && <GeneralTab />}
            {tab === 'Intelligence' && <IntelligenceTab />}
            {tab === 'Diagnostics'  && <DiagnosticsTab />}
          </div>
        </div>
      </div>
    </div>
  )
}

// ── General tab ───────────────────────────────────────────────────────────────

function GeneralTab() {
  const { data: settings } = useSettings()
  const { reset } = useOnboarding()
  const [resetDone, setResetDone] = useState(false)

  const handleOpenDataDir = () => {
    const dir = settings?.diagnostics?.data_dir
    if (dir) openInExplorer(dir)
  }

  const handleResetOnboarding = async () => {
    await reset()
    setResetDone(true)
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
      <Section title="About">
        <Row label="Version" value={settings?.diagnostics?.app_version ?? '—'} />
        <Row label="Environment" value={settings?.diagnostics?.app_env ?? '—'} />
        <Row label="Python" value={settings?.diagnostics?.python_version ?? '—'} />
      </Section>

      <Section title="Data">
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
          <div style={{
            flex: 1, fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)',
            color: 'var(--color-text-muted)', wordBreak: 'break-all',
          }}>
            {settings?.diagnostics?.data_dir || '—'}
          </div>
          {isTauri() && settings?.diagnostics?.data_dir && (
            <button className="btn btn-secondary btn-sm" onClick={handleOpenDataDir} style={{ flexShrink: 0 }}>
              📂 Open
            </button>
          )}
        </div>
      </Section>

      <Section title="Onboarding">
        <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)', marginBottom: 'var(--space-3)' }}>
          Reset the first-run wizard so you can walk through it again.
        </p>
        {resetDone ? (
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-success)' }}>
            ✓ Onboarding reset — relaunch the app to see it again.
          </div>
        ) : (
          <button className="btn btn-secondary btn-sm" onClick={handleResetOnboarding}>
            Reset onboarding
          </button>
        )}
      </Section>
    </div>
  )
}

// ── Intelligence tab ──────────────────────────────────────────────────────────

function IntelligenceTab() {
  const { data: settings, isLoading } = useSettings()
  const patchMutation = usePatchSettings()
  const testMutation  = useTestLlmConnection()

  const [provider, setProvider] = useState(null)
  const [apiKey, setApiKey]     = useState('')
  const [testResult, setTestResult] = useState(null)
  const [saved, setSaved]       = useState(false)

  const currentProvider = provider ?? settings?.llm?.provider ?? 'none'

  const handleSave = async () => {
    const patch = { llm: { provider: currentProvider } }
    if (currentProvider === 'openai' && apiKey) patch.llm.openai_api_key = apiKey
    await patchMutation.mutateAsync(patch)
    setSaved(true)
    setTimeout(() => setSaved(false), 2000)
  }

  const handleTest = async () => {
    const body = { provider: currentProvider }
    if (currentProvider === 'openai') body.openai_api_key = apiKey
    const result = await testMutation.mutateAsync(body)
    setTestResult(result)
  }

  if (isLoading) return <Spinner />

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
      <Section title="AI Provider">
        <ProviderPicker
          selected={currentProvider}
          onChange={p => { setProvider(p); setTestResult(null) }}
        />
      </Section>

      {currentProvider === 'openai' && (
        <Section title="OpenAI API Key">
          <input
            type="password"
            value={apiKey}
            onChange={e => setApiKey(e.target.value)}
            placeholder={settings?.llm?.has_openai_key ? '••••••••••••• (key saved)' : 'sk-...'}
            autoComplete="off"
          />
        </Section>
      )}

      <div style={{ display: 'flex', gap: 'var(--space-3)', alignItems: 'center' }}>
        <button
          className="btn btn-primary btn-sm"
          onClick={handleSave}
          disabled={patchMutation.isPending}
        >
          {patchMutation.isPending ? 'Saving…' : saved ? '✓ Saved' : 'Save changes'}
        </button>
        {currentProvider !== 'none' && (
          <button
            className="btn btn-secondary btn-sm"
            onClick={handleTest}
            disabled={testMutation.isPending}
          >
            {testMutation.isPending ? 'Testing…' : 'Test connection'}
          </button>
        )}
      </div>

      {testResult && (
        <div style={{
          padding: 'var(--space-3)',
          borderRadius: 'var(--radius-md)',
          fontSize: 'var(--text-sm)',
          background: testResult.ok ? 'var(--color-success-dim, #1a3a2a)' : 'var(--color-critical-dim)',
          color: testResult.ok ? 'var(--color-success)' : 'var(--color-critical)',
        }}>
          {testResult.ok
            ? `✓ ${testResult.model_info} (${testResult.latency_ms}ms)`
            : `✗ ${testResult.error}`}
        </div>
      )}
    </div>
  )
}

// ── Diagnostics tab ───────────────────────────────────────────────────────────

function DiagnosticsTab() {
  const { healthy, degraded, offline, diagnostics, lastCheck, refetch, isLoading } = useHealthCheck()

  const statusColor = healthy ? 'var(--color-success)'
    : degraded ? 'var(--color-warning, #d97706)'
    : 'var(--color-critical)'

  const statusLabel = healthy ? 'Healthy' : degraded ? 'Degraded' : 'Offline'

  const copyReport = () => {
    const report = JSON.stringify(diagnostics, null, 2)
    navigator.clipboard.writeText(report).catch(() => {})
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
      <Section title="Backend Status">
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', marginBottom: 'var(--space-4)' }}>
          <div style={{ width: 10, height: 10, borderRadius: '50%', background: isLoading ? 'var(--color-text-muted)' : statusColor }} />
          <span style={{ fontWeight: 'var(--weight-semibold)', color: isLoading ? 'var(--color-text-muted)' : statusColor }}>
            {isLoading ? 'Checking…' : statusLabel}
          </span>
          <button className="btn btn-ghost btn-sm" onClick={() => refetch()} style={{ marginLeft: 'auto' }}>
            🔄 Refresh
          </button>
        </div>
        {lastCheck && (
          <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
            Last checked: {lastCheck}
          </p>
        )}
      </Section>

      {diagnostics && (
        <>
          <Section title="System Info">
            <Row label="Version"     value={diagnostics.version}            />
            <Row label="Environment" value={diagnostics.environment}        />
            <Row label="Python"      value={diagnostics.python_version}     />
            <Row label="Platform"    value={diagnostics.platform}           />
            <Row label="Uptime"      value={`${diagnostics.uptime_seconds}s`} />
            <Row label="Mode"        value={diagnostics.desktop_mode ? '🖥 Desktop' : '🌐 Browser'} />
          </Section>

          <Section title="Database">
            <Row label="Status"  value={diagnostics.db_status}  statusColor={diagnostics.db_status === 'ok' ? 'var(--color-success)' : 'var(--color-critical)'} />
            <Row label="Path"    value={diagnostics.db_path}    mono />
          </Section>

          <Section title="Services">
            <Row label="Watcher workspaces"  value={diagnostics.watcher_active_workspaces} />
            <Row label="Scheduler jobs"      value={diagnostics.scheduler_active_jobs}     />
            <Row label="LLM provider"        value={diagnostics.llm_provider}              />
            <Row label="Embedding provider"  value={diagnostics.embedding_provider}        />
          </Section>

          <div style={{ display: 'flex', gap: 'var(--space-3)' }}>
            <button className="btn btn-secondary btn-sm" onClick={copyReport}>
              📋 Copy diagnostic report
            </button>
            {isTauri() && (
              <button className="btn btn-danger btn-sm" onClick={() => restartApp()}>
                ↺ Restart backend
              </button>
            )}
          </div>
        </>
      )}
    </div>
  )
}

// ── Shared sub-components ─────────────────────────────────────────────────────

function Section({ title, children }) {
  return (
    <div>
      <h3 style={{
        fontSize: 'var(--text-sm)',
        fontWeight: 'var(--weight-semibold)',
        color: 'var(--color-text-muted)',
        textTransform: 'uppercase',
        letterSpacing: '0.05em',
        marginBottom: 'var(--space-3)',
        paddingBottom: 'var(--space-2)',
        borderBottom: '1px solid var(--color-border-subtle)',
      }}>
        {title}
      </h3>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
        {children}
      </div>
    </div>
  )
}

function Row({ label, value, mono = false, statusColor }) {
  return (
    <div style={{
      display: 'flex',
      alignItems: 'baseline',
      gap: 'var(--space-3)',
      fontSize: 'var(--text-sm)',
    }}>
      <span style={{ color: 'var(--color-text-muted)', flexShrink: 0, width: 160 }}>{label}</span>
      <span style={{
        color: statusColor ?? 'var(--color-text-primary)',
        fontFamily: mono ? 'var(--font-mono)' : 'inherit',
        fontSize: mono ? 'var(--text-xs)' : 'inherit',
        wordBreak: 'break-all',
      }}>
        {value ?? '—'}
      </span>
    </div>
  )
}
