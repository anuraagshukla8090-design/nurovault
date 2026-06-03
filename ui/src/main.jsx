import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import './styles/global.css'

import { AppShell } from './components/layout/AppShell.jsx'
import { ErrorBoundary } from './components/ui.jsx'
import WorkspacesView from './views/WorkspacesView.jsx'
import DashboardView from './views/DashboardView.jsx'
import GroupsView from './views/GroupsView.jsx'
import RenameView from './views/RenameView.jsx'
import RecommendationsView from './views/RecommendationsView.jsx'
import { ChatView } from './views/ChatView.jsx'
import AgentView from './views/AgentView.jsx'
import { SchedulerView } from './views/SchedulerView.jsx'
import OnboardingView from './views/OnboardingView.jsx'
import SettingsView from './views/SettingsView.jsx'
import { initTauriBackendPort } from './lib/tauri.js'
import { isOnboardingCompleted } from './hooks/useOnboarding.js'

// Initialize Tauri backend port (no-op in browser context)
initTauriBackendPort()

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
})

// ── Boot redirect: first-time user → onboarding ──────────────────────────────
// Only redirect when at the root "/" and onboarding is not yet completed.
// Uses localStorage for an instant, zero-network-latency check.

function BootRedirect() {
  const completed = isOnboardingCompleted()
  if (!completed) {
    return <Navigate to="/onboarding" replace />
  }
  return <WorkspacesView />
}

// ── Layout wrapper for workspace routes ──────────────────────────────────────
function WorkspaceLayout() {
  return (
    <AppShell>
      <ErrorBoundary>
        <Routes>
          <Route index element={<Navigate to="dashboard" replace />} />
          <Route path="dashboard"       element={<DashboardView />} />
          <Route path="chat"            element={<ChatView />} />
          <Route path="agent"           element={<AgentView />} />
          <Route path="scheduler"       element={<SchedulerView />} />
          <Route path="groups"          element={<GroupsView />} />
          <Route path="rename"          element={<RenameView />} />
          <Route path="recommendations" element={<RecommendationsView />} />
        </Routes>
      </ErrorBoundary>
    </AppShell>
  )
}

// ── Root layout for top-level routes ─────────────────────────────────────────
function RootLayout() {
  return (
    <AppShell>
      <ErrorBoundary>
        <Routes>
          <Route index element={<BootRedirect />} />
        </Routes>
      </ErrorBoundary>
    </AppShell>
  )
}

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          {/* Onboarding + Settings are full-screen — no AppShell */}
          <Route path="/onboarding" element={<OnboardingView />} />
          <Route path="/settings"   element={<SettingsView />} />

          {/* Normal app routes */}
          <Route path="/*"                           element={<RootLayout />} />
          <Route path="/workspace/:workspaceId/*"    element={<WorkspaceLayout />} />
          <Route path="*"                            element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>
)
