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

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
})

// ── Layout wrapper for workspace routes ────────────────────────────────────
function WorkspaceLayout() {
  return (
    <AppShell>
      <ErrorBoundary>
        <Routes>
          <Route index element={<Navigate to="dashboard" replace />} />
          <Route path="dashboard" element={<DashboardView />} />
          <Route path="groups" element={<GroupsView />} />
          <Route path="rename" element={<RenameView />} />
          <Route path="recommendations" element={<RecommendationsView />} />
        </Routes>
      </ErrorBoundary>
    </AppShell>
  )
}

// ── Root layout for top-level routes (no workspace selected yet) ───────────
function RootLayout() {
  return (
    <AppShell>
      <ErrorBoundary>
        <Routes>
          <Route index element={<WorkspacesView />} />
        </Routes>
      </ErrorBoundary>
    </AppShell>
  )
}

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/" element={<RootLayout />} />
          <Route path="/workspace/:workspaceId/*" element={<WorkspaceLayout />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>
)
