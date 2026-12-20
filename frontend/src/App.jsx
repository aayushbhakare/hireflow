import React from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import AppShell from './components/AppShell';
import { ProtectedRoute, useAuth } from './lib/auth';
import AIPage from './pages/AIPage';
import ApplicationPreparePage from './pages/ApplicationPreparePage';
import AuthPage from './pages/AuthPage';
import BatchesPage from './pages/BatchesPage';
import DiscoverPage from './pages/DiscoverPage';
import ForgotPasswordPage from './pages/ForgotPasswordPage';
import JobAnalysisPage from './pages/JobAnalysisPage';
import LandingPage from './pages/LandingPage';
import OverviewPage from './pages/OverviewPage';
import PortalsPage from './pages/PortalsPage';
import PreferencesPage from './pages/PreferencesPage';
import ProfilePage from './pages/ProfilePage';
import ResetPasswordPage from './pages/ResetPasswordPage';
import ResumesPage from './pages/ResumesPage';
import VerifyEmailPage from './pages/VerifyEmailPage';

function HomeRoute() {
  const { user, loading } = useAuth();
  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-surface text-sm text-slate-500">
        Loading workspace...
      </div>
    );
  }
  if (!user) return <LandingPage />;
  return (
    <AppShell>
      <OverviewPage />
    </AppShell>
  );
}

function ProtectedShell({ children }) {
  return (
    <ProtectedRoute>
      <AppShell>{children}</AppShell>
    </ProtectedRoute>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<HomeRoute />} />
      <Route path="/landing" element={<LandingPage />} />
      <Route path="/login" element={<AuthPage defaultMode="login" />} />
      <Route path="/register" element={<AuthPage defaultMode="register" />} />
      <Route path="/verify-email" element={<VerifyEmailPage />} />
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />

      <Route path="/profile" element={<ProtectedShell><ProfilePage /></ProtectedShell>} />
      <Route path="/resumes" element={<ProtectedShell><ResumesPage /></ProtectedShell>} />
      <Route path="/preferences" element={<ProtectedShell><PreferencesPage /></ProtectedShell>} />
      <Route path="/portals" element={<ProtectedShell><PortalsPage /></ProtectedShell>} />
      <Route path="/ai" element={<ProtectedShell><AIPage /></ProtectedShell>} />
      <Route path="/jobs/discover" element={<ProtectedShell><DiscoverPage /></ProtectedShell>} />
      <Route path="/jobs/batches" element={<ProtectedShell><BatchesPage /></ProtectedShell>} />
      <Route path="/jobs/analyze" element={<ProtectedShell><JobAnalysisPage /></ProtectedShell>} />
      <Route path="/jobs/:jobId/prepare" element={<ProtectedShell><ApplicationPreparePage /></ProtectedShell>} />

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
