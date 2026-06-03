/**
 * OnboardingView — 6-step first-run wizard
 * ==========================================
 * Steps:
 *   1. Welcome
 *   2. Workspace Selection (Quick Start Mode)
 *   3. Initial Scan
 *   4. Intelligence Setup
 *   5. Meet the Agent
 *   6. Ready 🎉
 *
 * Design goals:
 *   - Non-technical language throughout
 *   - Skip link visible on every step
 *   - Works in both Tauri and browser context
 *   - Delivers first value (workspace scanned) within 60 seconds
 */

import { useState, useEffect, useCallback } from 'react'
import { useNavigate } from 'react-router-dom'

import { OnboardingStep }  from '../components/onboarding/OnboardingStep.jsx'
import { ProviderPicker }  from '../components/onboarding/ProviderPicker.jsx'
import { Spinner }         from '../components/ui.jsx'
import { useOnboarding, useDemoWorkspace } from '../hooks/useOnboarding.js'
import { usePatchSettings, useTestLlmConnection } from '../hooks/useSettings.js'
import { useCreateWorkspace, useWorkspace } from '../hooks/useWorkspace.js'
import { workspacesApi } from '../api/endpoints.js'
import { pickFolder, isTauri } from '../lib/tauri.js'

// ── Step 1 — Welcome ──────────────────────────────────────────────────────────

function StepWelcome({ onNext, onSkip, step, totalSteps }) {
  const benefits = [
    { icon: '🔍', title: 'Semantic Search', desc: 'Find files by meaning, not just names' },
    { icon: '✏️', title: 'Smart Rename',    desc: 'Consistent naming across your workspace' },
    { icon: '🤖', title: 'Auto-Organise',   desc: 'AI groups related files automatically' },
  ]

  return (
    <OnboardingStep
      step={step} totalSteps={totalSteps}
      icon="🧠"
      title="Welcome to NeuronVault"
      subtitle="Your workspace, intelligently organised. Let's get you set up in under 2 minutes."
      onNext={onNext}
      onSkip={onSkip}
      nextLabel="Let's get started →"
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
        {benefits.map(b => (
          <div key={b.title} style={{
            display: 'flex',
            gap: 'var(--space-3)',
            alignItems: 'flex-start',
            padding: 'var(--space-3) var(--space-4)',
            background: 'var(--color-bg-elevated)',
            borderRadius: 'var(--radius-md)',
            border: '1px solid var(--color-border-subtle)',
          }}>
            <span style={{ fontSize: 24, flexShrink: 0 }}>{b.icon}</span>
            <div>
              <div style={{ fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>{b.title}</div>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>{b.desc}</div>
            </div>
          </div>
        ))}
      </div>
    </OnboardingStep>
  )
}

// ── Step 2 — Workspace Selection ──────────────────────────────────────────────

function StepWorkspace({ step, totalSteps, onNext, onSkip, onWorkspaceCreated }) {
  const [path, setPath]         = useState('')
  const [name, setName]         = useState('')
  const [pickErr, setPickErr]   = useState(null)
  const [pickBusy, setPickBusy] = useState(false)
  const { data: demo }          = useDemoWorkspace()
  const createMutation          = useCreateWorkspace()

  const handleBrowse = async () => {
    setPickBusy(true)
    try {
      const selected = await pickFolder()
      if (selected) {
        setPath(selected)
        const parts = selected.replace(/\\/g, '/').split('/')
        setName(parts[parts.length - 1] || 'My Workspace')
      }
    } finally {
      setPickBusy(false)
    }
  }

  const handleUseDemo = () => {
    if (demo?.suggested_path) {
      setPath(demo.suggested_path)
      setName(demo.display_name || 'Downloads')
    }
  }

  const handleNext = async () => {
    if (!path) { setPickErr('Please select a folder first.'); return }
    setPickErr(null)
    try {
      const ws = await createMutation.mutateAsync({ name: name || 'My Workspace', root_path: path })
      onWorkspaceCreated(ws.id)
      onNext()
    } catch (err) {
      setPickErr(err.message ?? 'Could not create workspace. Is the path valid?')
    }
  }

  return (
    <OnboardingStep
      step={step} totalSteps={totalSteps}
      icon="📁"
      title="Choose a folder"
      subtitle="Pick any folder on your computer. NeuronVault will build intelligence over it."
      onBack={null}
      onNext={handleNext}
      onSkip={onSkip}
      nextLabel={createMutation.isPending ? 'Setting up…' : 'Set up workspace →'}
      nextDisabled={createMutation.isPending || !path}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
        {/* Quick Start options */}
        <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
          {demo?.suggested_path && (
            <button
              className="btn btn-secondary btn-sm"
              onClick={handleUseDemo}
              title={demo.suggested_path}
            >
              📥 Use my {demo.display_name}
              {demo.estimated_file_count != null && (
                <span style={{ color: 'var(--color-text-muted)', marginLeft: 4 }}>
                  ({demo.estimated_file_count} files)
                </span>
              )}
            </button>
          )}
          {isTauri() && (
            <button className="btn btn-secondary btn-sm" onClick={handleBrowse} disabled={pickBusy}>
              {pickBusy ? '…' : '📂 Browse…'}
            </button>
          )}
        </div>

        {/* Path input */}
        <div>
          <label htmlFor="ob-path" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', marginBottom: 4, display: 'block' }}>
            Folder path
          </label>
          <input
            id="ob-path"
            value={path}
            onChange={e => setPath(e.target.value)}
            placeholder={
              isTauri()
                ? 'Click "Browse" or paste a path…'
                : 'C:\\Users\\you\\Documents\\MyProject'
            }
            style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-sm)' }}
          />
          {path && (
            <div>
              <label htmlFor="ob-name" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', marginTop: 12, marginBottom: 4, display: 'block' }}>
                Workspace name
              </label>
              <input
                id="ob-name"
                value={name}
                onChange={e => setName(e.target.value)}
                placeholder="My Workspace"
              />
            </div>
          )}
        </div>

        {pickErr && (
          <div style={{
            padding: 'var(--space-3)',
            background: 'var(--color-critical-dim)',
            color: 'var(--color-critical)',
            borderRadius: 'var(--radius-md)',
            fontSize: 'var(--text-sm)',
          }}>
            {pickErr}
          </div>
        )}
      </div>
    </OnboardingStep>
  )
}

// ── Step 3 — Initial Scan ─────────────────────────────────────────────────────

function StepScan({ step, totalSteps, workspaceId, onNext, onSkip }) {
  const [scanStatus, setScanStatus] = useState('idle') // idle | scanning | done | error
  const [fileCount, setFileCount]   = useState(null)
  const [elapsed, setElapsed]       = useState(0)

  useEffect(() => {
    if (!workspaceId || scanStatus !== 'idle') return

    let cancelled = false
    let timer = null

    const doScan = async () => {
      setScanStatus('scanning')
      const start = Date.now()

      // Tick timer for live elapsed display
      timer = setInterval(() => {
        if (!cancelled) setElapsed(Math.floor((Date.now() - start) / 1000))
      }, 500)

      try {
        const result = await workspacesApi.scan(workspaceId)
        if (!cancelled) {
          setFileCount(result?.file_count ?? result?.total_files ?? null)
          setScanStatus('done')
        }
      } catch (err) {
        if (!cancelled) setScanStatus('error')
      } finally {
        clearInterval(timer)
      }
    }

    doScan()
    return () => { cancelled = true; clearInterval(timer) }
  }, [workspaceId])

  const dots = '.'.repeat((elapsed % 3) + 1)

  return (
    <OnboardingStep
      step={step} totalSteps={totalSteps}
      icon="⚡"
      title="Scanning your workspace"
      subtitle="We're reading your files to build semantic intelligence. This takes a few seconds."
      onNext={onNext}
      onSkip={onSkip}
      nextLabel={scanStatus === 'done' ? 'Next →' : scanStatus === 'error' ? 'Skip scan →' : `Scanning${dots}`}
      nextDisabled={scanStatus === 'scanning'}
    >
      <div style={{ textAlign: 'center', padding: 'var(--space-6) 0' }}>
        {scanStatus === 'scanning' && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 'var(--space-4)' }}>
            <Spinner />
            <p style={{ color: 'var(--color-text-secondary)', fontSize: 'var(--text-sm)' }}>
              Indexing files… {elapsed > 0 && `(${elapsed}s)`}
            </p>
          </div>
        )}

        {scanStatus === 'done' && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 'var(--space-3)' }}>
            <div style={{ fontSize: 48 }}>✅</div>
            <p style={{ color: 'var(--color-success)', fontWeight: 'var(--weight-semibold)' }}>
              {fileCount != null ? `${fileCount} files indexed!` : 'Scan complete!'}
            </p>
            <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
              NeuronVault now understands your workspace.
            </p>
          </div>
        )}

        {scanStatus === 'error' && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 'var(--space-3)' }}>
            <div style={{ fontSize: 48 }}>⚠️</div>
            <p style={{ color: 'var(--color-warning, #d97706)', fontSize: 'var(--text-sm)' }}>
              Scan encountered an issue. You can continue and scan later from the workspace dashboard.
            </p>
          </div>
        )}
      </div>
    </OnboardingStep>
  )
}

// ── Step 4 — Intelligence Setup ───────────────────────────────────────────────

function StepIntelligence({ step, totalSteps, onNext, onSkip }) {
  const [provider, setProvider]  = useState('none')
  const [apiKey, setApiKey]      = useState('')
  const [testResult, setTestResult] = useState(null)
  const testMutation             = useTestLlmConnection()
  const patchMutation            = usePatchSettings()

  const handleNext = async () => {
    try {
      const patch = { llm: { provider } }
      if (provider === 'openai' && apiKey) patch.llm.openai_api_key = apiKey
      await patchMutation.mutateAsync(patch)
    } catch { /* non-fatal — user can change in Settings */ }
    onNext()
  }

  const handleTest = async () => {
    const body = { provider }
    if (provider === 'openai') body.openai_api_key = apiKey
    const result = await testMutation.mutateAsync(body)
    setTestResult(result)
  }

  return (
    <OnboardingStep
      step={step} totalSteps={totalSteps}
      icon="✨"
      title="Intelligence setup"
      subtitle="NeuronVault works without AI. Add a local or cloud model for richer summaries and suggestions."
      onNext={handleNext}
      onSkip={onSkip}
      nextLabel="Continue →"
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
        <ProviderPicker selected={provider} onChange={p => { setProvider(p); setTestResult(null) }} />

        {provider === 'openai' && (
          <div>
            <label htmlFor="ob-apikey">OpenAI API Key</label>
            <input
              id="ob-apikey"
              type="password"
              value={apiKey}
              onChange={e => setApiKey(e.target.value)}
              placeholder="sk-..."
              autoComplete="off"
            />
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 4 }}>
              Get a key at{' '}
              <a href="https://platform.openai.com/api-keys" target="_blank" rel="noreferrer">
                platform.openai.com
              </a>
            </p>
          </div>
        )}

        {provider !== 'none' && (
          <button
            className="btn btn-secondary btn-sm"
            onClick={handleTest}
            disabled={testMutation.isPending}
          >
            {testMutation.isPending ? 'Testing…' : 'Test connection'}
          </button>
        )}

        {testResult && (
          <div style={{
            padding: 'var(--space-3)',
            borderRadius: 'var(--radius-md)',
            fontSize: 'var(--text-sm)',
            background: testResult.ok ? 'var(--color-success-dim, #1a3a2a)' : 'var(--color-critical-dim)',
            color: testResult.ok ? 'var(--color-success)' : 'var(--color-critical)',
          }}>
            {testResult.ok
              ? `✓ ${testResult.model_info ?? 'Connected'} (${testResult.latency_ms}ms)`
              : `✗ ${testResult.error}`}
          </div>
        )}
      </div>
    </OnboardingStep>
  )
}

// ── Step 5 — Meet the Agent ───────────────────────────────────────────────────

const EXAMPLE_COMMANDS = [
  { emoji: '🔍', text: 'Find all authentication-related files' },
  { emoji: '📸', text: 'Rename screenshots to use consistent dates' },
  { emoji: '🗂️', text: 'Organise invoices by year and month' },
]

function StepAgent({ step, totalSteps, onNext, onSkip }) {
  const [visible, setVisible] = useState(0)

  useEffect(() => {
    const interval = setInterval(() => {
      setVisible(v => (v < EXAMPLE_COMMANDS.length ? v + 1 : v))
    }, 600)
    return () => clearInterval(interval)
  }, [])

  return (
    <OnboardingStep
      step={step} totalSteps={totalSteps}
      icon="🤖"
      title="Meet the Agent"
      subtitle="Just describe what you want — the Agent plans and asks for approval before touching any files."
      onNext={onNext}
      onSkip={onSkip}
      nextLabel="Almost there →"
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
        <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)', marginBottom: 4 }}>
          Try saying things like:
        </p>
        {EXAMPLE_COMMANDS.map((cmd, i) => (
          <div
            key={cmd.text}
            className="fade-in"
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 'var(--space-3)',
              padding: 'var(--space-3) var(--space-4)',
              background: 'var(--color-bg-elevated)',
              borderRadius: 'var(--radius-md)',
              border: '1px solid var(--color-border-subtle)',
              opacity: i < visible ? 1 : 0,
              transform: i < visible ? 'none' : 'translateY(8px)',
              transition: 'opacity 0.3s ease, transform 0.3s ease',
            }}
          >
            <span style={{ fontSize: 20 }}>{cmd.emoji}</span>
            <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontStyle: 'italic' }}>
              "{cmd.text}"
            </span>
          </div>
        ))}

        <div style={{
          marginTop: 'var(--space-2)',
          padding: 'var(--space-3)',
          background: 'var(--color-accent-glow, rgba(99,102,241,0.08))',
          border: '1px solid var(--color-accent)',
          borderRadius: 'var(--radius-md)',
          fontSize: 'var(--text-xs)',
          color: 'var(--color-text-secondary)',
        }}>
          🛡️ The Agent always shows a plan and asks for your approval before making any changes.
        </div>
      </div>
    </OnboardingStep>
  )
}

// ── Step 6 — Ready ────────────────────────────────────────────────────────────

function StepReady({ step, totalSteps, workspaceId, onFinish }) {
  const { data: ws } = useWorkspace(workspaceId)

  return (
    <OnboardingStep
      step={step} totalSteps={totalSteps}
      icon="🎉"
      title="You're all set!"
      subtitle={ws ? `${ws.name} is ready to explore.` : "Your workspace is ready to explore."}
      onNext={onFinish}
      nextLabel="Open my workspace →"
      isLast
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)', textAlign: 'center' }}>
        <div style={{
          display: 'grid',
          gridTemplateColumns: '1fr 1fr',
          gap: 'var(--space-3)',
        }}>
          {[
            { icon: '🔍', label: 'Search files by meaning' },
            { icon: '🤖', label: 'Ask the Agent anything' },
            { icon: '✏️', label: 'Smart rename suggestions' },
            { icon: '🗂️', label: 'Auto-organisation' },
          ].map(f => (
            <div key={f.label} style={{
              padding: 'var(--space-3)',
              background: 'var(--color-bg-elevated)',
              borderRadius: 'var(--radius-md)',
              border: '1px solid var(--color-border-subtle)',
              fontSize: 'var(--text-sm)',
            }}>
              <div style={{ fontSize: 20, marginBottom: 4 }}>{f.icon}</div>
              <div style={{ color: 'var(--color-text-secondary)' }}>{f.label}</div>
            </div>
          ))}
        </div>

        <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 4 }}>
          You can always access Settings from the sidebar to change your AI provider or run diagnostics.
        </p>
      </div>
    </OnboardingStep>
  )
}

// ── Orchestrator ──────────────────────────────────────────────────────────────

export default function OnboardingView() {
  const navigate = useNavigate()
  const { step, totalSteps, goNext, goBack, setStep, skip, complete, isCompleted } = useOnboarding()
  const [workspaceId, setWorkspaceId] = useState(null)

  // If already completed (e.g. user navigated here manually), redirect
  useEffect(() => {
    if (isCompleted) navigate('/')
  }, [isCompleted])

  const handleSkip = async () => {
    await skip()
    navigate('/')
  }

  const handleFinish = async () => {
    await complete(workspaceId)
    if (workspaceId) {
      navigate(`/workspace/${workspaceId}/dashboard`)
    } else {
      navigate('/')
    }
  }

  const sharedProps = { step, totalSteps, onSkip: handleSkip }

  return (
    <>
      {step === 1 && <StepWelcome {...sharedProps} onNext={goNext} />}
      {step === 2 && (
        <StepWorkspace
          {...sharedProps}
          onNext={goNext}
          onWorkspaceCreated={id => setWorkspaceId(id)}
        />
      )}
      {step === 3 && (
        <StepScan
          {...sharedProps}
          workspaceId={workspaceId}
          onNext={goNext}
        />
      )}
      {step === 4 && <StepIntelligence {...sharedProps} onNext={goNext} />}
      {step === 5 && <StepAgent {...sharedProps} onNext={goNext} />}
      {step === 6 && (
        <StepReady
          {...sharedProps}
          workspaceId={workspaceId}
          onFinish={handleFinish}
        />
      )}
    </>
  )
}
